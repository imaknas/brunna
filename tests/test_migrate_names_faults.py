"""brunna migrate-names killed at every point where it writes (docs/design/rename-migrate.md, "As built": a crash at any
point): each journal save, file write, rename and call of the platform's own command in a forward --apply, then the
same instance either resumed (verified: every unit running, the user-level hooks current and trusted) or rolled back
(rolled-back with the tracked files byte for byte as they were, or rolled-back-except naming exactly what differs, and
never rolled-back while anything does); and each such point inside a --rollback, then --rollback again.

The crash is the command's own test hook (MIGRATE_CRASH_AT: the process ends at once before the n-th point, as a kill
would), honoured only under a HOME that isn't the account's. One fixture instance with an owner's file, a project's own
tool file, the user-level Claude Code and Codex hooks, units and a bus (tests/migrate_fixture.py). Every tracked file is
compared byte for byte but Claude Code's ~/.claude.json, which both ways rewrite as Claude Code writes it (indent 2):
by its content.

Slow (a few runs of the command per point): only when BRUNNA_MIGRATE_FAULTS is set, to "all" or a step ("5": every
fifth point), e.g.

    BRUNNA_MIGRATE_FAULTS=all bin/py -m unittest tests.test_migrate_names_faults
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import migrate_fixture as mf  # noqa: E402
import test_migrate_names_e2e as e2e  # noqa: E402

OLD, NEW = mf.OLD, mf.NEW
FAULTS = os.environ.get(mf.names.ENV_NEW + "MIGRATE_FAULTS", "")


def chosen(points: int) -> list[int]:
    step = 1 if FAULTS == "all" else max(1, int(FAULTS or 1))
    picked = list(range(1, points + 1, step))
    return picked if not picked or picked[-1] == points else [*picked, points]


@unittest.skipUnless(FAULTS, "slow: set BRUNNA_MIGRATE_FAULTS=all (or a step) to run")
class Faults(e2e.Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        i, h = cls.i, cls.i.home
        try:
            # an owner's file (the checkout's rules file, outside any block), a project's own tool file, the user-level
            # hooks of both coding agents
            (h / OLD / "CLAUDE.local.md").write_text(f"local\nsee {h / OLD}/docs\n")
            f = h / "workspace" / "alpha" / ".claude" / "settings.json"
            f.parent.mkdir(exist_ok=True)
            f.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command",
                                                                    "command": f"{h / OLD}/bin/py {h / OLD}/bin/x"}]}]}}))
            # Claude Code's own file, compact and with text beyond ASCII: the migration and the rollback rewrite its
            # entries as Claude Code writes the file (indent 2), so it is compared by its content (cls.same)
            cj = h / ".claude.json"
            doc = json.loads(cj.read_text())
            doc["projects"][str(h / "workspace" / "café")] = {"note": "é ✓"}
            cj.write_text(json.dumps(doc, separators=(",", ":"), ensure_ascii=False) + "\n")
            for rt in ("claude", "codex"):
                mf.run([str(h / OLD / "bin" / "brunna"), "user-settings", "--install", "--runtime", rt], i.env,
                       cwd=str(h))
            shutil.rmtree(i.pristine / "home")
            shutil.copytree(h, i.pristine / "home", symlinks=True)
        except BaseException:
            shutil.rmtree(cls.base, ignore_errors=True)
            raise
        cls.tracked = {p: cls.read(p) for p in cls.tracked_paths()}

    @classmethod
    def tracked_paths(cls) -> list[pathlib.Path]:
        h = cls.i.home
        return [h / OLD / "CLAUDE.local.md", h / "workspace" / "alpha" / ".claude" / "settings.json",
                h / "workspace" / "alpha" / "CLAUDE.local.md", h / ".claude" / "settings.json",
                h / ".codex" / "hooks.json", h / ".codex" / "config.toml", h / ".claude.json",
                h / f".{OLD}" / "config" / "hub.json"]

    @staticmethod
    def read(p: pathlib.Path) -> bytes | None:
        try:
            return p.read_bytes()
        except OSError:
            return None

    # ---------- running ----------

    def run_cli(self, *flags, crash_at: int | None = None, log: pathlib.Path | None = None):
        env = dict(self.i.env)
        if crash_at is not None:
            env[mf.names.env_names("MIGRATE_CRASH_AT")[1]] = str(crash_at)
            env[mf.names.env_names("MIGRATE_CRASH_LOG")[1]] = str(log)
        wrapper = next(w for w in (self.home / OLD / "bin" / "brunna", self.home / NEW / "bin" / "brunna")
                       if w.exists())
        return mf.with_terminal([str(wrapper), "migrate-names", *flags], env, cwd=str(self.home))

    def count(self, *flags) -> int:
        log = self.i.base / "crash-count.log"
        log.unlink(missing_ok=True)
        rc, out = self.run_cli(*flags, crash_at=0, log=log)
        self.assertEqual(rc, 0, out)
        lines = log.read_text().splitlines()
        kinds: dict[str, int] = {}
        for line in lines:
            kinds[line.split()[0]] = kinds.get(line.split()[0], 0) + 1
        print(f"\n{' '.join(flags)}: {len(lines)} points {kinds}", file=sys.stderr)
        return len(lines)

    def crash(self, flags, n: int) -> str | None:
        """The point crashed at; None when this run ended before it (a run may have a point or two fewer than the
        counted one: a write that finds nothing to do)."""
        log = self.i.base / "crash.log"
        log.unlink(missing_ok=True)
        rc, out = self.run_cli(*flags, crash_at=n, log=log)
        if rc != 75 and len(log.read_text().splitlines()) < n:
            return None
        self.assertEqual(rc, 75, f"point {n}: not stopped there\n{out}")
        return log.read_text().splitlines()[-1]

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

    # ---------- what holds ----------

    def assertResumed(self, where: str) -> None:
        if self.journal_or_none() is None:
            # stopped before anything was journalled: nothing to resume, and nothing changed
            self.assertEqual(self.differing(), [], where)
            rc, out = self.run_cli("--apply")
        else:
            rc, out = self.run_cli("--resume")
        self.assertEqual(rc, 0, f"{where}\n{out}")
        self.assertEqual(self.journal()["status"], "verified", f"{where}\n{out}")
        self.assertMigrated()
        r = mf.run([str(self.home / NEW / "bin" / "py"), "-c", "import sys; sys.path.insert(0, 'bin'); "
                    "import runtime_ports; print(runtime_ports.user_hooks_behind() or 'current')"], self.i.env,
                   cwd=str(self.home / NEW))
        self.assertEqual(r.stdout.strip().splitlines()[-1], "current", f"{where}\n{r.stdout}{r.stderr}")

    @staticmethod
    def same(p: pathlib.Path, a: bytes | None, b: bytes | None) -> bool:
        if p.name == ".claude.json" and a is not None and b is not None:
            return json.loads(a) == json.loads(b)
        return a == b

    def differing(self) -> list[pathlib.Path]:
        return [p for p, b in self.tracked.items() if not self.same(p, self.read(p), b)]

    def assertRolledBackOrNamed(self, where: str, rc: int, out: str) -> None:
        j = self.journal_or_none()
        if j is None:
            self.assertEqual(self.differing(), [], where)
            return
        self.assertIn(j.get("status"), ("rolled-back", "rolled-back-except"), f"{where} ({rc})\n{out}")
        diff = self.differing()
        if j["status"] == "rolled-back":
            self.assertEqual(rc, 0, f"{where}\n{out}")
            self.assertEqual(diff, [], f"{where}: said rolled back, yet these differ\n{out}")
            self.assertRolledBack()
            return
        left = "\n".join(j.get("left") or [])
        self.assertTrue(left, where)
        self.assertEqual([p for p in diff if str(p) not in left], [], f"{where}: differs, not named\n{left}")

    # ---------- the sweeps ----------

    def test_a_crash_at_every_point_of_the_forward_run(self):
        points = self.count("--apply")
        self.assertEqual(self.journal()["status"], "verified")
        found = []
        for n in chosen(points):
            self.i.restore()
            if (what := self.crash(["--apply"], n)) is None:
                continue
            where = f"forward point {n}/{points} ({what})"
            crashed = self.snapshot("crashed")
            with self.subTest(where=where, then="resume"):
                try:
                    self.assertResumed(where)
                except AssertionError as e:
                    found.append(f"{where}, resume: {str(e)[:300]}")
                    raise
            self.back_to(crashed)
            with self.subTest(where=where, then="rollback"):
                rc, out = self.run_cli("--rollback") if self.journal_or_none() else (0, "")
                try:
                    self.assertRolledBackOrNamed(where, rc, out)
                except AssertionError as e:
                    found.append(f"{where}, rollback: {str(e)[:300]}")
                    raise
        print(f"\nforward: {points} points, {len(chosen(points))} crashed at; failures: {len(found)}",
              *found, sep="\n", file=sys.stderr)

    def test_a_crash_at_every_point_of_a_rollback(self):
        rc, out = self.run_cli("--apply")
        self.assertEqual(rc, 0, out)
        migrated = self.snapshot("migrated")
        points = self.count("--rollback")
        found = []
        for n in chosen(points):
            self.back_to(migrated)
            if (what := self.crash(["--rollback"], n)) is None:
                continue
            where = f"rollback point {n}/{points} ({what})"
            with self.subTest(where=where):
                rc, out = self.run_cli("--rollback")
                try:
                    self.assertRolledBackOrNamed(where, rc, out)
                except AssertionError as e:
                    found.append(f"{where}: {str(e)[:300]}")
                    raise
        print(f"\nrollback: {points} points, {len(chosen(points))} crashed at; failures: {len(found)}",
              *found, sep="\n", file=sys.stderr)


if __name__ == "__main__":
    unittest.main()
