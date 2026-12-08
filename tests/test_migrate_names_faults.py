"""brunna migrate-names killed at every point where it writes (docs/design/rename-migrate.md, "As built": a crash at any
point): each journal save, file write, rename, removal and link, call of the platform's own command (and each file the
user-settings child writes) and call of a tool (a commit, sync-local-setup, an MCP registration) in a forward --apply.
Then the same instance is resumed (verified: every unit running, the user-level hooks current and trusted, the project's
own tool file and the MCP registration as the migration makes them) and, from the same crash, rolled back (rolled-back,
exit 0: the folders back, every unit running, the hooks current and trusted, the tracked files byte for byte as they
were). Each point inside a --rollback is killed too, then --rollback run again. Variants: the owner adds a line to an
owner's file and a key to a project's tool file between the crash and the resume or rollback (the line survives
either), crash → resume → rollback chains, and a run where the owner says no to the owner's files.

The crash is the command's own test hook (bin/crash_points.py: MIGRATE_CRASH_AT ends the process at once before the
n-th point, as a kill would), honoured only under a HOME that isn't the account's. One fixture instance with an owner's
file (with text beyond ASCII) and a project's own tool file with CRLF line endings, a user-level file with CRLF
(Claude Code's folder marketplace), the user-level Claude Code hooks (installed as the owner installs them, then laid
out at four spaces with no final newline, which the platform's update writes again at two) and Codex's, the MCP server
registered under the old name (through a stand-in `claude` command that edits ~/.claude.json as the real one does),
units and a bus (tests/migrate_fixture.py). An owner's edit between a crash and the rollback is turned back in place
and said as a note (rolled back all the same, exit 0) when the migration had journalled that file before the crash. Every tracked file is compared byte for byte but Claude Code's ~/.claude.json, which both
ways rewrite as Claude Code writes it (indent 2): by its content.

Slow (a few runs of the command per point): only when BRUNNA_MIGRATE_FAULTS is set, to "all" or a step ("5": every
fifth point), e.g.

    BRUNNA_MIGRATE_FAULTS=all bin/py -m unittest tests.test_migrate_names_faults

A few fixed points run in the gate: tests/test_migrate_names_faults_gate.py.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import migrate_fixture as mf  # noqa: E402
import test_migrate_names_e2e as e2e  # noqa: E402

OLD, NEW = mf.OLD, mf.NEW
FAULTS = os.environ.get(mf.names.ENV_NEW + "MIGRATE_FAULTS", "")

FAKE_CLAUDE = """#!%(py)s
# the tests' stand-in for Claude Code's command: its MCP registrations in ~/.claude.json, as `claude mcp add|remove
# --scope user` make them (an add of a name already there and a remove of one that isn't fail, as the real ones do)
import json, os, pathlib, sys
a = sys.argv[1:]
f = pathlib.Path(os.environ["HOME"]) / ".claude.json"
if a[:1] == ["--version"]:
    print("2.1.0 (Claude Code)")
    sys.exit(0)
if a[:2] in (["mcp", "add"], ["mcp", "remove"]) and a[2:4] == ["--scope", "user"]:
    d = json.loads(f.read_text())
    servers = d.setdefault("mcpServers", {})
    name = a[4]
    if a[1] == "add":
        if name in servers:
            sys.exit("MCP server %%s already exists in user config" %% name)
        cmd = a[a.index("--") + 1:]
        servers[name] = {"type": "stdio", "command": cmd[0], "args": cmd[1:], "env": {}}
    elif name not in servers:
        sys.exit("No user-scoped MCP server found with name: %%s" %% name)
    else:
        del servers[name]
    f.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\\n")
    sys.exit(0)
sys.exit("not in the stand-in: %%s" %% a)
"""


def chosen(points: int) -> list[int]:
    step = 1 if FAULTS == "all" else max(1, int(FAULTS or 1))
    picked = list(range(1, points + 1, step))
    return picked if not picked or picked[-1] == points else [*picked, points]


class FaultBase(e2e.Base):
    """The fixture and the oracles; the sweeps are in Faults, the gate's few points in the _gate module."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        i, h = cls.i, cls.i.home
        try:
            # an owner's file (the checkout's rules file, outside any block), a project's own tool file, the user-level
            # hooks of both coding agents. The owner's file and the tool file with CRLF
            # line endings: each must come back byte for byte
            (h / OLD / "CLAUDE.local.md").write_bytes(f"local\r\nsee {h / OLD}/docs\r\nnotes: café ✓ naïve Ω\r\n".encode())
            f = h / "workspace" / "alpha" / ".claude" / "settings.json"
            f.parent.mkdir(exist_ok=True)
            f.write_bytes(json.dumps({"hooks": {"Stop": [{"hooks": [{
                "type": "command", "command": f"{h / OLD}/bin/py {h / OLD}/bin/x"}]}]}}, indent=2)
                .replace("\n", "\r\n").encode() + b"\r\n")
            # Claude Code's own file, compact and with text beyond ASCII: the migration and the rollback rewrite its
            # entries as Claude Code writes the file (indent 2), so it is compared by its content (cls.same)
            cj = h / ".claude.json"
            doc = json.loads(cj.read_text())
            doc["projects"][str(h / "workspace" / "café")] = {"note": "é ✓"}
            cj.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False) + "\n")
            for rt in ("claude", "codex"):
                mf.run([str(h / OLD / "bin" / "brunna"), "user-settings", "--install", "--runtime", rt], i.env,
                       cwd=str(h))
            # Claude Code's worktree hooks, installed as the owner installs them (merge-hook-settings.py --worktree);
            # the owner's editor then keeps the file at four spaces with no final newline: the update writes it again
            # at two, and the rollback must still give these bytes back
            cs = h / ".claude" / "settings.json"
            cs.parent.mkdir(parents=True, exist_ok=True)
            mf.run([str(h / OLD / "bin" / "py"), str(h / OLD / "bin" / "merge-hook-settings.py"), "--worktree",
                    str(cs)], i.env, cwd=str(h / OLD))
            cs.write_text(json.dumps(json.loads(cs.read_text()), indent=4, ensure_ascii=False))
            assert "worktree-memory.sh" in cs.read_text()
            # a user-level file the platform knows (Claude Code's folder marketplace, naming the checkout) with CRLF
            us = h / ".claude" / "plugins" / "known_marketplaces.json"
            us.write_bytes(us.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
            # Claude Code's command (a stand-in), with the platform's MCP server registered under the old name as init
            # registers it
            fake = h / ".local" / "bin" / "claude"
            fake.parent.mkdir(parents=True, exist_ok=True)
            fake.write_text(FAKE_CLAUDE % {"py": mf.BASE_PY})
            fake.chmod(0o755)
            mf.run([str(h / OLD / "bin" / "py"), "-c",
                    "import sys, subprocess; sys.path.insert(0, 'bin'); import migrate_names as mn, names; "
                    "ah = mn._agenthub(); info = ah.agent_presets()['claude']; "
                    "subprocess.run(ah.mcp_argv(info['mcp_register'], names.old('cli')), env=ah.agent_env(info), "
                    "check=True)"], i.env, cwd=str(h / OLD))
            assert mf.names.old("cli") in json.loads(cj.read_text()).get("mcpServers", {})
            shutil.rmtree(i.pristine / "home")
            shutil.copytree(h, i.pristine / "home", symlinks=True)
        except BaseException:
            shutil.rmtree(cls.base, ignore_errors=True)
            raise
        cls.tracked = {p: cls.read(p) for p in cls.tracked_paths()}

    def setUp(self):
        super().setUp()
        self.expected = dict(self.tracked)

    @classmethod
    def tracked_paths(cls) -> list[pathlib.Path]:
        h = cls.i.home
        return [h / OLD / "CLAUDE.local.md", h / "workspace" / "alpha" / ".claude" / "settings.json",
                h / "workspace" / "alpha" / "CLAUDE.local.md", h / ".claude" / "settings.json",
                h / ".codex" / "hooks.json", h / ".codex" / "config.toml", h / ".claude.json",
                h / ".claude" / "plugins" / "known_marketplaces.json",
                h / f".{OLD}" / "config" / "hub.json"]

    @staticmethod
    def read(p: pathlib.Path) -> bytes | None:
        try:
            return p.read_bytes()
        except OSError:
            return None

    # ---------- running ----------

    def run_cli(self, *flags, crash_at: int | None = None, log: pathlib.Path | None = None, answers="y"):
        env = dict(self.i.env)
        if crash_at is not None:
            env[mf.names.env_names("MIGRATE_CRASH_AT")[1]] = str(crash_at)
            env[mf.names.env_names("MIGRATE_CRASH_LOG")[1]] = str(log)
        wrapper = next(w for w in (self.home / OLD / "bin" / "brunna", self.home / NEW / "bin" / "brunna")
                       if w.exists())
        return mf.with_terminal([str(wrapper), "migrate-names", *flags], env, cwd=str(self.home), answers=answers)

    def count(self, *flags) -> list[str]:
        """The points of a run, each as the log has it (kind and what), the run left done."""
        log = self.i.base / "crash-count.log"
        log.unlink(missing_ok=True)
        rc, out = self.run_cli(*flags, crash_at=0, log=log)
        self.assertEqual(rc, 0, out)
        lines = [re.sub(r"\.[0-9a-f]{16}\.tmp|\.\d+\.(tmp|link)", ".X.tmp", x) for x in log.read_text().splitlines()]
        kinds: dict[str, int] = {}
        for line in lines:
            kinds[line.split()[0]] = kinds.get(line.split()[0], 0) + 1
        print(f"\n{' '.join(flags)}: {len(lines)} points {kinds}", file=sys.stderr)
        self.points = lines
        return lines

    def crash(self, flags, n: int) -> str:
        """The point crashed at, which must be the counted run's n-th."""
        log = self.i.base / "crash.log"
        log.unlink(missing_ok=True)
        rc, out = self.run_cli(*flags, crash_at=n, log=log)
        lines = log.read_text().splitlines()
        self.assertEqual((rc, len(lines)), (75, n), f"point {n}: not stopped there\n{out[-3000:]}")
        what = re.sub(r"\.[0-9a-f]{16}\.tmp|\.\d+\.(tmp|link)", ".X.tmp", lines[-1])
        self.assertEqual(what, self.points[n - 1], f"point {n}: another point than the counted run's")
        return what

    def snapshot(self, name: str) -> pathlib.Path:
        d = self.i.base / name
        shutil.rmtree(d, ignore_errors=True)
        shutil.copytree(self.home, d, symlinks=True)
        return d

    def back_to(self, snap: pathlib.Path) -> None:
        shutil.rmtree(self.home)
        shutil.copytree(snap, self.home, symlinks=True)
        shutil.rmtree(self.i.base / "tmp", ignore_errors=True)
        (self.i.base / "tmp").mkdir()

    def journal_or_none(self) -> dict | None:
        p = self.home / ".local" / "state" / NEW / "migrate-names.json"
        return json.loads(p.read_text()) if p.exists() else None

    # ---------- the owner's edits ----------

    def owner_file(self) -> pathlib.Path:
        """The checkout's rules file where it is now: the checkout moved or not."""
        h = self.home
        return h / NEW / "CLAUDE.local.md" if (h / NEW).is_dir() and not (h / NEW).is_symlink() else \
            h / OLD / "CLAUDE.local.md"

    def tool_file(self) -> pathlib.Path:
        return self.home / "workspace" / "alpha" / ".claude" / "settings.json"

    def journalled(self) -> list[pathlib.Path]:
        """The owner's file and the tool file, each where it is now, that the journal holds a copy of: an edit to one is
        a note at the rollback."""
        files = (self.journal_or_none() or {}).get("files") or {}
        return [f for f in (self.owner_file(), self.tool_file()) if str(f) in files]

    def owner_edits(self) -> None:
        """Between a crash and the next run: a line of the owner's own in the owner's file and a key in the project's
        tool file, both naming the old checkout's path (as the owner would, the migration not done)."""
        h = self.home
        f = self.owner_file()
        f.write_bytes(f.read_bytes() + f"my own line {h / OLD}/notes\n".encode())
        t = self.tool_file()
        doc = json.loads(t.read_text())
        doc["mine"] = f"{h / OLD}/notes"
        t.write_text(json.dumps(doc))
        # a rollback puts back the owner's text with the owner's line, and the tool file with the owner's key
        self.expected[h / OLD / "CLAUDE.local.md"] = self.tracked[h / OLD / "CLAUDE.local.md"] + \
            f"my own line {h / OLD}/notes\n".encode()
        orig = json.loads(self.tracked[t])
        self.expected[t] = json.dumps({**orig, "mine": f"{h / OLD}/notes"}).encode()
        self.edited = True

    # ---------- what holds ----------

    def hooks_current(self, checkout: str) -> str:
        r = mf.run([str(self.home / checkout / "bin" / "py"), "-c", "import sys; sys.path.insert(0, 'bin'); "
                    "import runtime_ports; print(runtime_ports.user_hooks_behind() or 'current')"], self.i.env,
                   cwd=str(self.home / checkout))
        return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr

    def units_down(self) -> list[str]:
        units = e2e.unit_texts(self.home)
        sim = json.loads((self.home / ".local" / "state" / NEW / "units-simulated.json").read_text())
        off = set((self.journal_or_none() or {}).get("units_off") or [])
        there = {n.rsplit(".", 1)[0] for n in units if n.endswith((".plist", ".service"))}
        return sorted(x for x in there if sim.get(x) != "started" and x not in off)

    def mcp(self) -> list[str]:
        return sorted(json.loads((self.home / ".claude.json").read_text()).get("mcpServers", {}))

    def assertResumed(self, where: str, rc: int, out: str) -> None:
        h = self.home
        self.assertEqual(rc, 0, f"{where}\n{out[-3000:]}")
        self.assertEqual(self.journal()["status"], "verified", f"{where}\n{out[-3000:]}")
        self.assertMigrated()
        self.assertEqual(self.hooks_current(NEW), "current", where)
        self.assertEqual(self.units_down(), [], where)
        self.assertEqual(self.mcp(), [mf.names.new("cli")], where)
        want = json.loads(self.tracked[self.tool_file()].decode().replace(str(h / OLD), str(h / NEW)))
        if getattr(self, "edited", False):
            want["mine"] = f"{h / NEW}/notes"
            self.assertIn(f"my own line {h / NEW}/notes\n", (h / NEW / "CLAUDE.local.md").read_text(), where)
        self.assertEqual(json.loads(self.tool_file().read_text()), want, where)

    def resume(self, where: str, late: bool = False) -> None:
        rc, out = self.run_cli("--resume") if self.journal_or_none() else self.run_cli("--apply")
        if late:
            self.assertResumedLate(where, rc, out)
        else:
            self.assertResumed(where, rc, out)

    def assertResumedLate(self, where: str, rc: int, out: str) -> None:
        """The owner's edits made after the render (its questions about the owner's files all answered): the lines
        naming the old paths are the owner's since the migration, never rewritten unasked. The resume ends unverified,
        naming the owner's file and the tool file, and everything else as a resumed run has it."""
        h = self.home
        self.assertEqual((rc, self.journal()["status"]), (2, "verify-failed"), f"{where}\n{out[-3000:]}")
        self.assertIn(str(h / NEW / "CLAUDE.local.md"), out, where)
        self.assertIn(str(self.tool_file()), out, where)
        self.assertEqual(self.units_down(), [], where)
        self.assertEqual(self.mcp(), [mf.names.new("cli")], where)
        self.assertIn(f"my own line {h / OLD}/notes\n", (h / NEW / "CLAUDE.local.md").read_text(), where)

    @staticmethod
    def same(p: pathlib.Path, a: bytes | None, b: bytes | None) -> bool:
        if p.name == ".claude.json" and a is not None and b is not None:
            return json.loads(a) == json.loads(b)
        return a == b

    def differing(self) -> list[pathlib.Path]:
        return [p for p, b in self.expected.items() if not self.same(p, self.read(p), b)]

    def assertRolledBackFully(self, where: str, rc: int, out: str) -> None:
        """Every point of this fixture ends rolled back, exit 0: nothing in it is the owner's to finish. A file of the
        owner's edited since the migration journalled it is named in a note."""
        j = self.journal_or_none()
        if j is None:   # stopped before anything was journalled: nothing done, nothing to undo
            self.assertEqual(self.differing(), [], where)
            return
        self.assertEqual((rc, j.get("status")), (0, "rolled-back"), f"{where}: left {j.get('left')}\n{out[-3000:]}")
        diff = {str(p): (self.expected[p] or b"")[-300:] + b" | NOW | " + (self.read(p) or b"")[-300:]
                for p in self.differing()}
        self.assertFalse(diff, f"{where}: said rolled back, yet these differ: {diff}\n{out[-1500:]}")
        self.assertRolledBack()
        self.assertEqual(self.hooks_current(OLD), "current", where)
        self.assertEqual(self.units_down(), [], where)
        self.assertEqual(self.mcp(), [mf.names.old("cli")], where)
        for f in getattr(self, "noted", []):
            self.assertTrue([x for x in out.splitlines() if str(f) in x and "changed since the migration" in x],
                            f"{where}: no note for {f}\n{out[-2000:]}")
        # with no owner's edits, a note may name only a file a coding agent's own MCP command wrote (no intent
        # recorded); any other means the migration took its own write for someone else's
        if getattr(self, "may_note", None) is not None:
            stray = [x for x in out.splitlines() if "changed since the migration" in x
                     and not x.startswith("notes (") and not any(str(f) in x for f in self.may_note)]
            self.assertFalse(stray, f"{where}: a note for a file nobody else changed\n{out[-2000:]}")

    def mcp_noted(self) -> None:
        """A file the coding agent's own MCP command changed (it records no intent: the contract, 2) is turned back in
        place with a note, once the migration has begun that step (before the crash, or in the resume before a chained
        rollback); no other."""
        if getattr(self, "may_note", None) is not None:
            j = self.journal_or_none() or {}
            begun = isinstance(((j.get("owners") or {}).get("mcp")), list)
            self.may_note = [str(self.home / ".claude.json")] if begun else []

    def rollback(self, where: str) -> None:
        self.mcp_noted()
        rc, out = self.run_cli("--rollback") if self.journal_or_none() else (0, "")
        self.assertRolledBackFully(where, rc, out)

    # ---------- one point, every way ----------

    def every_way(self, n: int, found: list[str], chain: bool = False, edits: bool = False) -> None:
        """Forward crash at n; then resume, and (from the same crash) rollback; with edits, the owner's edits between;
        with chain, the resumed instance rolled back too."""
        self.i.restore()
        self.expected, self.edited, self.noted, self.may_note = dict(self.tracked), False, [], None
        what = self.crash(["--apply"], n)
        where = f"forward point {n}/{len(self.points)} ({what})"
        late = False
        if edits:
            late = "render" in ((self.journal_or_none() or {}).get("done") or [])
            self.noted = self.journalled()
            self.owner_edits()
            where += " + the owner's edits" + (" (after the render)" if late else "")
        else:
            self.may_note = []   # which, said when the rollback begins (mcp_noted)
        crashed = self.snapshot("crashed")
        for then in ("resume", "rollback"):
            self.back_to(crashed)
            with self.subTest(where=where, then=then):
                try:
                    if then == "resume":
                        self.resume(where, late)
                        if chain:
                            self.rollback(where + " → rollback")
                    else:
                        self.rollback(where)
                except AssertionError as e:
                    found.append(f"{where}, {then}: {str(e)[:400]}")
                    raise


    def edited_rollback(self) -> tuple[pathlib.Path, list[str]]:
        """A completed migration, then the owner's edits (each file is then turned back in place, a note): the
        snapshot to crash its rollback from, and the rollback's counted points."""
        rc, out = self.run_cli("--apply")
        self.assertEqual(rc, 0, out)
        self.owner_edits()
        self.after_edits = dict(self.expected)
        edited = self.snapshot("edited")
        points = self.count("--rollback")
        return edited, points

    def crash_edited_rollback(self, edited: pathlib.Path, n: int, found: list[str]) -> None:
        self.back_to(edited)
        self.expected = dict(self.after_edits)
        what = self.crash(["--rollback"], n)
        where = f"rollback point {n}/{len(self.points)} ({what}) after the owner's edits"
        with self.subTest(where=where):
            try:
                self.rollback(where)
            except AssertionError as e:
                found.append(f"{where}: {str(e)[:400]}")
                raise


@unittest.skipUnless(FAULTS, "slow: set BRUNNA_MIGRATE_FAULTS=all (or a step) to run")
class Faults(FaultBase):
    def test_a_crash_at_every_point_of_the_forward_run(self):
        points = self.count("--apply")
        self.assertEqual(self.journal()["status"], "verified")
        found: list[str] = []
        for n in chosen(len(points)):
            # every third point with the owner's edits between, every fifth a chain through the resume
            self.every_way(n, found, chain=n % 5 == 0, edits=n % 3 == 0)
        print(f"\nforward: {len(points)} points, {len(chosen(len(points)))} crashed at; failures: {len(found)}",
              *found, sep="\n", file=sys.stderr)

    def test_a_crash_at_every_point_of_a_rollback(self):
        rc, out = self.run_cli("--apply")
        self.assertEqual(rc, 0, out)
        migrated = self.snapshot("migrated")
        points = self.count("--rollback")
        found: list[str] = []
        for n in chosen(len(points)):
            self.back_to(migrated)
            what = self.crash(["--rollback"], n)
            where = f"rollback point {n}/{len(points)} ({what})"
            with self.subTest(where=where):
                try:
                    self.rollback(where)
                except AssertionError as e:
                    found.append(f"{where}: {str(e)[:400]}")
                    raise
        print(f"\nrollback: {len(points)} points, {len(chosen(len(points)))} crashed at; failures: {len(found)}",
              *found, sep="\n", file=sys.stderr)

    def test_a_crash_at_every_point_of_a_rollback_after_the_owners_edits(self):
        """The rollback's turn-back in place (the owner's files changed since): a crash after it, before the file left
        the journal, must never let the run again write the copy over the owner's change."""
        edited, points = self.edited_rollback()
        found: list[str] = []
        for n in chosen(len(points)):
            self.crash_edited_rollback(edited, n, found)
        print(f"\nrollback after the owner's edits: {len(points)} points, {len(chosen(len(points)))} crashed at; "
              f"failures: {len(found)}", *found, sep="\n", file=sys.stderr)

    def test_the_owner_says_no_to_the_owners_files(self):
        """No to each owner's file: they are left as they were, named, and the rollback ends clean."""
        h = self.home
        rc, out = self.run_cli("--apply", answers=NO_TO_OWNER_FILES)
        self.assertEqual(rc, 2, out)
        j = self.journal()
        self.assertEqual(j["status"], "verify-failed", out)
        self.assertEqual((h / NEW / "CLAUDE.local.md").read_bytes(), self.tracked[h / OLD / "CLAUDE.local.md"])
        self.assertFalse([f for f, r in (j.get("files") or {}).items() if r["kind"] == "owner"])
        rc, out = self.run_cli("--rollback")
        self.assertRolledBackFully("no to the owner's files", rc, out)


# the questions of a forward --apply in this fixture, in order: the checkout and the origin moved, the stop, the coding
# agents' entries, the user settings, the MCP server, the project's tool file; then the two owner's files (answered no)
NO_TO_OWNER_FILES = ["y"] * 7 + ["n"] * 2


if __name__ == "__main__":
    unittest.main()
