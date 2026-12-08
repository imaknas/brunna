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
        # something an earlier run left in the copies folder isn't taken for this one's (it starts empty)
        files = self.home / ".local" / "state" / NEW / "migrate-names-files"
        files.mkdir(mode=0o700, exist_ok=True)
        (files / "stale.next").write_text("0" * 64 + "\n")
        rc, out = self.migrate("--apply")
        self.assertFalse((files / "stale.next").exists())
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
        self.maxDiff = None
        self.assertEqual(sorted(set(found)), [])


class Leftovers(Base):
    def test_an_owners_file_changed_since_is_turned_back_with_a_note(self):
        """The owner adds a line to an owner's file after the migration: the rollback turns its paths back in place,
        keeps the line, names the file in a note, and still ends rolled back, exit 0."""
        h = self.home
        (h / OLD / "CLAUDE.local.md").write_text(f"see {h / OLD}/docs\n")
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        f = h / NEW / "CLAUDE.local.md"
        f.write_text(f.read_text() + "my line\n")
        rc, out = self.migrate("--rollback")
        self.assertEqual((rc, self.journal()["status"]), (0, "rolled-back"), out)
        self.assertEqual((h / OLD / "CLAUDE.local.md").read_text(), f"see {h / OLD}/docs\nmy line\n")
        self.assertTrue([x for x in out.splitlines() if str(f) in x and "changed since the migration" in x], out)

    def test_the_old_commands_wrapper_comes_back_byte_for_byte_over_what_install_cli_writes(self):
        """install-cli's wrapper under the old name, as an older release wrote it, in a mode of the owner's: removed by
        the forward run, and the rollback's copy wins over install-cli's own rewrite (the contract, 6)."""
        h = self.home
        w = h / ".local" / "bin" / mf.names.old("cli")
        w.parent.mkdir(parents=True, exist_ok=True)
        old = (f'#!/bin/sh\n# the CLI (written by {mf.names.old("cli")} install-cli)\n'
               f'exec "{h / OLD}/bin/py" "{h / OLD}/bin/{mf.names.old("cli")}" "$@"\n').encode()
        w.write_bytes(old)
        w.chmod(0o750)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertFalse(os.path.lexists(w))
        rc, out = self.migrate("--rollback")
        self.assertEqual((rc, self.journal()["status"]), (0, "rolled-back"), out)
        self.assertEqual(w.read_bytes(), old)
        self.assertEqual(w.stat().st_mode & 0o7777, 0o750)

    def test_the_look_again_commits_and_applies_an_owners_config_file_it_turns_back(self):
        """An owner's config file the rollback left (a link then) and the owner made a file again: --verify turns
        its paths back in place, says the note, commits it in the config repo and renders from it again (the contract,
        4)."""
        h = self.home
        cfg_old, cfg_new = h / f".{OLD}" / "config", h / f".{NEW}" / "config"
        (cfg_old / "notes.md").write_text(f"see {h / OLD}/docs\n")
        mf.run(["git", "-C", str(cfg_old), "add", "notes.md"], self.i.env)
        mf.run(["git", "-C", str(cfg_old), "commit", "-qm", "notes"], self.i.env)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        f = cfg_new / "notes.md"
        text = f.read_text()
        f.unlink()
        f.symlink_to(h / "elsewhere.md")
        rc, out = self.migrate("--rollback")
        self.assertEqual((rc, self.journal()["status"]), (2, "rolled-back-except"), out)
        back = cfg_old / "notes.md"
        back.unlink()
        back.write_text(text + "mine\n")
        cli = [str(h / OLD / "bin" / "brunna"), "migrate-names", "--verify"]
        rc, out = mf.with_terminal(cli, self.i.env, cwd=str(h))
        self.assertEqual((rc, self.journal()["status"]), (0, "rolled-back"), out)
        self.assertEqual(back.read_text(), f"see {h / OLD}/docs\nmine\n")
        self.assertTrue([x for x in out.splitlines() if str(back) in x and "changed since the migration" in x], out)
        st = mf.run(["git", "-C", str(cfg_old), "status", "--porcelain", "--", "notes.md"], self.i.env)
        self.assertEqual(st.stdout.strip(), "", "committed in the config repo")

    def test_an_owners_file_left_naming_the_new_path_is_found_again_until_it_is_put_right(self):
        """An owner's file that named a new path before the migration and changed since isn't turned back blindly:
        left, and --verify looks at it again where it is after the rollback until the owner puts it right."""
        h = self.home
        (h / OLD / "CLAUDE.local.md").write_text(f"see {h / OLD}/docs\nlater at {h / NEW}/x\n")
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        f = h / NEW / "CLAUDE.local.md"
        f.write_text(f.read_text() + "my line\n")
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 2, out)
        j = self.journal()
        self.assertEqual(j["status"], "rolled-back-except")
        back = h / OLD / "CLAUDE.local.md"
        # the rollback's own look again names it, where it is after the moves are undone
        self.assertTrue(any(str(back) in x for x in j["left"]), j["left"])
        cli = [str(h / OLD / "bin" / "brunna"), "migrate-names", "--verify"]
        rc, out = mf.with_terminal(cli, self.i.env, cwd=str(h))
        self.assertEqual(rc, 2, out)
        self.assertEqual(self.journal()["status"], "rolled-back-except", "nothing changed: still left")
        self.assertTrue(any(str(back) in x for x in self.journal()["left"]), "named where it is now")
        back.write_text(back.read_text().replace(str(h / NEW), str(h / OLD)))
        rc, out = mf.with_terminal(cli, self.i.env, cwd=str(h))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.journal()["status"], "rolled-back")

    def test_an_owners_file_that_named_a_new_path_before_rolls_back_clean(self):
        """A file the owner had naming a new path already, put back exactly by the rollback: rolled back, nothing
        left (a --verify after a rollback looks at the instance as one still to migrate)."""
        h = self.home
        before = f"see {h / OLD}/docs\nafter the rename this lives at {h / NEW}\n"
        (h / OLD / "CLAUDE.local.md").write_text(before)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertEqual((h / OLD / "CLAUDE.local.md").read_text(), before)
        self.assertEqual(self.journal()["status"], "rolled-back", "nothing left")

    def test_a_projects_own_tool_settings_are_asked_rewritten_and_put_back(self):
        """A project's untracked settings.json in its coding agent's folder, with hooks under the old checkout's bin/:
        not one the platform renders, so the owner is asked once, it is rewritten (by hash in the journal, never its
        text), --verify passes, and a rollback puts it back."""
        h = self.home
        f = h / "workspace" / "alpha" / ".claude" / "settings.json"
        f.parent.mkdir(exist_ok=True)
        text = json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command",
                                                           "command": f"{h / OLD}/bin/py {h / OLD}/bin/x"}]}]}})
        f.write_text(text)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"{h / NEW}/bin/py", f.read_text())
        self.assertNotIn(text, json.dumps(self.journal()), "never its text in the journal")
        rc, out = self.migrate("--rollback")
        self.assertEqual(rc, 0, out)
        self.assertEqual(f.read_text(), text)
        self.assertEqual(self.journal()["status"], "rolled-back")

    def test_a_linked_worktrees_rules_file_is_asked_about_like_the_main_checkouts(self):
        """The plan lists a project's linked worktree's rules file as the owner's (shown and asked): it is asked about
        and rewritten, so --verify, which reads it, passes."""
        h = self.home
        f = h / "workspace" / "alpha-wt" / "CLAUDE.local.md"
        if f.is_symlink():
            f.unlink()
        f.write_text(f"see {h / OLD}/docs\n")
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertEqual(f.read_text(), f"see {h / NEW}/docs\n")

    def test_a_projects_own_tool_file_naming_a_new_path_refuses_before_anything_moves(self):
        """The owner's own line naming a new path in a project's settings.json: a rollback, which turns every new path
        back in the files it rewrote (journalled by hash, never text), couldn't tell it from the migration's. So the
        migration refuses first, naming the file, and nothing moves."""
        h = self.home
        f = h / "workspace" / "alpha" / ".claude" / "settings.json"
        f.parent.mkdir(exist_ok=True)
        text = json.dumps({"permissions": {"allow": [f"Read({h / NEW}/notes/**)"]},
                           "hooks": {"Stop": [{"hooks": [{"type": "command",
                                                          "command": f"{h / OLD}/bin/py {h / OLD}/bin/x"}]}]}},
                          indent=1)
        f.write_text(text)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 1, out)
        self.assertIn(str(f), out)
        self.assertTrue((h / OLD).is_dir() and not (h / OLD).is_symlink(), "nothing moved")
        self.assertEqual(f.read_text(), text)

    def test_codex_hooks_of_a_runtime_not_in_use_are_trusted_after_the_migration(self):
        """Codex's hooks installed by the owner while Codex isn't in runtime.installed: the migration rewrites
        hooks.json, so it must make their trust again too, and --verify checks it."""
        h = self.home
        r = mf.run([str(h / OLD / "bin" / "brunna"), "user-settings", "--install", "--runtime", "codex"], self.i.env,
                   cwd=str(h), check=False)
        self.assertTrue((h / ".codex" / "hooks.json").is_file(), r.stdout + r.stderr)
        rc, out = self.migrate("--apply")
        self.assertEqual(rc, 0, out)
        self.assertIn(f"~/{NEW}/bin/", (h / ".codex" / "hooks.json").read_text())
        # trusted as the new commands, asked of Codex's adapter itself
        r = mf.run([str(h / NEW / "bin" / "py"), "-c", "import sys; sys.path.insert(0, 'bin'); import runtime_codex; "
                    "print(runtime_codex.user_untrusted() or 'trusted')"], self.i.env, cwd=str(h / NEW))
        self.assertEqual(r.stdout.strip().splitlines()[-1], "trusted", r.stdout + r.stderr)
        rc, out = self.migrate("--verify")
        self.assertEqual(rc, 0, out)
        r = mf.run([str(h / NEW / "bin" / "brunna"), "doctor"], self.i.env, cwd=str(h), check=False)
        self.assertNotIn("aren't trusted", r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
