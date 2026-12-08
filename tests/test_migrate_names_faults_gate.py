"""brunna migrate-names killed at a few fixed points that cover its windows, in the gate (the sweep over every point is
tests/test_migrate_names_faults.py, slow): inside the user-settings child right after Claude Code's settings and
between Codex's hooks.json and its config.toml, between the MCP server's registration under the new name and the old one's removal, at the owner's file's
write, at the project's tool file's write, and at a link re-pointed in the render. Each is resumed with the owner's edits
between and then rolled back (the chain), and rolled back straight from the crash. And the files the platform doesn't
own (docs/design/rename-migrate.md, "the contract") on the same fixture: a clean --apply and --rollback giving every
tracked file back byte for byte (Claude Code's settings laid out at four spaces, no final newline, which the update
writes again at two); a user-level file and an owner's config file that are links, refused by name; the MCP server
registered under the old name with a token of its own, refused by name, the token kept nowhere; and a crash inside the
user-settings update, the owner's edit to a user-level file, a resume and a rollback ending rolled back with a note.

    bin/py -m unittest tests.test_migrate_names_faults_gate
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
import test_migrate_names_faults as tf  # noqa: E402

OLD, NEW = tf.OLD, tf.NEW

# each a point of the counted run, by what it is (the first one matching), plus an offset
WINDOWS = [
    (r"^replace .*/\.claude/\.settings\.json\.", 1),     # the child: Claude Code's settings written again at two spaces
    (r"^replace .*/\.codex/\.config\.toml\.", 0),       # the child: hooks.json written, config.toml (its trust) not yet
    (r"^child claude mcp remove", 0),                   # registered as the new name, the old not removed yet
    (rf"^write .*/{NEW}/CLAUDE\.local\.md$", 0),        # the owner's file
    (r"^write .*/workspace/alpha/\.claude/settings\.json$", 1),   # the tool file written, its hash after not saved
    (r"^symlink .*/CLAUDE\.local\.md$", 0),             # a link of the render
]


class Gate(tf.FaultBase):
    def test_a_crash_in_each_window(self):
        import re
        points = self.count("--apply")
        found: list[str] = []
        for rx, off in WINDOWS:
            n = next(k for k, line in enumerate(points, 1) if re.search(rx, line)) + off
            self.every_way(n, found, chain=True, edits=True)
        self.assertEqual(found, [])

    def test_a_rollback_stopped_right_after_turning_back_an_owners_change(self):
        """The owner's file and the tool file changed after the migration: the rollback turns each back in place, and a
        crash right after that write (before the file leaves the journal) is rolled back again with the change kept."""
        import re
        edited, points = self.edited_rollback()
        found: list[str] = []
        for rx in (rf"^write .*/{NEW}/CLAUDE\.local\.md$", r"^write .*/workspace/alpha/\.claude/settings\.json$"):
            n = next(k for k, line in enumerate(points, 1) if re.search(rx, line)) + 1
            self.crash_edited_rollback(edited, n, found)
        self.assertEqual(found, [])

    def test_an_owners_file_that_isnt_utf8_is_refused_by_name(self):
        """Nothing could write it back byte for byte: the preflight names it and nothing moves."""
        h = self.home
        f = h / f".{tf.OLD}" / "config" / "notes.md"
        f.write_bytes(b"caf\xe9 " + str(h / tf.OLD).encode() + b"/docs\n")
        rc, out = self.run_cli("--apply")
        self.assertNotEqual(rc, 0, out)
        self.assertIn(str(f), out)
        self.assertIn("UTF-8", out)
        self.assertTrue((h / tf.OLD).is_dir() and not (h / tf.OLD).is_symlink(), "nothing moved")
        self.assertEqual(self.differing(), [])
        self.assertEqual(f.read_bytes(), b"caf\xe9 " + str(h / tf.OLD).encode() + b"/docs\n")

    def test_a_clean_apply_and_rollback_give_every_file_back(self):
        rc, out = self.run_cli("--apply")
        self.assertEqual((rc, self.journal()["status"]), (0, "verified"), out[-2000:])
        self.assertIn(f"/{NEW}/bin/worktree-memory.sh", (self.home / ".claude" / "settings.json").read_text())
        rc, out = self.run_cli("--rollback")
        self.assertRolledBackFully("a clean apply and rollback", rc, out)
        # nothing changed by anyone else: a note only for the file Claude Code's own MCP command wrote, which records
        # no intent (the contract, 2), its paths turned back in place
        notes = [x for x in out.splitlines() if "changed since the migration" in x and not x.startswith("notes (")]
        self.assertEqual([x for x in notes if str(self.home / ".claude.json") not in x], [], out[-2000:])
        self.assertFalse((self.home / ".local" / "state" / NEW / "migrate-names-files").exists(), "copies dropped")

    def assertRefusedNaming(self, f: pathlib.Path, *words: str) -> str:
        rc, out = self.run_cli("--apply")
        self.assertNotEqual(rc, 0, out[-2000:])
        line = [x for x in out.splitlines() if str(f) in x]
        self.assertTrue(line and all(w in line[0] for w in words), out[-2000:])
        h = self.home
        self.assertTrue((h / OLD).is_dir() and not (h / OLD).is_symlink(), "nothing moved")
        return out

    def test_a_user_level_file_that_is_a_link_is_refused_by_name(self):
        h = self.home
        km = h / ".claude" / "plugins" / "known_marketplaces.json"
        dot = h / "dotfiles" / "km.json"
        dot.parent.mkdir()
        shutil.move(km, dot)
        os.symlink(dot, km)
        before = dot.read_bytes()
        self.assertRefusedNaming(km, "link")
        self.assertTrue(km.is_symlink())
        self.assertEqual(dot.read_bytes(), before)

    def test_an_owners_config_file_that_is_a_link_is_refused_by_name(self):
        h = self.home
        dot = h / "dotfiles" / "notes.md"
        dot.parent.mkdir()
        dot.write_text(f"see {h / OLD}/docs\n")
        link = h / f".{OLD}" / "config" / "notes.md"
        os.symlink(dot, link)
        self.assertRefusedNaming(link, "link")
        self.assertTrue(link.is_symlink())
        self.assertEqual(dot.read_text(), f"see {h / OLD}/docs\n")

    def test_an_mcp_registration_with_a_token_of_its_own_is_refused_and_the_token_kept_nowhere(self):
        h = self.home
        cj = h / ".claude.json"
        doc = json.loads(cj.read_text())
        srv = doc["mcpServers"][tf.mf.names.old("cli")]
        srv["args"] = [*(srv.get("args") or []), "--access-token", "wJalrXUtnFEMI-K7MDENG-EXAMPLEKEY"]
        cj.write_text(json.dumps(doc, indent=2) + "\n")
        rc, out = self.run_cli("--apply")
        self.assertNotEqual(rc, 0, out[-2000:])
        self.assertTrue([x for x in out.splitlines() if "claude" in x and tf.mf.names.old("cli") in x and "MCP" in x],
                        out[-2000:])
        self.assertNotIn("EXAMPLEKEY", out)
        state = h / ".local" / "state" / NEW
        self.assertFalse([f for f in state.rglob("*") if f.is_file() and b"EXAMPLEKEY" in f.read_bytes()]
                         if state.is_dir() else [])
        self.assertTrue((h / OLD).is_dir() and not (h / OLD).is_symlink(), "nothing moved")

    def test_a_crash_inside_the_update_an_owners_edit_a_resume_and_a_rollback(self):
        """The crash between Codex's hooks.json and its config.toml; the owner adds an entry to a user-level file the
        update copied; the resume verifies; the rollback ends rolled back, exit 0, the file named in a note, the
        owner's entry kept and no new path left in it."""
        points = self.count("--apply")
        n = next(k for k, line in enumerate(points, 1) if re.search(r"^replace .*/\.codex/\.config\.toml\.", line))
        self.i.restore()
        self.crash(["--apply"], n)
        f = self.home / ".claude" / "plugins" / "known_marketplaces.json"
        self.assertIn(str(f), (self.journal_or_none() or {}).get("files") or {}, "copied before the update")
        doc = json.loads(f.read_text())
        doc["mine"] = {"note": "the owner's own entry"}
        f.write_text(json.dumps(doc, indent=2) + "\n")
        rc, out = self.run_cli("--resume")
        self.assertEqual((rc, self.journal()["status"]), (0, "verified"), out[-2000:])
        rc, out = self.run_cli("--rollback")
        self.assertEqual((rc, self.journal()["status"]), (0, "rolled-back"), out[-2000:])
        self.assertTrue([x for x in out.splitlines() if str(f) in x and "changed since the migration" in x],
                        out[-2000:])
        text = f.read_text()
        self.assertIn("the owner's own entry", text)
        self.assertNotIn(str(self.home / NEW), text)


if __name__ == "__main__":
    unittest.main()
