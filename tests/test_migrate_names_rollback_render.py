"""brunna migrate-names rolled back after its render step had run (docs/design/rename-migrate.md, "Rollback"): the links,
the repos' configs, the user-level files and the rules blocks go back with the folders (the pairs the rollback
journalled when it began, never the ones its own undoing empties); the migrated stamp goes with them, so --apply
migrates again; doctor mid-migration writes no stamp and says the migration is open; and nothing on disk names the new
paths afterwards.

    bin/py -m unittest tests.test_migrate_names_rollback_render
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import migrate_fixture as mf  # noqa: E402
from test_migrate_names_e2e import Base  # noqa: E402

OLD, NEW = mf.OLD, mf.NEW


class RollbackAfterRender(Base):
    def test_stopped_at_render_then_rolled_back(self):
        rc, out = self.migrate("--apply", stop_at="render")
        self.assertEqual(rc, 75, out)
        self.assertEqual(os.readlink(self.home / NEW / ".worktrees" / "side" / ".agent-memory"),
                         str(self.home / NEW / ".agent-memory"), "the render re-pointed it")
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertRolledBack()

    def test_a_verified_migration_rolled_back_leaves_no_stamp_and_migrates_again(self):
        stamp = ".state/names-migrated.json"
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertTrue((self.home / NEW / stamp).is_file())
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertRolledBack()
        self.assertFalse((self.home / OLD / stamp).exists(), "the stamp went with the rollback")
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "verified", out)
        self.assertMigrated()

    def test_a_stale_stamp_is_not_taken_for_a_migration(self):
        """A stamp left on an instance still by the old names (a rollback from before this fix): --apply migrates."""
        stamp = self.home / OLD / ".state" / "names-migrated.json"
        stamp.write_text(json.dumps({"release": "x", "by": "migrate-names"}) + "\n")
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertMigrated()

    def test_doctor_mid_migration_writes_no_stamp_and_says_so(self):
        rc, out = self.migrate("--apply", stop_at="start")
        self.assertEqual(rc, 75, out)
        stamp = self.home / NEW / ".state" / "names-migrated.json"
        stamp.unlink(missing_ok=True)
        r = mf.run([str(self.home / NEW / "bin" / "brunna"), "doctor"], self.i.env, cwd=str(self.home), check=False)
        said = r.stdout + r.stderr
        self.assertFalse(stamp.exists(), "doctor wrote the stamp on a half-migrated instance")
        self.assertIn("migrate-names --resume", said)

    def test_rollback_pairs_left_by_an_abandoned_rollback_arent_used(self):
        """A rollback refused at its stop, the migration then resumed to its end: the next rollback undoes every move,
        never the shorter list the abandoned one began with."""
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        p = self.home / ".local" / "state" / NEW / "migrate-names.json"
        j = json.loads(p.read_text())
        bus = j["plan"]["bus"]
        j["rollback_pairs"] = [[bus["old"], bus["new"]]]   # what it left before this fix
        p.write_text(json.dumps(j))
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertRolledBack()

    def test_nothing_names_the_new_paths_after_a_rollback(self):
        h = self.home
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 0, out)
        news = [str(h / NEW), str(h / f".{NEW}"), f"~/.{NEW}/", str(h / ".local" / "state" / f"{NEW}-bus")]
        state = h / ".local" / "state" / NEW   # the migration's own journal, kept
        # history: every session-settings text render-project-settings wrote, by its hash (a session started under one
        # is matched against it; runtime_ports.rendered_session_text)
        history = re.compile(r"/\.state/rendered-settings/sessions/[^/]+/[0-9a-f]{64}\.txt$")
        found = []
        for root, dirs, files in os.walk(h):
            dirs[:] = [d for d in dirs if d not in ("objects", "python", "node_modules", "__pycache__")]
            if pathlib.Path(root) == state or pathlib.Path(root).is_relative_to(state):
                continue
            for f in files + [d for d in dirs if os.path.islink(os.path.join(root, d))]:
                p = os.path.join(root, f)
                try:
                    if os.path.islink(p):
                        t = os.readlink(p)
                    else:
                        with open(p, errors="replace") as fh:
                            t = fh.read(2_000_000)
                except OSError:
                    continue
                if not history.search(p) and any(re.search(re.escape(n) + r"(?![\w.-])", t) for n in news):
                    found.append(p.replace(str(h), "~"))
        self.assertEqual(sorted(set(found)), [])


if __name__ == "__main__":
    unittest.main()
