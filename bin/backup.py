#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Encrypted cloud backup (restic → Backblaze B2). Settings in {settings}'s backup.

  backup.py run       nightly (platform job): stage consistent copies → restic backup → apply the retention rules on
                      Sundays (grouped by host and tags once migrate-names has run, held while it is unfinished)
                      → restic check
  backup.py verify    monthly (platform job): restore the latest snapshot, all but the projects' declared data, into a
                      temp dir, check SQLite, git bundles and required files, then restic check --read-data-subset=10%;
                      the temp dir is deleted afterwards. The declared data (hundreds of GB) is looked up in the snapshot
                      and its content covered by the 10% sample. Nothing is restored when the disk has no room for it
  backup.py restore <destination> [--include <path>]   restore (new machine: first put backup-password and b2-env back
                                                       into the secrets directory)
  backup.py snapshots                            list the snapshots

What is backed up (what only the hub machine has, and cannot be recovered once lost):
  - SQLite (the bus's bus.db, the databases in backup.sqlite): copied with the backup API first, so the db/WAL being
    written is never touched
  - the bare repos under ~/git-origin (memory branches, brunna itself, projects without a GitHub remote):
    git bundle --all
  - what each project workspace has not pushed: commits not on any remote as a bundle, uncommitted changes as a diff
    (both made by the project's own job, project_git.py; where its sandbox refuses, the manifest lists it as skipped),
    .env* (up to three levels deep, e.g. backend/.env)
  - the directories listed in {settings} backup.include (the assistant's data, platform state, secrets, service data,
    Claude Code transcripts)
The rule for what goes in backup.include (the owner's, 11-26): a binary that can be made again is not backed up, and
of models only weights we changed ourselves (a fine-tune, a trained checker) are; a model that can be downloaded again
never is. Results that took runs to get (an experiment's databases) are data, and are backed up.
Not backed up: transcripts of the work profile (company content), GitHub mirrors, whole workspaces, generated videos,
venv/cache, and live sessions' wake addresses (hubconf.session_addresses_dir: one only works while its session runs), and the
store of the coding agents' checked copies (hubconf.runtimes_dir: rebuilt from the vendor, ~300 MB a copy), and the
platform's push grants (<secrets>/git-push: a deploy key per repo, made again with brunna push setup after a restore).
On failure: job.failed on the bus and exit 1 (the scheduler records the failure → the status page goes red). The result
is written to .state/backup/last.json.
"""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import os
import pathlib
import secrets as pysecrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import gitdirs  # noqa: E402
import hubconf  # noqa: E402
import project_data  # noqa: E402
import i18n  # noqa: E402
import migrate_paths  # noqa: E402
import names_inventory  # noqa: E402
import project_git  # noqa: E402
from project_git import EX_SANDBOX  # noqa: E402

_ = i18n.domain(__file__)

HUB = hubconf.ROOT
CFG = hubconf.get("backup", {})
STAGE = hubconf.STATE / "backup-staging"
OUT = hubconf.STATE / "backup"
PASSWORD = hubconf.secrets_dir() / "backup-password"
B2ENV = hubconf.secrets_dir() / "b2-env"
RESTIC = shutil.which("restic") or "/opt/homebrew/bin/restic"
DIFF_LIMIT = 50 * 1024 * 1024
# what restic says when the repository isn't there yet: only then is it made (any other failure is said as it is)
NO_REPO = ("unable to open config file", "Is there a repository at the following location?", "repository does not exist")


def now() -> datetime.datetime:
    return datetime.datetime.now().astimezone().replace(microsecond=0)


def say(msg: str) -> None:
    print(f"[{now():%H:%M:%S}] {msg}", flush=True)


def env() -> dict:
    e = dict(os.environ)
    for line in B2ENV.read_text().split():
        if "=" in line:
            k, v = line.split("=", 1)
            e[k] = v
    e["RESTIC_REPOSITORY"] = CFG["repo"]
    e["RESTIC_PASSWORD_FILE"] = str(PASSWORD)
    return e


def restic(*args: str, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    r = subprocess.run([RESTIC, *args], env=env(), capture_output=capture, text=True)
    if check and r.returncode != 0:
        detail = (r.stderr or '')[-400:] if capture else ''
        raise RuntimeError(_("restic {cmd} failed (exit {code}): {detail}", cmd=args[0], code=r.returncode, detail=detail)
                           if detail else _("restic {cmd} failed (exit {code})", cmd=args[0], code=r.returncode))
    return r


def fail(stage: str, err: str) -> int:
    say(_("Failed ({stage}): {err}", stage=stage, err=err))
    subprocess.run([sys.executable, str(HUB / "bin" / "hubbus"), "publish", "job.failed", "--source", "backup",
                    "--payload", json.dumps({"job": f"backup:{stage}", "detail": err[:500]}, ensure_ascii=False)],
                   capture_output=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"last-{stage}-failure.json").write_text(json.dumps({"at": now().isoformat(), "error": err[:2000]}, ensure_ascii=False))
    return 1


def ensure_repo() -> None:
    if not PASSWORD.exists():
        PASSWORD.parent.mkdir(parents=True, exist_ok=True)
        PASSWORD.write_text(pysecrets.token_urlsafe(32) + "\n")
        PASSWORD.chmod(0o600)
        say(_("Generated the backup password: {path} (keep a copy of its content in a password manager: if the hub "
              "machine is lost, only that copy can decrypt the backups)", path=PASSWORD))
    # no lock: the check must not depend on writing one (12-04: with the B2 storage cap reached, writing the lock failed,
    # restic retried for minutes, and a failure was taken for "no repository" and init ran against the existing one)
    r = restic("cat", "config", "--no-lock", check=False, capture=True)
    if r.returncode == 0:
        return
    if not any(m in (r.stderr or "") for m in NO_REPO):
        raise RuntimeError(_("restic can't read the repository {repo} (exit {code}): {detail}", repo=CFG["repo"],
                             code=r.returncode, detail=(r.stderr or "").strip()[-400:]))
    say(_("Creating repository {repo}", repo=CFG["repo"]))
    restic("init")


# ---------- stage ----------

ENV_SKIP = {"node_modules", ".venv", "venv", ".git", "dist", "build", "__pycache__", ".next", ".agent-memory", ".claude"}


def is_env_name(name: str) -> bool:
    return name == ".env" or (name.startswith(".env.") and not name.endswith((".example", ".sample", ".template")))


def workspace_env_files(ws: pathlib.Path) -> list[pathlib.Path]:
    """.env / .env.* in the workspace (up to three levels deep, skipping node_modules and the like): not in version
    control, can't be recovered if lost (e.g. backend/.env)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(ws):
        depth = len(pathlib.Path(dirpath).relative_to(ws).parts)
        dirnames[:] = [] if depth >= 3 else [d for d in dirnames if d not in ENV_SKIP]
        out += [pathlib.Path(dirpath) / f for f in filenames if is_env_name(f)]
    return sorted(p for p in out if p.is_file())


def owner_included() -> list[pathlib.Path]:
    """{settings} backup.include, and with .state in it the hub's shared state too (hubconf.shared(): what sandboxed code
    reads, split off .state on 11-08, docs/design/capabilities.md; the renames record in it can't be rebuilt)."""
    out = [p for p in (hubconf.path(x) for x in CFG.get("include") or []) if p]
    if any(p.resolve() == hubconf.STATE.resolve() for p in out) and hubconf.shared() not in out:
        out.append(hubconf.shared())
    return out


def reached(path: pathlib.Path) -> bool:
    """False for a declared path in a folder this account can't enter: exists() raises there, and one project's
    declaration must not end everyone's backup. bin/check-data.py and bin/check-secrets.py report it."""
    try:
        path.exists()
    except OSError:
        return False
    return True


def declared() -> list[project_data.Entry]:
    """The projects' declared data the backup takes (registry data:, docs/design/project-data.md): resolved, each one
    that passes the place rules and doesn't overlap the owner's include or another project's; the rest are skipped
    here and reported by bin/check-data.py."""
    return [e for e in project_data.entries(include=owner_included()) if e.path and e.backup and reached(e.path)]


def declared_secrets() -> list[pathlib.Path]:
    """The projects' declared credentials (registry secrets:) the backup takes, so that one declared is one backed up
    without the owner adding it to backup.include: each that exists, isn't backup: false, isn't a platform grant (kind:
    re-granted, never backed up), and is inside the project's own workspace or runtime folder. One anywhere else (~/…, an
    absolute path) still needs backup.include: a project could otherwise name a folder of the owner's and have it all
    taken; check-secrets says so."""
    import registry
    out = []
    for name, doc in sorted(hubconf.projects().items()):
        if name == hubconf.hub_project() or not isinstance(doc, dict) or doc.get("type") == "module":
            continue
        own = [d.resolve() for d in registry.dirs(doc).values() if d is not None and d != hubconf.ROOT and d.exists()]
        for sec in doc.get("secrets") or []:
            if not isinstance(sec, dict) or sec.get("kind") or sec.get("backup", True) is False:
                continue
            raw = str(sec.get("path") or "")
            at = registry.secret_location(name, doc, raw) if raw else None
            if at is None or not reached(at) or not at.exists():
                continue
            at = at.resolve()
            if at not in out and any(at != base and at.is_relative_to(base) for base in own):
                out.append(at)
    return out


_SERVICES: list | None = None   # one walk per run: included() and excludes() both ask


def services() -> list[tuple[str, pathlib.Path, list[str]]]:
    """Each installed service's folders the backup takes (docs/design/service-ecosystem.md, step 2b): (name, folder,
    excludes) for its state/ (minus its data entries with backup: false) and its secrets/. Never its code, cache or
    fetched commits, which are fetched or made again. A service whose folders aren't its own real folders (a link
    where one belongs), or whose state/ is over installed_services.CAP, is left out (check-data says so)."""
    global _SERVICES
    if _SERVICES is not None:
        return _SERVICES
    import installed_services as svc
    out = []
    for name, e in sorted(svc.entries().items()):
        f = svc.folders(name, e["commit"])
        if not f["base"].is_dir():
            continue
        state = f["state"]
        if state.exists() and not svc.own_folder(state, f["base"], make=False):
            skip = [f"{state}/{d['path'].rstrip('/')}" for d in e.get("data") or [] if d.get("backup") is False]
            if project_data.size(state, skip, cap=svc.CAP) <= svc.CAP:
                out.append((name, state, skip))
        if f["secrets"].exists() and not svc.own_folder(f["secrets"], f["base"], make=False):
            out.append((name, f["secrets"], []))
    _SERVICES = out
    return out


def included() -> list[pathlib.Path]:
    """What the backup takes as folders and files: the owner's include, then the projects' declared data (resolved:
    restic matches excludes against the path as given, and stores a symlink argument as the link only) and declared
    secrets in their own folders, then the installed services' state and secrets."""
    return owner_included() + [e.path for e in declared()] + declared_secrets() + \
        [folder for _n, folder, _x in services()]


def switch_excludes() -> list[str]:
    """The projects' switch records (<state>/git-broker/<project>/switch.json, docs/design/git-broker.md "Switch state"):
    never backed up, so a project restored onto a machine isn't rebuilt there. Spelled as backup.include spells .state
    (restic matches the path as given), and as the state resolves."""
    spellings = {str(p) for p in owner_included() if p.resolve() == hubconf.STATE.resolve()}
    spellings |= {str(hubconf.STATE), str(hubconf.STATE.resolve())}
    return sorted(f"{s}/git-broker/*/switch.json" for s in spellings)


RESTORE_SKIPS = ("**/git-broker/*/switch.json",)   # a switch record from a snapshot older than the exclude


def restore_args(target: str, include: str | None = None) -> list[str]:
    """restic's arguments for a restore. Without --include, switch records are excluded (a project restored onto a
    machine isn't rebuilt there); restic refuses --include and --exclude together, so with --include none is passed
    and restored_records() takes them out afterwards."""
    args = ["restore", "latest", "--target", target]
    if include:
        return args + ["--include", include]
    for pat in RESTORE_SKIPS:
        args += ["--exclude", pat]
    return args


def switch_records_under(target) -> set[pathlib.Path]:
    root = pathlib.Path(target)
    if not root.is_dir():
        return set()
    return {f for f in root.rglob("switch.json") if f.parent.parent.name == "git-broker" and not f.is_symlink()}


def restored_records(target, before: set[pathlib.Path]) -> list[pathlib.Path]:
    """The switch records a restore brought into target, removed: only ones that weren't there before it, and never
    in a target that holds the live state (a record standing there is the owner's to switch off)."""
    real = pathlib.Path(target).resolve()
    live = hubconf.STATE.resolve()
    if live == real or live.is_relative_to(real):
        return []
    gone = []
    for f in sorted(switch_records_under(target) - before):
        f.unlink()
        gone.append(f)
    return gone


def excludes() -> list[str]:
    """Every restic --exclude pattern: the owner's (~ expanded), the switch records, and each declared entry's, on its
    resolved path."""
    out = [str(hubconf.path(x)) if x.startswith("~") else x for x in CFG.get("exclude") or []]
    out += switch_excludes()
    for e in declared():
        out += e.patterns()
    for _n, _folder, skip in services():
        out += skip
    return out


def covers(path: pathlib.Path) -> bool:
    """Whether this file goes into the backup (used by check-secrets.py; same rules as cmd_run / stage): under include
    and not excluded, or a .env / .env.* in a registered project's workspace (stage copies those, see
    workspace_env_files)."""
    path = path.expanduser().resolve()
    if {hubconf.session_addresses_dir().resolve(), (hubconf.secrets_dir() / "tmp").resolve(),
            hubconf.runtimes_dir().resolve(), (hubconf.secrets_dir() / "credentials").resolve(),
            (hubconf.secrets_dir() / "git-push").resolve()} & {path, *path.parents}:
        # never backed up (module header); credentials/: the platform's grants with backup: false, re-granted after a
        # restore (docs/design/platform-credentials.md C3; credentials-kept/ holds those with backup: true); git-push/:
        # the push grants' deploy keys, made again with brunna push setup (docs/design/platform-push.md)
        return False
    dbs = [hubconf.bus_db(), *(hubconf.path(d["path"]) for d in CFG.get("sqlite") or [])]
    if any(db and path == db.resolve() for db in dbs):  # SQLite is copied separately with the backup API
        return True
    if any(project_data.excluded(path, x) for x in excludes()):   # restic's rules, not fnmatch's
        return False
    for inc in included():
        if path == inc.resolve() or inc.resolve() in path.parents:
            return True
    if is_env_name(path.name):
        for n in hubconf.projects():
            ws = hubconf.workspace(n)
            if ws and path in (p.resolve() for p in workspace_env_files(ws.resolve())):
                return True
    return False


def stage() -> dict:
    if STAGE.exists():
        shutil.rmtree(STAGE)
    (STAGE / "sqlite").mkdir(parents=True)
    (STAGE / "git").mkdir()
    (STAGE / "workspace").mkdir()
    manifest: dict = {"at": now().isoformat(), "sqlite": [], "bundles": [], "workspace": []}
    dbs = [{"name": "bus", "path": str(hubconf.bus_db())}] + list(CFG.get("sqlite") or [])
    for d in dbs:
        src = hubconf.path(d["path"])
        if not src or not src.exists():
            continue
        dst = STAGE / "sqlite" / f"{d['name']}.db"
        s, t = sqlite3.connect(src, timeout=60), sqlite3.connect(dst)
        s.backup(t)
        ok = t.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        s.close(); t.close()
        if not ok:
            raise RuntimeError(_("integrity_check of the copy of {name} is not ok", name=d["name"]))
        manifest["sqlite"].append(d["name"])
    root = hubconf.path(CFG.get("bare_repos", "~/git-origin"))
    for repo in sorted(root.glob("*.git")) if root and root.is_dir() else []:
        out = STAGE / "git" / f"{repo.name}.bundle"
        r = subprocess.run(["git", *gitdirs.at(repo), "bundle", "create", str(out), "--all"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            manifest["bundles"].append(repo.name)
        elif "empty bundle" not in r.stderr:
            raise RuntimeError(_("git bundle {repo}: {err}", repo=repo.name, err=r.stderr.strip()[-200:]))
    for name in sorted(hubconf.projects()):
        ws = hubconf.workspace(name)
        if not ws or not (ws / ".git").exists():
            continue
        d = STAGE / "workspace" / name
        d.mkdir()
        got = []
        # git in the project's repo runs as the project (project_git.py: sandboxed when it is); the bundle and the diff
        # come back on stdout, as data
        with (d / "unpushed.bundle").open("wb") as fh:
            r = project_git.job(name, ws, "bundle-unpushed", ws, out=fh, timeout=project_git.BUNDLE_TIMEOUT_S,
                                cap=project_git.MAX_BUNDLE)
        diff = project_git.job(name, ws, "diff-head", ws, timeout=project_git.BUNDLE_TIMEOUT_S, cap=DIFF_LIMIT) \
            if r.returncode != EX_SANDBOX else r
        if EX_SANDBOX in (r.returncode, diff.returncode):
            why = diff.stderr.strip()[-200:]
            manifest.setdefault("skipped", []).append({"project": name, "why": why})
            say(_("{project}: its unpushed and uncommitted work is not in this backup (its git runs only as the "
                  "project, and that was refused: {why})", project=name, why=why))
        if r.returncode == 0:
            got.append("unpushed.bundle")
        else:
            (d / "unpushed.bundle").unlink()
        if diff.returncode == 0 and diff.stdout:   # over DIFF_LIMIT the job was stopped (TOO_BIG): not kept
            (d / "uncommitted.diff").write_bytes(diff.stdout)
            got.append("uncommitted.diff")
        for f in workspace_env_files(ws):
            rel = f.relative_to(ws)
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, d / rel)
            got.append(str(rel))
        if got:
            manifest["workspace"].append({"project": name, "files": got})
        else:
            d.rmdir()
    (STAGE / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    return manifest


# ---------- commands ----------

def cmd_run() -> int:
    try:
        ensure_repo()
        m = stage()
        say(_("stage: SQLite {sqlite}, bare repos {bundles}, workspaces with unpushed work {workspaces}",
              sqlite=len(m["sqlite"]), bundles=len(m["bundles"]), workspaces=len(m["workspace"])))
        # the stage directory is under .state, and .state itself is in include, so it isn't listed separately
        # (otherwise the snapshot would hold two copies)
        paths = [str(p) for p in included() if p.exists()]
        if not any(STAGE.is_relative_to(pathlib.Path(x)) for x in paths):
            paths.insert(0, str(STAGE))
        args = ["backup", "--tag", "nightly", "--json", "--exclude", str(hubconf.session_addresses_dir()),
                "--exclude", str(hubconf.secrets_dir() / "tmp"), "--exclude", str(hubconf.runtimes_dir()),
                "--exclude", str(hubconf.secrets_dir() / "credentials"),
                "--exclude", str(hubconf.secrets_dir() / "git-push")]
        for x in excludes():
            args += ["--exclude", x]
        r = restic(*args, *paths, capture=True, check=False)
        # exit 3: the snapshot was made but some files couldn't be read (a project's declared folder holding one it
        # can't read, a disk not granted): the rest of the night still runs, and what was missed is said
        partial = r.returncode == 3
        if r.returncode not in (0, 3):
            detail = (r.stderr or "")[-400:]
            raise RuntimeError(_("restic {cmd} failed (exit {code}): {detail}", cmd="backup", code=r.returncode,
                                 detail=detail) if detail else _("restic {cmd} failed (exit {code})", cmd="backup",
                                                                 code=r.returncode))
        if partial:
            say(_("Some files could not be read and are not in this snapshot: {detail}",
                  detail=(r.stderr or "").strip()[-400:]))
        summary = next((json.loads(l) for l in r.stdout.splitlines() if '"message_type":"summary"' in l), {})
        if migrate_paths.migration_open():
            say(_("The retention rules wait while brunna migrate-names is unfinished: its forget can't be undone, so "
                  "the snapshots from before the move are kept until --finish"))
        elif retention_due(now().date(), last_retention()):   # Sundays, or the first backup after a missed one
            restic(*forget_args(CFG.get("keep") or {}), capture=True)
            OUT.mkdir(parents=True, exist_ok=True)
            retention_file().write_text(now().date().isoformat() + "\n")
        restic("check", capture=True)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "last.json").write_text(json.dumps({
            "ok": True, "at": now().isoformat(), "snapshot": summary.get("snapshot_id"),
            "files": summary.get("total_files_processed"), "bytes": summary.get("total_bytes_processed"),
            "added_bytes": summary.get("data_added"), "manifest": m,
            **({"unreadable": (r.stderr or "").strip()[-2000:]} if partial else {})}, ensure_ascii=False, indent=1))
        say(_("Done: snapshot {snapshot}, {files} {files:file|files}, {mb} MB added", snapshot=str(summary.get("snapshot_id"))[:8],
              files=summary.get("total_files_processed"), mb=round((summary.get("data_added") or 0) / 1e6, 1)))
        return 0
    except Exception as e:
        return fail("run", repr(e))


def retention_file() -> pathlib.Path:
    """The day the retention rules last ran (retention_due); under OUT, read when called (tests move OUT)."""
    return OUT / "last-retention"


def last_retention() -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(retention_file().read_text().strip())
    except (OSError, ValueError):
        return None


def migrated() -> bool:
    """This instance's migrate-names is verified or finished, or the migrated stamp says nothing has an old name: only
    then can its snapshots be under two sets of paths."""
    if names_inventory.stamp() is not None:
        return True
    try:
        doc = migrate_paths.read_journal()
    except (OSError, ValueError):
        return False
    return bool(doc) and doc.get("status") in ("verified", "finished")


def forget_args(keep: dict) -> list[str]:
    """restic's retention. On a migrated instance it is grouped by host and tags, never by paths
    (docs/design/rename-migrate.md, "Backups"): a moved folder would start a group of its own, and a group that gets
    no new snapshots keeps its whole retention for good. Every snapshot this script makes is tagged nightly, so the
    snapshots from before and after a move are one group. Any other instance keeps restic's default grouping."""
    group = ["--group-by", "host,tags"] if migrated() else []
    return ["forget", "--prune", *group, "--keep-daily", str(keep.get("daily", 14)),
            "--keep-weekly", str(keep.get("weekly", 8)), "--keep-monthly", str(keep.get("monthly", 12))]


def retention_due(today: datetime.date, last: datetime.date | None) -> bool:
    """The retention rules run on Sundays. A machine that slept through Sunday applies them at its next backup
    instead of waiting a week (docs/design/newcomer-path.md B7): due when the last run is a week old or unknown."""
    if last == today:
        return False
    return today.weekday() == 6 or last is None or (today - last).days >= 7


VERIFY_PREFIX = "backup-verify-"
VERIFY_SPARE = 20 << 30   # what a restore test leaves free on the disk: everything else on the machine writes there too


def remove_tree(folder: pathlib.Path) -> None:
    """Removes a restored tree, its read-only folders included (rmtree alone leaves what is in them behind). Links are
    neither followed nor changed."""
    if folder.is_symlink():
        folder.unlink()
        return
    for root, dirs, _files in os.walk(folder):   # top down: a folder is opened up before it is listed
        for d in dirs:
            p = pathlib.Path(root, d)
            if not p.is_symlink():
                with contextlib.suppress(OSError):
                    p.chmod(0o700)
    shutil.rmtree(folder, ignore_errors=True)


def literal(path: pathlib.Path) -> str:
    """The path as a restic pattern that matches only itself."""
    return "".join("\\" + c if c in "\\*?[" else c for c in str(path))


def restore_size(*args: str) -> int:
    """The bytes a restore with these arguments would write, as restic says (nothing is written)."""
    out = restic(*args, "--dry-run", "--json", capture=True).stdout
    for line in reversed(out.splitlines()):
        with contextlib.suppress(ValueError):
            d = json.loads(line)
            if isinstance(d, dict) and d.get("message_type") == "summary":
                return int(d["total_bytes"])
    raise RuntimeError(_("restic did not say how much a restore would write"))


def in_snapshot(paths: list[pathlib.Path]) -> set[str]:
    """Which of these paths the latest snapshot holds."""
    if not paths:
        return set()
    out = restic("ls", "latest", "--json", *map(str, paths), capture=True).stdout
    found = set()
    for line in out.splitlines():
        with contextlib.suppress(ValueError):
            d = json.loads(line)
            if isinstance(d, dict) and isinstance(d.get("path"), str):
                found.add(d["path"])
    return found


def cmd_verify() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "verify.lock").open("w") as lock:   # one at a time: a run removes what an earlier one left behind
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            say(_("A restore test is already running; nothing was done"))
            return 1
        return verify()


def verify() -> int:
    # the whole latest backup: in the platform's private temp folder (denied to every sandbox both ways, never backed
    # up), not .state, which is backed up itself (docs/design/capabilities.md 11-08, A1)
    for old in hubconf.private_tmp().glob(f"{VERIFY_PREFIX}*"):   # a killed test's (cmd_verify holds the lock)
        remove_tree(old)
    tmp = pathlib.Path(tempfile.mkdtemp(prefix=VERIFY_PREFIX, dir=hubconf.private_tmp()))
    try:
        data = [e.path for e in declared()]
        args = ["restore", "latest", "--target", str(tmp)]
        for p in data:
            args += ["--exclude", literal(p)]
        size, free = restore_size(*args), shutil.disk_usage(tmp).free
        if size + VERIFY_SPARE > free:
            raise RuntimeError(_("not enough room for the restore test: it writes {size} GB and leaves {spare} GB free, and the "
                                 "disk has {free} GB free; nothing was restored", size=round(size / (1 << 30), 1),
                                 spare=VERIFY_SPARE >> 30, free=round(free / (1 << 30), 1)))
        restic(*args, capture=True)
        staged = next(tmp.rglob("backup-staging"), None)
        if staged is None:
            raise RuntimeError(_("The restored snapshot has no backup-staging"))
        m = json.loads((staged / "manifest.json").read_text())
        for name in m["sqlite"]:
            c = sqlite3.connect(staged / "sqlite" / f"{name}.db")
            if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError(_("integrity_check of the restored {name}.db is not ok", name=name))
        # `git bundle verify` needs a repository to run in, and the private temp folder is in none (an instance dir has
        # no repo above it): an empty one of its own (each bundle is --all, so it has nothing to look up there), named with
        # --git-dir (the owner's safe.bareRepository=explicit refuses a bare repo git finds from its cwd)
        repo = tmp / ".verify-repo"
        subprocess.run(["git", "init", "-q", "--bare", str(repo)], capture_output=True, check=True)
        for b in m["bundles"]:
            r = subprocess.run(["git", "--git-dir", str(repo), "bundle", "verify", str(staged / "git" / f"{b}.bundle")],
                               capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(_("The restored {bundle}.bundle failed verification: {err}", bundle=b,
                                     err=r.stderr.strip()[-200:]))
        need = [p for p in included() if p.exists()]
        left_out = {p for p in need if any(p == d or d in p.parents for d in data)}
        held = in_snapshot(sorted(left_out))
        missing = [str(p) for p in need if (str(p) not in held if p in left_out else not (tmp / str(p).lstrip("/")).exists())]
        if missing:
            raise RuntimeError(_("The restored snapshot is missing: {paths}", paths=", ".join(missing[:5])))
        restic("check", "--read-data-subset=10%", capture=True)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "last-verify.json").write_text(json.dumps({"ok": True, "at": now().isoformat(), "sqlite": m["sqlite"],
                                                          "bundles": len(m["bundles"])}, ensure_ascii=False))
        say(_("Restore test passed: {sqlite} SQLite, {bundles} {bundles:bundle|bundles}, the required directories all "
              "present ({dirs}), 10% data sample OK", sqlite=len(m["sqlite"]), bundles=len(m["bundles"]), dirs=len(need)))
        return 0
    except Exception as e:
        return fail("verify", repr(e))
    finally:
        remove_tree(tmp)


def main() -> int:
    a = sys.argv[1:]
    if a[:1] == ["run"]:
        return cmd_run()
    if a[:1] == ["verify"]:
        return cmd_verify()
    if a[:1] == ["snapshots"]:
        return restic("snapshots").returncode
    if a[:1] == ["restore"] and len(a) >= 2:
        include = a[a.index("--include") + 1] if "--include" in a else None
        before = switch_records_under(a[1]) if include else set()
        code = restic(*restore_args(a[1], include)).returncode
        if include:
            for f in restored_records(a[1], before):
                print(_("{path}: a switch record from the snapshot, removed (a restored project isn't rebuilt here)",
                        path=f))
        return code
    print(_(__doc__))
    return 2


if __name__ == "__main__":
    sys.exit(main())
