"""The inventory of what an instance still finds by an old name (bin/names_inventory.py; docs/design/rename-migrate.md,
"The inventory"): its pieces, on a fake HOME. The whole of it, plan to verify, is tests/test_migrate_names_e2e.py.

    bin/py -m unittest tests.test_names_inventory
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import names  # noqa: E402
import names_inventory as inv  # noqa: E402
import runtime_ports  # noqa: E402


class Pieces(unittest.TestCase):
    def setUp(self):
        self.home = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        p = mock.patch.dict(os.environ, {**names.env_strip(os.environ), "HOME": str(self.home)}, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.old = str(self.home / names.old("product"))
        self.plan = {"checkout": {"old": self.old, "new": str(self.home / names.new("product"))}}

    def ndl(self, back: bool = False):
        """The needles for the old paths; back, for the new ones (as migrate-names looks after a rollback)."""
        pair = ("checkout", self.old, self.plan["checkout"]["new"])
        with mock.patch.object(inv, "moving", return_value=[(pair[0], pair[2], pair[1]) if back else pair]):
            return inv.needles(self.plan)

    def test_an_old_path_is_found_as_a_path_and_not_as_part_of_a_longer_name(self):
        ndl = self.ndl()
        text = "\n".join([f"a {self.old}/bin/x", f"b {self.old}-bus/x", f"c ~/{names.old('product')}", "d nothing",
                          f"e {self.old}.git"])
        self.assertEqual(inv.find(text, ndl), [1, 3])

    def test_a_rules_file_is_split_between_the_platforms_block_and_the_owners_lines(self):
        ndl = self.ndl()
        ws = self.home / "ws"
        ws.mkdir()
        begin, end = names.block(names.old("marker"))
        rules = runtime_ports.rules_file_names()[0]
        (ws / rules).write_text(f"mine {self.old}\n{begin}\nx {self.old}/bin\n{end}\n")
        got = sorted((h["cls"], h["what"]) for h in inv._rules_hits(ws, ndl))
        self.assertEqual([c for c, _w in got], ["owner's", "rebuilt"])

    def test_a_link_is_read_never_followed(self):
        ndl = self.ndl()
        d = self.home / "d"
        d.mkdir()
        os.symlink(self.old + "/x", d / "l")
        os.symlink("/elsewhere", d / "m")
        got = inv._link_hits(d, ndl)
        self.assertEqual([pathlib.Path(h["where"]).name for h in got], ["l"])

    def test_old_variable_spellings_in_an_owners_file(self):
        f = self.home / "services.tsv"
        f.write_text(f"a\t{names.env_old('ROOT')}=1\nb\t{names.env('ROOT')}=1\n")
        got = inv._env_hits(f, "owner's")
        self.assertEqual(len(got), 1)
        self.assertIn("1", got[0]["what"])

    def test_the_origin_is_read_from_the_config_file_without_git(self):
        co = self.home / "co"
        (co / ".git").mkdir(parents=True)
        bare = self.home / "git-origin" / f"{names.old('product')}.git"
        (co / ".git" / "config").write_text(f'[core]\n\tbare = false\n[remote "origin"]\n\turl = {bare}\n'
                                            '\tfetch = +refs/heads/*:refs/remotes/origin/*\n')
        got = inv._origin(co)
        self.assertEqual(got["old"], str(bare))
        self.assertEqual(got["new"], str(bare.with_name(f"{names.new('product')}.git")))

    def test_an_origin_elsewhere_keeps_its_name(self):
        co = self.home / "co"
        (co / ".git").mkdir(parents=True)
        (co / ".git" / "config").write_text('[remote "origin"]\n\turl = git@example.org:o/r.git\n')
        self.assertIsNone(inv._origin(co)["new"])

    def test_the_stamp_round_trip(self):
        st = self.home / "state"
        with mock.patch.object(hubconf, "STATE", st):
            self.assertIsNone(inv.stamp())
            inv.write_stamp("v1.0.0", "init")
            self.assertEqual(inv.stamp()["release"], "v1.0.0")

    def test_a_file_that_cant_be_read_is_named(self):
        """Never passed over in silence: a big file is read whole, a dangling link or an unreadable file is a hit."""
        ndl = self.ndl()
        big = self.home / "big.txt"
        big.write_text("x" * (3 << 20) + f"\n{self.old}/bin\n")
        self.assertEqual(len(inv._file_hits(big, "owner's", ndl)), 1)
        dangling = self.home / "gone.md"
        os.symlink(self.home / "nowhere", dangling)
        got = inv._file_hits(dangling, "owner's", ndl)
        self.assertEqual(len(got), 1)
        self.assertIn("nowhere", got[0]["what"])
        linked = self.home / "linked.md"
        (self.home / "target.md").write_text(f"{self.old}/x\n")
        os.symlink(self.home / "target.md", linked)
        self.assertEqual(len(inv._file_hits(linked, "owner's", ndl)), 1, "a link is read through to its file")
        if os.geteuid() != 0:
            locked = self.home / "locked.json"
            locked.write_text("{}")
            os.chmod(locked, 0)
            self.addCleanup(os.chmod, locked, 0o600)
            self.assertEqual(len(inv._file_hits(locked, "owner's", ndl)), 1)

    def test_a_declined_move_is_kept_in_the_stamp(self):
        st = self.home / "state"
        with mock.patch.object(hubconf, "STATE", st), mock.patch.object(hubconf, "MAIN", pathlib.Path(self.old)):
            os.makedirs(self.old)
            self.assertIsNotNone(inv.layout()["checkout"]["new"])
            inv.write_stamp("v1.0.0", "migrate-names", {"checkout": self.old})
            self.assertIsNone(inv.layout()["checkout"]["new"], "the owner's no holds once the journal is gone")
            inv.write_stamp("v1.0.1", "doctor")
            self.assertIsNone(inv.layout()["checkout"]["new"], "a stamp written again keeps it")

    def test_hooks_that_cant_be_read_are_named(self):
        import project_git
        with mock.patch.object(project_git, "data", side_effect=project_git.Unavailable("no sandbox here")):
            got = inv._hooks_hits({"name": "alpha", "workspace": "/w", "common": "/w/.git"}, self.ndl())
        self.assertEqual(len(got), 1)
        self.assertIn("no sandbox here", got[0]["what"])

    def small_plan(self):
        ws = self.home / "workspace" / "alpha"
        (ws / ".git").mkdir(parents=True)
        cfg = self.home / "cfg"
        cfg.mkdir()
        return ws, {"checkout": {"old": self.old}, "settings": {"old": str(cfg / "x.json")}, "config": str(cfg),
                    "state": str(self.home / "state"),
                    "projects": [{"name": "alpha", "workspace": str(ws), "common": str(ws / ".git")}],
                    "platform_repos": []}

    def test_after_a_rollback_what_couldnt_be_read_is_never_clean(self):
        """The back mode keeps only the platform's classes, but a rules file or hooks it couldn't read are unknown, as
        they block forward, never dropped as the owner's."""
        import project_git
        ws, plan = self.small_plan()
        os.symlink(self.home / "nowhere", ws / "CLAUDE.local.md")
        with mock.patch.object(project_git, "data", side_effect=project_git.Unavailable("no sandbox here")), \
                mock.patch.object(inv, "unit_folder", return_value=self.home / "units"), \
                mock.patch.object(hubconf, "cli_folder", return_value=self.home / "bin"):
            got = inv.scan(plan, back=self.ndl())
        self.assertEqual(sorted(h["cls"] for h in got), ["unknown", "unknown"], got)
        self.assertTrue(any("no sandbox here" in h["what"] for h in got) and
                        any("nowhere" in h["what"] for h in got), got)

    def tool_hits(self, sandboxed: bool, back: bool = False) -> dict:
        ws, plan = self.small_plan()
        plan["projects"][0]["sandboxed"] = sandboxed
        plan["checkout"]["new"] = self.plan["checkout"]["new"]
        for rel in (".claude/settings.json", ".claude/settings.local.json", ".codex/config.toml"):
            f = ws / rel
            f.parent.mkdir(exist_ok=True)
            f.write_text(f'command = "{self.plan["checkout"]["new"] if back else self.old}/bin/hook"\n')
        import project_git
        with mock.patch.object(project_git, "data", return_value={}), \
                mock.patch.object(inv, "unit_folder", return_value=self.home / "units"), \
                mock.patch.object(hubconf, "cli_folder", return_value=self.home / "bin"), \
                mock.patch.object(runtime_ports, "settings_files", return_value=[]), \
                mock.patch.object(runtime_ports, "mcp_registrations_everywhere", return_value={}):
            hits = inv.scan(plan, back=self.ndl(back=True) if back else None)
        return {str(pathlib.Path(h["where"]).relative_to(ws)): h["cls"] for h in hits
                if pathlib.Path(h["where"]).is_relative_to(ws) and "/" in str(pathlib.Path(h["where"]).relative_to(ws))}

    def test_a_projects_own_file_in_a_tool_folder_is_the_owners(self):
        """Only what the platform renders whole for that project is rebuilt: a sandboxed project's Claude Code
        settings.local.json and Codex session config.toml. Any other file there is the owner's (shown and asked): a
        project's own settings.json, an unsandboxed project's settings.local.json (the platform's hooks beside the
        owner's entries) and config.toml."""
        got = self.tool_hits(sandboxed=False)
        self.assertEqual(got, {".claude/settings.json": "owner's", ".claude/settings.local.json": "owner's",
                               ".codex/config.toml": "owner's"})

    def test_a_sandboxed_projects_session_config_is_the_platforms(self):
        got = self.tool_hits(sandboxed=True)
        self.assertEqual(got, {".claude/settings.json": "owner's", ".claude/settings.local.json": "rebuilt",
                               ".codex/config.toml": "rebuilt"})

    def test_after_a_rollback_a_projects_tool_file_naming_a_new_path_is_found_whatever_its_class(self):
        """The back mode keeps only the platform's classes, but the projects' files in the coding agents' folders are
        kept whatever their class: an unsandboxed project's settings.local.json whose sync-local-setup failed in the
        render back still names the new paths, and the preflight refused while any did."""
        for sandboxed in (False, True):
            for d in ("workspace", "cfg"):
                shutil.rmtree(self.home / d, ignore_errors=True)
            got = self.tool_hits(sandboxed=sandboxed, back=True)
            self.assertEqual(sorted(got), [".claude/settings.json", ".claude/settings.local.json",
                                           ".codex/config.toml"], (sandboxed, got))

    def test_a_worktrees_link_to_the_main_checkouts_file_of_the_same_name_isnt_its_own(self):
        """worktree-memory.sh links a worktree's settings.local.json to the main checkout's: that file is listed (and
        handled) from the main checkout, the link never (so the preflight doesn't refuse it as a link). A link
        anywhere else, to a file of another name, or to a main file that is itself a link, is still listed."""
        ws, plan = self.small_plan()
        (ws / ".claude").mkdir()
        main = ws / ".claude" / "settings.local.json"
        main.write_text("{}\n")
        (ws / ".claude" / "other.json").write_text("{}\n")
        elsewhere = self.home / "dotfiles.json"
        elsewhere.write_text("{}\n")
        tops = []
        for n, (fname, target) in enumerate([("settings.local.json", main), ("settings.local.json", elsewhere),
                                             ("settings.json", ws / ".claude" / "other.json")]):
            top = ws / ".claude" / "worktrees" / f"w{n}"
            (top / ".claude").mkdir(parents=True)
            (top / ".claude" / fname).symlink_to(target)
            admin = ws / ".git" / "worktrees" / f"w{n}"
            admin.mkdir(parents=True)
            (admin / "gitdir").write_text(f"{top}/.git\n")
            tops.append(top)
        got = {str(f) for f, _r in inv.tool_files(plan)}
        self.assertIn(str(main), got)
        self.assertNotIn(str(tops[0] / ".claude" / "settings.local.json"), got)
        self.assertIn(str(tops[1] / ".claude" / "settings.local.json"), got)
        self.assertIn(str(tops[2] / ".claude" / "settings.json"), got)
        # the main checkout's file a link itself: the worktree's link is listed (and refused) as before
        main.unlink()
        main.symlink_to(elsewhere)
        got = {str(f) for f, _r in inv.tool_files(plan)}
        self.assertIn(str(tops[0] / ".claude" / "settings.local.json"), got)
        # the main checkout's tool folder a link (its file never listed from there): the worktree's link is listed too
        main.unlink()
        real = self.home / "real-claude"
        (ws / ".claude").rename(real)
        (real / "settings.local.json").write_text("{}\n")
        (ws / ".claude").symlink_to(real)
        got = {str(f) for f, _r in inv.tool_files(plan)}
        self.assertIn(str(ws / ".claude"), got, "a linked tool folder is listed itself, to be refused")
        self.assertIn(str(tops[0] / ".claude" / "settings.local.json"), got)
        # a worktree's tool folder that is a link: listed itself
        shutil.rmtree(tops[1] / ".claude")
        (tops[1] / ".claude").symlink_to(real)
        self.assertIn(str(tops[1] / ".claude"), {str(f) for f, _r in inv.tool_files(plan)})

    def test_an_agents_mcp_settings_that_cant_be_read_block(self):
        """The migration's reader can't read a runtime's settings: unknown (it blocks --verify), never taken for none
        registered."""
        import project_git
        ws, plan = self.small_plan()
        bad = {"codex": ([], [{"file": "/h/.codex/config.toml", "why": "cannot read it", "scope": "user"}])}
        with mock.patch.object(project_git, "data", return_value={}), \
                mock.patch.object(inv, "unit_folder", return_value=self.home / "units"), \
                mock.patch.object(hubconf, "cli_folder", return_value=self.home / "bin"), \
                mock.patch.object(runtime_ports, "settings_files", return_value=[]), \
                mock.patch.object(runtime_ports, "mcp_registrations_everywhere", return_value=bad):
            hits = inv.scan(plan)
        got = [h for h in hits if h["where"] == "/h/.codex/config.toml"]
        self.assertEqual([h["cls"] for h in got], ["unknown"], hits)
        self.assertTrue(inv.blocking(got, after=True))

    def test_a_checkout_worktrees_tool_link_naming_the_old_path_is_found(self):
        """worktree-memory.sh's .claude/settings.local.json link in a linked worktree of the checkout: rewritten (the
        render re-points it), so --verify sees one left."""
        import project_git
        _ws, plan = self.small_plan()
        co = pathlib.Path(self.old)
        top = co / ".claude" / "worktrees" / "w"
        (top / ".claude").mkdir(parents=True)
        admin = co / ".git" / "worktrees" / "w"
        admin.mkdir(parents=True)
        (admin / "gitdir").write_text(f"{top}/.git\n")
        link = top / ".claude" / "settings.local.json"
        link.symlink_to(co / ".claude" / "settings.local.json")
        with mock.patch.object(project_git, "data", return_value={}), \
                mock.patch.object(inv, "unit_folder", return_value=self.home / "units"), \
                mock.patch.object(hubconf, "cli_folder", return_value=self.home / "bin"), \
                mock.patch.object(runtime_ports, "settings_files", return_value=[]), \
                mock.patch.object(runtime_ports, "mcp_registrations_everywhere", return_value={}):
            hits = inv.scan(plan, back=self.ndl())
        self.assertEqual([h["cls"] for h in hits if h["where"] == str(link)], ["rewritten"], hits)

    def test_what_blocks(self):
        hits = [inv.hit(c, "/x", "") for c in inv.CLASSES]
        self.assertEqual([h["cls"] for h in inv.blocking(hits, False)], ["unknown"])
        self.assertEqual(sorted(h["cls"] for h in inv.blocking(hits, True)), sorted(inv.BLOCKS_AFTER))


if __name__ == "__main__":
    unittest.main()
