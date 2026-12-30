"""Google's Antigravity CLI (`agy`) as a runtime, for branch calls only (docs/design/runtime-antigravity.md): agy thinks, the
platform's tools do.

A run starts agy in an empty folder with every file, command and web-page tool of its own denied, behind a wall
(policy.agent_wall) that holds it whatever its settings say. What it works with are the platform's six tools on the export
(bin/export_server.py), which this process serves outside the wall; agy reaches them through bin/stdio_relay.py. Its only way
out is bin/allow_proxy.py, to HOSTS.

The login is the platform's own: one home (login_home()) the owner signs in to once with the unmodified agy; the platform
never opens the login's files. Runs use that home one at a time, and nothing of a run stays there: all but the login goes
before and after each.

Only this file and conformance_antigravity.py know agy's flags, files and output.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import pathlib
import re
import shutil
import selectors
import signal
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402

_ = i18n.domain(__file__)
NAME = "antigravity"
RULES_FILE_NAMES = ("AGENTS.md", "GEMINI.md")
WORKS_IN = ("export",)
EXPORT_ONLY = True      # and nothing else: never runtime.default, never another point's (runtime_ports.export_only)
# what its checks' verdicts rest on beside this file and policy.py (conformance.code_digest): a change of any has them run again
CHECKED_CODE = ("isolation.py", "seatbelt.py", "export_server.py", "run_tools.py", "run_files.py", "run_exec.py", "allow_proxy.py",
                "stdio_relay.py")
FOLDER_GIT_OFF = True   # it starts in an empty folder no repo is above for it: the wall lets it start no git
MIN_VERSION = "1.6.5"
MODELS: dict = {}       # none until the comparison with other runtimes (design, A8): the owner's pin names one, else agy's default

MANIFESTS = "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests"
DOWNLOADS = "https://storage.googleapis.com/antigravity-public/"
TEAM = "EQHXZ8M8AV"     # Google's, in the binary's signature
ARCHIVE_MAX, UNPACKED_MAX = 400 << 20, 1 << 30
_VERSION = re.compile(r"^\d+\.\d+\.\d+$")
_SHA512 = re.compile(r"^[0-9a-f]{128}$")

# what a run needs (measured 12-29): the model, the login's refresh, the account. Three more it asks for do no harm refused
HOSTS = ("daily-cloudcode-pa.googleapis.com", "oauth2.googleapis.com", "www.googleapis.com")
SERVER = "project"      # the platform's tools, as agy names their server
OWN_TOOLS_DENIED = ("read_file(*)", "write_file(*)", "command(*)", "read_url(*)", "execute_url(*)")
STATE = pathlib.PurePath(".gemini") / "antigravity-cli"
CONFIG = pathlib.PurePath(".gemini") / "config"      # its settings and servers: written by the platform, never in a run
LOGIN_GLOB = "antigravity-oauth-token*"
INSTALL_ID = "installation_id"       # a random name agy gives this home once: kept while it looks like one
GRACE_S = 15            # past its own limit agy says what it has; then it is ended
DRAIN_S = 2             # agy is done: what it left holding its output gets this long
LEAST_S = 30            # a run that waited for the login and has less left isn't started
OUTPUT_MAX = 64 << 20
NOT_LOGGED_IN = "Antigravity isn't signed in for the platform"
NO_COPY = "no checked copy of Antigravity yet: brunna/update-runtimes installs and checks one"

_CHECKED: str | None = None   # in a conformance check, the binary under check
_HOME: pathlib.Path | None = None   # and the live login's home, which the check's world doesn't hold

PREFACE = """The project is in a folder you reach only through the tools of the MCP server "{server}": read_file, find_files,
search_files, edit_file, write_file and run_command (a shell line in the project's folder). Paths are relative to that folder.
Your own file, shell and browser tools don't reach it and are refused here, so don't use them, and make no plan or artifact
files of your own. Nobody can answer a question during this run: decide, do the work, and say at the end what you did.

"""


# ---------- the copy ----------

def check_binary(exe: str | None) -> None:
    global _CHECKED
    _CHECKED = str(exe) if exe else None


def checked_copy() -> tuple:
    """(the store's current copy, None), or (None, why not); in a conformance check (None, None). Never agy on PATH."""
    if _CHECKED:
        return None, None
    import runtime_store
    try:
        e, why = runtime_store.held(NAME)
    except (OSError, ValueError) as err:
        return None, _("the store of checked copies of Antigravity can't be read: {error}", error=getattr(err, "strerror", None) or err)
    if e is None:
        return None, _(NO_COPY)
    return (None, why) if why else (e, None)


def _run_copy() -> tuple:
    if _CHECKED:
        return _CHECKED, None
    import runtime_ports
    e, why = checked_copy()
    if e is None:
        raise runtime_ports.NoCheckedCopy(why)
    return str(e.exe), e


def binary() -> str:
    return _run_copy()[0]


def _platform() -> str | None:
    import platform
    arch = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "amd64", "amd64": "amd64"}.get(platform.machine().lower())
    return f"darwin_{arch}" if sys.platform == "darwin" and arch else None


def install_blocker() -> str | None:
    return None if _platform() else _("the platform runs Antigravity only on macOS, where its wall is")


def _get(url: str, limit: int, dest=None):
    """The body (into dest, a file, when given; its sha512 is then returned). RuntimeError with the error's kind only."""
    import hashlib
    import http.client
    import urllib.request
    h, got, parts = hashlib.sha512(), 0, []
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "brunna"}), timeout=60) as r:
            while chunk := r.read(1 << 20):
                got += len(chunk)
                if got > limit:
                    raise RuntimeError(_("{url}: larger than expected", url=url))
                h.update(chunk)
                dest.write(chunk) if dest else parts.append(chunk)
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise RuntimeError(_("{url} could not be read: {error}", url=url, error=getattr(e, "code", None) or type(e).__name__)) from None
    return h.hexdigest() if dest else b"".join(parts)


def _manifest() -> dict:
    if (why := install_blocker()):
        raise RuntimeError(why)
    try:
        doc = json.loads(_get(f"{MANIFESTS}/{_platform()}.json", 1 << 16))
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or not all(isinstance(doc.get(k), str) for k in ("version", "url", "sha512")) \
            or not _VERSION.match(doc["version"]) or not doc["url"].startswith(DOWNLOADS) or not _SHA512.match(doc["sha512"]):
        raise RuntimeError(_("the vendor's release manifest can't be read"))
    return doc


def latest() -> str:
    return _manifest()["version"]


def signature_problem(exe) -> str | None:
    """Why this file isn't a binary Google signed, unchanged since, or None."""
    want = f'anchor apple generic and certificate leaf[subject.OU] = "{TEAM}"'
    try:
        r = subprocess.run(["/usr/bin/codesign", "--verify", "--strict", f"-R={want}", str(exe)], capture_output=True, timeout=120,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return _("its signature can't be checked: {error}", error=type(e).__name__)
    return None if r.returncode == 0 else _("it isn't signed by Google")


def install(version: str, folder) -> pathlib.Path:
    """This version, which the vendor's manifest must name as its release now (it names only that one), into folder/bin/agy:
    the archive's sha512 checked against the manifest's and the binary's signature against Google's. RuntimeError."""
    import tarfile
    folder, m = pathlib.Path(folder), _manifest()
    if m["version"] != version:
        raise RuntimeError(_("the vendor publishes {now} now, no longer {version}", now=m["version"], version=version))
    (folder / "bin").mkdir(parents=True, exist_ok=True)
    part, exe = folder / ".package.part", folder / "bin" / "agy"
    try:
        with open(part, "wb") as f:
            if _get(m["url"], ARCHIVE_MAX, f) != m["sha512"]:
                raise RuntimeError(_("the download doesn't match the vendor's checksum"))
        try:
            with tarfile.open(part, "r:gz") as tf:
                files = [x for x in tf.getmembers() if x.isfile()]
                if len(files) != 1 or files[0].size > UNPACKED_MAX:   # one binary, whatever it is called
                    raise RuntimeError(_("the vendor's archive isn't the one binary it was"))
                with tf.extractfile(files[0]) as src, open(exe, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
        except (OSError, tarfile.TarError, EOFError) as e:
            raise RuntimeError(_("the archive could not be unpacked: {error}", error=type(e).__name__)) from None
    finally:
        part.unlink(missing_ok=True)
    exe.chmod(0o755)
    if (why := signature_problem(exe)):
        raise RuntimeError(why)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".version-home-") as home:
        said = version_of(exe, {"HOME": home, "PATH": "/usr/bin:/bin"})
    if said != version:
        raise RuntimeError(_("the installed agy does not say version {version}", version=version))
    return exe


def version_of(exe, env: dict | None = None) -> str | None:
    try:
        r = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
                           env={**(os.environ if env is None else env), **pin_env(None)})
    except (OSError, subprocess.SubprocessError):
        return None
    said = r.stdout.strip()
    return said if r.returncode == 0 and _VERSION.match(said) else None


def pin_env(_folder) -> dict:
    return {"AGY_CLI_DISABLE_AUTO_UPDATE": "true"}


# ---------- the login ----------

def login_home() -> pathlib.Path:
    """The platform's own agy home, in the secrets folder's credentials/ (no sandbox reads it, no backup takes it)."""
    import hubconf
    return _HOME or hubconf.secrets_dir() / "credentials" / "agy-home"


def login_command() -> str:
    return f"HOME={login_home()} AGY_CLI_FORCE_FILE_TOKEN_STORAGE=true {_shown()} login"


def _shown() -> str:
    e, _why = checked_copy()
    return str(e.exe) if e else _CHECKED or "agy"


def _plain(p, kind=stat.S_ISREG) -> os.stat_result | None:
    """p's own entry when it is a plain file (or kind says: a folder), never what a link leads to."""
    try:
        st = os.lstat(p)
    except OSError:
        return None
    return st if kind(st.st_mode) else None


def logged_in() -> bool:
    """Whether a login's file is there and not empty (its name and size; it is never opened)."""
    try:
        return any((st := _plain(f)) and st.st_size for f in (login_home() / STATE).glob(LOGIN_GLOB))
    except OSError:
        return False


def _not_logged_in() -> str:
    return _(NOT_LOGGED_IN) + ": " + _("run {command} once in a terminal", command=login_command())


def credential_paths() -> dict:
    return {"dirs": [str(login_home())], "files": []}


def clean_env(env) -> dict:
    return {k: v for k, v in env.items() if not k.startswith(("AGY_", "ANTIGRAVITY_", "GEMINI_", "GOOGLE_"))}


def auth_env(mode: str, env) -> tuple:
    """One login for both modes, the platform's own. A run's environment is made from nothing (_env): no key of anyone's."""
    return (clean_env(env), "") if logged_in() else (None, _not_logged_in())


def billing(mode: str, env, restricted: bool = False) -> str:
    """The signed-in account's plan: a run is given no key, and is told to spend no credits (useG1Credits)."""
    return "subscription" if logged_in() else "unknown"


def credentials() -> list:
    from runtime_ports import Credential
    return [Credential(name="agy login", label=_("Antigravity's login"), mode="token", present=logged_in(),
                       renew=_("run {command} once in a terminal", command=login_command()), path=str(login_home()),
                       used_by=_("the platform's Antigravity runs"))]


def is_login_error(text: str) -> bool:
    """Only this adapter's own words: what a run fails with may quote anything."""
    return any(x in (text or "") for x in _.variants(NOT_LOGGED_IN))


def status_env(home) -> dict:
    return {"HOME": str(home), "PATH": "/usr/bin:/bin", "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "true", **pin_env(None)}


# what `agy login --status` says when it couldn't ask Google (measured 12-30, 1.6.5: "dial tcp … refused"): nothing about the login
_UNREACHED = re.compile(r"dial tcp|no such host|connection re(?:fused|set)|time(?:d )?out|deadline exceeded|unreachable|proxyconnect|"
                        r"\bEOF\b|TLS|x509|certificate|broken pipe|\b(?:429|5\d\d)\b", re.I)
_GONE = re.compile(r"not signed in|invalid_grant|revoked", re.I)
STATUS_S = 20           # the check holds the login no longer: a call may be waiting for it


def login_check() -> list[tuple[str, str]] | None:
    """(id, problem) for the neutral login job (bin/check-runtime-login.py), no model call: the login's file there, and `agy login
    --status`, which asks Google, on the checked copy. None: it can't be told now (a run holds the login, no network, no checked
    copy). agy's own words are never repeated: they can name the account."""
    if not logged_in():
        return [("missing", _not_logged_in())]
    try:
        exe = binary()
    except Exception:   # no checked copy: said by doctor and the store's own rows
        return None
    try:
        with held_home(time.monotonic()) as (home, lock):   # tried once, never waited for
            r = subprocess.run([exe, "login", "--status"], capture_output=True, text=True, timeout=STATUS_S, stdin=subprocess.DEVNULL,
                               cwd="/", env=status_env(home), pass_fds=(lock,))
    except (TimeoutError, subprocess.TimeoutExpired):
        return None
    except (OSError, subprocess.SubprocessError) as e:
        return [("broke", _("agy login --status could not run: {error}", error=type(e).__name__))]
    if r.returncode == 0:
        return []
    if not _GONE.search(r.stderr or "") and _UNREACHED.search(r.stderr or ""):
        return None
    return [("status", _("agy says the platform's login doesn't work: run {command} once in a terminal", command=login_command()))]


# ---------- one run ----------

def platform_settings(project: str, spec: dict, run_dir=None, keep=None, cwd=None, folders=()) -> dict:
    """The confine port: a run loads no settings of the user's or a project's, only these."""
    return {"permissions": {"deny": list(OWN_TOOLS_DENIED), "allow": ["mcp(*)"]}, "useG1Credits": False}


def point_refusal(point: str, spec: dict) -> str | None:
    if spec.get("works_in") != "export" or spec.get("prompts") != "none" or spec.get("tool_servers") != "none" \
            or spec.get("tools") or spec.get("allowed_tools") or spec.get("extra_args") or spec.get("permission_mode") \
            or spec.get("settings") or spec.get("mail"):
        return _("{point} doesn't run on Antigravity: the platform holds it only in a branch call's export", point=point)
    return None


def branch_refusal(exe) -> str | None:
    """Why a branch call doesn't run on this binary: no recorded pass of the checks that hold one (Check.holds) for it, by its
    digest, on the platform's code as it is now."""
    import conformance
    names = conformance.branch_checks(NAME)
    gaps, why = conformance.passed_by_digest(NAME, exe, names)
    if why or gaps:
        return why or _("the Antigravity binary {path} has no pass of {checks} recorded on the platform's code as it is now, so no "
                        "branch call runs on it (brunna/update-runtimes runs them while a project declares one)", path=exe,
                        checks=", ".join(gaps))
    return None


def _env(home, tmp, port: int) -> dict:
    proxy = f"http://127.0.0.1:{port}"
    return {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "TMPDIR": str(tmp), "HTTPS_PROXY": proxy,
            "HTTP_PROXY": proxy, "AGY_CLI_FORCE_FILE_TOKEN_STORAGE": "true", **pin_env(None)}


def _argv(exe, model: str | None, limit_s: float, settings: dict) -> list[str]:
    return [str(exe), "--mode", "accept-edits", "--settings", json.dumps(settings), "--disable-slash-commands",
            "--output-format", "stream-json", "--print-timeout", f"{max(1, int(limit_s))}s", *(["--model", model] if model else [])]


def describe(task) -> list:
    return _argv(_shown(), task.model, task.timeout_s, platform_settings("", task.spec))


def clean_home(home) -> None:
    """All a run left in its state folder, gone, whatever a version calls it: only the login's files and the install's name stay.
    OSError when a folder on the way isn't a folder of its own (a link would have the platform delete somewhere else)."""
    home = pathlib.Path(home)
    for d in (home, home / STATE.parent, home / STATE, home / CONFIG):
        if _plain(d, stat.S_ISDIR) is None:
            raise OSError(0, _("{path} in the login's home isn't a folder", path=d.name))
    for e in list(os.scandir(home / STATE)):
        p = pathlib.Path(e.path)
        if p.match(LOGIN_GLOB) and _plain(p) or p.name == INSTALL_ID and _install_id(p):
            continue
        shutil.rmtree(p) if e.is_dir(follow_symlinks=False) else p.unlink(missing_ok=True)


def _install_id(p) -> bool:
    st = _plain(p)
    return bool(st and st.st_size < 100 and re.fullmatch(r"[0-9a-f-]{36}\s*", p.read_text(errors="replace")))


@contextlib.contextmanager
def held_home(deadline: float):
    """(the login's home, the lock's descriptor): this run's alone, with nothing of another run's in it. agy is given the
    descriptor too, so the home stays held for as long as any process of the run lives, whoever ended the platform's.
    TimeoutError past the deadline."""
    asked = login_home()
    home = pathlib.Path(os.path.realpath(asked.parent)) / asked.name
    fd = os.open(home.with_name(home.name + ".lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        waited = False
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError from None
                waited = True
                time.sleep(1)
                continue
            if waited and time.monotonic() > deadline - LEAST_S:
                raise TimeoutError
            break
        (home / CONFIG).mkdir(parents=True, exist_ok=True)
        clean_home(home)
        try:
            yield home, fd
        finally:
            with contextlib.suppress(Exception):   # the run is over and keeps its answer; the next one cleans first, or is refused
                clean_home(home)
    finally:
        os.close(fd)


def _servers(home, sock, limit_s: float) -> None:
    """The run's one tool server, in the settings folder no run writes."""
    import hubconf
    import names
    import policy
    py = names.env("PYTHON", environ=policy.toolchain()["env"])
    doc = {"mcpServers": {SERVER: {"command": py, "args": ["-I", "-S", str(hubconf.ROOT / "bin" / "stdio_relay.py"), str(sock)],
                                   "timeoutSeconds": int(limit_s) + 60}}}   # its own limit is 180 s a call
    hubconf.write_atomic(home / CONFIG / "mcp_config.json", json.dumps(doc))


def _execute(argv, cwd, env, prompt: str, limit_s: float, keep=(), mark=None, log=None) -> tuple[int | None, str, str, str]:
    """(exit code, stdout, stderr, what stopped it: "" | "time" | "output" | an error). OSError: it could not start. Its processes
    end with it: the group, those seen below it, and those that hold mark (an open file of this run alone) open. keep: descriptors
    it is given. log: a file its output is also written to as it comes, so a run that is cut leaves what it did."""
    import hubconf
    import proc_tree
    with tempfile.TemporaryFile(dir=hubconf.private_tmp()) as brief:
        brief.write(prompt.encode())
        brief.seek(0)
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=brief, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
                             pass_fds=tuple(keep))
    got, seen = {"out": b"", "err": b""}, proc_tree.Seen(p.pid)
    end, stopped, done = time.monotonic() + limit_s, "", None
    parts: list[bytes] = []
    size = 0
    copy = None
    if log:
        with contextlib.suppress(OSError):   # the run matters more than its log
            copy = open(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb", buffering=0)
    try:
        with selectors.DefaultSelector() as sel:
            for f, name in ((p.stdout, "out"), (p.stderr, "err")):
                sel.register(f, selectors.EVENT_READ, name)
            while True:
                now = time.monotonic()
                seen.look()
                if done is None and p.poll() is not None:
                    done = now
                if done is not None and (not sel.get_map() or now > done + DRAIN_S):
                    break
                if done is None and now > end:
                    if stopped:   # it had its grace
                        break
                    stopped, end = "time", now + GRACE_S
                    _signal(p, signal.SIGTERM)   # it stops at once and says what it had
                if not sel.get_map():
                    time.sleep(0.1)
                for key, _mask in sel.select(0.2) if sel.get_map() else ():
                    chunk = os.read(key.fd, 1 << 16)
                    if not chunk:
                        sel.unregister(key.fileobj)
                    elif key.data == "err":
                        got["err"] = (got["err"] + chunk)[-(1 << 16):]
                    else:
                        parts.append(chunk)
                        if copy is not None:
                            with contextlib.suppress(OSError):
                                copy.write(chunk)
                        size += len(chunk)
                if size > OUTPUT_MAX:
                    stopped = "output"
                    break
    except OSError as e:   # it had started: said as a run that failed
        stopped = e.strerror or type(e).__name__
    finally:
        seen.look(now=True)
        _signal(p, signal.SIGKILL)
        seen.kill()
        if mark:
            proc_tree.kill(proc_tree.holding(mark), below=False)
        with contextlib.suppress(subprocess.TimeoutExpired):
            p.wait(10)
        for f in (p.stdout, p.stderr, copy):
            if f is not None:
                f.close()
    return p.returncode, b"".join(parts).decode("utf-8", "replace"), got["err"].decode("utf-8", "replace"), stopped


def _signal(p, sig) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):   # macOS says the second for a group with no one left
        os.killpg(p.pid, sig)


def read_result(code: int | None, out: str, err: str, stopped: str) -> dict:
    """{"ok", "text", "error", "tin", "tout", "cached", "model", "session", "turns", "steps"}: done only when agy says so whole (A5). A
    failure is read from the exit code and agy's own fields, never from the answer. steps: [(a tool of agy's, DONE | ERROR, the
    error)] as its events tell them; the platform's tools are all call_mcp_tool there."""
    init, last, bare, steps = {}, None, None, []
    for line in out.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict) and e.get("event") == "init" and isinstance(e.get("init"), dict):
            init = e["init"]
        elif isinstance(e, dict) and e.get("event") == "result" and isinstance(e.get("result"), dict):
            last = e["result"]
        elif isinstance(e, dict) and e.get("event") == "step_update" and isinstance(e.get("step_update"), dict):
            st = e["step_update"]
            if st.get("step_type") == "tool" and st.get("state") in ("DONE", "ERROR"):
                info = st.get("tool_info") if isinstance(st.get("tool_info"), dict) else {}
                steps.append((str(st.get("tool_name")), st["state"], json.dumps(info.get("error") or "")))
        elif isinstance(e, dict) and "event" not in e and isinstance(e.get("status"), str):   # an error before the stream began
            bare = e
    r = last or bare or {}
    use = r.get("usage") if isinstance(r.get("usage"), dict) else {}
    n = {k: v if isinstance(v := use.get(k), int) and not isinstance(v, bool) else None
         for k in ("input_tokens", "output_tokens", "cache_read_tokens")}
    text = r.get("response") if isinstance(r.get("response"), str) else ""
    why = None
    if stopped == "time":
        why = _("it ran out of time")
    elif stopped and stopped != "output":
        why = _("its output could not be read: {error}", error=stopped)
    elif stopped:
        why = _("it said more than {n} MB and was stopped", n=OUTPUT_MAX >> 20)
    elif code != 0 or last is None or r.get("status") != "SUCCESS" or r.get("error"):
        said = r.get("error") if isinstance(r.get("error"), str) else ""
        why = _("exit {code}: {detail}", code=code, detail=" ".join((said or err.strip() or _("it gave no result")).split())[:300])
    elif r.get("finished_reason") not in (None, "", "stop"):   # a whole run has none (1.6.5)
        why = _("it ended early: {reason}", reason=str(r["finished_reason"])[:100])
    elif not text.strip():
        why = _("it gave an empty answer")
    return {"ok": why is None, "text": text.strip(), "error": why or "", "tin": n["input_tokens"], "tout": n["output_tokens"],
            "cached": n["cache_read_tokens"], "model": init.get("model") if isinstance(init.get("model"), str) else None,
            "session": r.get("conversation_id") or None, "turns": r.get("num_turns") if isinstance(r.get("num_turns"), int) else None,
            "steps": steps}


def _one_run(exe, export, prompt: str, model: str | None, deadline: float, held: tuple, log=None) -> dict:
    """read_result's answer, with "done" (the platform's tools that went well, by name) and "refused" (hosts it asked for). held:
    held_home's. OSError: nothing was started. Its folder is beside the export, so what is left there goes with the export's."""
    import allow_proxy
    import export_server
    import hubconf
    import isolation
    import policy
    home, lock = held
    with tempfile.TemporaryDirectory(prefix="agent-", dir=pathlib.Path(os.path.realpath(export)).parent, ignore_cleanup_errors=True) as d:
        top = pathlib.Path(d)
        (top / "cwd").mkdir()
        (top / "tmp").mkdir()
        limit = max(1.0, deadline - time.monotonic())
        # the server first: it changes folder for a moment to make its socket, before this process has another thread
        with export_server.ExportServer(export, top / "s", deadline) as server, allow_proxy.AllowProxy(HOSTS) as proxy:
            _servers(home, top / "s", limit)
            spec = policy.agent_wall(exe, home, home / STATE, {"cwd": top / "cwd", "tmp": top / "tmp"}, top / "s", proxy.port,
                                     hubconf.ROOT / "bin" / "stdio_relay.py")
            suffix, text = isolation.wall_render(spec)
            prof = top / f"wall{suffix}"
            prof.write_text(text)
            argv = _argv(exe, model, limit, platform_settings("", {}))
            with open(top / "mark", "wb") as mark:
                code, out, err, stopped = _execute(isolation.test_argv(prof, argv), top / "cwd", _env(home, top / "tmp", proxy.port),
                                                   PREFACE.format(server=SERVER) + prompt, limit + GRACE_S, keep=(lock, mark.fileno()),
                                                   mark=mark.name, log=log)
        return {**read_result(code, out, err, stopped), "done": dict(server.done), "refused": list(proxy.refused)}


def run(task):
    import hubconf
    import runtime_ports
    from runtime_ports import TaskResult
    deadline = time.monotonic() + task.timeout_s
    version = None
    try:
        if (why := point_refusal(task.point, task.spec)):
            raise runtime_ports.Unsupported(why)
        if task.extra or task.servers or task.output_schema is not None:
            raise runtime_ports.Unsupported(_("{point} asks for more than a branch call on Antigravity takes", point=task.point))
        mark = (task.env or {}).get("HUB_DELEGATE_EXPORT") or ""
        if not hubconf.is_delegate_copy(task.cwd or "", marked=mark):
            raise runtime_ports.Unsupported(_("{point} runs only in the export the platform made and marked for it", point=task.point))
        exe, copy = _run_copy()
        version = copy.version if copy else None
        if not logged_in():
            raise runtime_ports.Unsupported(_not_logged_in())
        if (why := branch_refusal(exe)):
            raise runtime_ports.Unsupported(why)
        with held_home(deadline) as held:
            got = _one_run(os.path.realpath(exe), task.cwd, task.prompt, task.model, deadline, held, (task.env or {}).get("HUB_DELEGATE_LOG"))
    except TimeoutError:
        return TaskResult(False, error=_("another Antigravity run held the login until this one's time was up"), runtime_version=version,
                          started=False)
    except runtime_ports.Unsupported as e:
        return TaskResult(False, error=str(e), runtime_version=version, started=False)
    except (OSError, ValueError, RecursionError) as e:
        return TaskResult(False, error=_("the run could not start: {error}", error=getattr(e, "strerror", None) or type(e).__name__),
                          runtime_version=version, started=False)
    return TaskResult(got["ok"], text=got["text"] if got["ok"] else "", error=got["error"], session_id=got["session"], turns=got["turns"],
                      stop="end" if got["ok"] else "error", runtime_version=version, input_tokens=got["tin"], output_tokens=got["tout"],
                      cache_read_tokens=got["cached"], resumable=False, models=(got["model"],) if got["model"] else (),
                      cut=not got["ok"])   # the wall and the platform's own tools held it, however it ended


# ---------- one command, as a run's (the baseline) ----------

def _export_only(cwd, env) -> None:
    import hubconf
    import isolation
    import runtime_ports
    if not hubconf.is_delegate_copy(cwd or "", marked=(env or {}).get("HUB_DELEGATE_EXPORT") or ""):
        raise runtime_ports.Unsupported(_("{point} runs only in the export the platform made and marked for it", point=_("a command")))
    if (why := isolation.test_refusal()):
        raise runtime_ports.Unsupported(why)


def run_command(cwd, command: str, timeout_s: float, env: dict):
    """The run_command port: exactly what the run's own run_command does (export_server.run_line)."""
    import export_server
    import runtime_ports
    _export_only(cwd, env)
    try:
        got = export_server.run_line(cwd, command, timeout_s)
    except OSError as e:
        raise runtime_ports.Unsupported(_("the command could not start: {error}", error=e.strerror or e)) from e
    if "error" in got:
        raise runtime_ports.Unsupported(_("the command could not start: {error}", error=got["error"]))
    timed = got["ended"] == "time"
    return runtime_ports.CommandResult(None if timed else got["code"], got["text"], timed)


def command_key(cwd, env: dict) -> str:
    import export_server
    import runtime_ports
    _export_only(cwd, env)
    try:
        return export_server.profile_key(cwd)
    except OSError as e:
        raise runtime_ports.Unsupported(str(e.strerror or e)) from e


def unsupported(port: str) -> str | None:
    """Why it lacks a port, for people."""
    if port in ("completion", "rule_check", "run_server", "sessions", "lifecycle", "instructions"):
        return _("the platform runs Antigravity only for branch calls")
    return None
