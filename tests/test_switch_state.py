"""The switch record decides (docs/design/git-broker.md, "Switch state: the rebuild's record is the authority", r5):
while <state>/git-broker/<project>/switch.json exists the project is published fenced, with the record's folders,
whatever its registry entry says; an entry overlapping a recorded folder is published disabled; only the rebuild
writes a record and only `brunna git-broker off` removes one, under the registry's lock with a publish. Each test runs
the platform's code in a child process on a throwaway config and state (nothing live is read or written)."""
import errno
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
import unicodedata
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"
sys.path.insert(0, str(BIN))
import switch_state  # noqa: E402

PRELUDE = textwrap.dedent("""
    import json, os, pathlib, sys
    sys.path.insert(0, sys.argv[1])
    import hubconf, registry, switch_state, isolation, policy
    STATE = hubconf.STATE
    def rec(name, ws, rt=None, state="rebuilt", git=True):
        r = switch_state.record(state, ws, rt, git=switch_state.git_identity(ws) if git and state == "rebuilt" else None,
                                at="20261204-000000" if state == "rebuilt" else None)
        switch_state.write(name, r, STATE)
        return r
    def pub():
        return json.loads((registry.CACHE / "index.json").read_text())
    out = {}
""")

APPLE = sys.platform == "darwin"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="sw")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = self.tmp / "state"
        self.cfg = self.tmp / "config"
        self.reg = self.cfg / "projects"
        self.reg.mkdir(parents=True)
        self.svc = self.tmp / "services"
        self.settings = {"v": 1, "registry_dir": "projects", "owner": {"address": "owner", "tag": "owner"},
                         "services_root": str(self.svc)}
        self.write_settings()
        self.env = {**{k: v for k, v in os.environ.items()
                       if not k.startswith(("AGENT_HUB_", "BRUNNA_")) or k in ("AGENT_HUB_PYTHON", "BRUNNA_PYTHON")},
                    "HOME": str(self.tmp / "home"), "AGENT_HUB_CONFIG": str(self.cfg),
                    "AGENT_HUB_STATE": str(self.state), "AGENT_HUB_LANG_UI": "en"}

    def write_settings(self):
        (self.cfg / "hub.json").write_text(json.dumps(self.settings))

    def ws(self, name, make=True) -> pathlib.Path:
        p = self.tmp / "ws" / name
        if make:
            p.mkdir(parents=True, exist_ok=True)
        return p

    def entry(self, name, ws=None, on=True, extra=""):
        ws = ws if ws is not None else self.ws(name)
        enf = "enforce:\n  sandbox: true\n  git: platform\n" if on else "enforce:\n  sandbox: true\n"
        (self.reg / f"{name}.yaml").write_text(f"v: 1\nname: {name}\npaths:\n  workspace: {ws}\n{enf}{extra}")

    def run_py(self, body: str, ok=True) -> dict:
        r = subprocess.run([sys.executable, "-c", PRELUDE + textwrap.dedent(body) + "\nprint(json.dumps(out, default=str))",
                            str(BIN)], env=self.env, capture_output=True, text=True, timeout=120)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            self.fail(r.stdout + r.stderr)


class RegistryEdit(Base):
    """A registry edit alone never unfences a recorded project."""

    def check_fenced(self, body_before: str = ""):
        got = self.run_py(body_before + """
            i = registry.refresh()
            d = i["projects"].get("pa")
            out["doc"] = d
            out["sandboxed"] = isolation.sandboxed(d)
            out["git"] = policy.git_platform(d)
            out["switched"] = i.get("switched", {})
            out["errors"] = i.get("errors", {})
            out["published_switch"] = pub()["projects"]["pa"].get("switch")
            out["roster"] = hubconf.roster_projects().get("pa")
        """)
        self.assertTrue(got["sandboxed"], got)
        self.assertTrue(got["git"], got)
        self.assertEqual(got["doc"]["enforce"]["git"], "platform")
        self.assertIsNotNone(got["published_switch"])
        self.assertEqual(got["roster"]["enforce"], {"sandbox": True, "git": "platform"} | {
            k: v for k, v in got["roster"]["enforce"].items() if k not in ("sandbox", "git")})
        self.assertTrue(got["roster"]["switch"])
        return got

    def setUp(self):
        super().setUp()
        self.entry("pa")
        self.run_py(f"rec('pa', {str(self.ws('pa'))!r})\nregistry.refresh()")

    def test_switched_off_in_the_yaml(self):
        self.entry("pa", on=False)
        got = self.check_fenced()
        self.assertIn("git-broker off pa", got["switched"]["pa"])

    def test_enforce_removed(self):
        (self.reg / "pa.yaml").write_text(f"v: 1\nname: pa\npaths:\n  workspace: {self.ws('pa')}\n")
        got = self.check_fenced()
        self.assertIn("git-broker off pa", got["switched"]["pa"])

    def test_exempt(self):
        self.settings["service_sandbox_exempt"] = ["pa"]
        self.write_settings()
        got = self.check_fenced()
        self.assertNotIn("pa", got["errors"])   # the exempt rule is skipped for a recorded name: it validates
        self.assertIn("service_sandbox_exempt", got["switched"]["pa"])

    def test_file_removed(self):
        (self.reg / "pa.yaml").unlink()
        self.entry("pb")   # wrong_registry: a registry with no files is never rebuilt from
        got = self.check_fenced()
        self.assertIn("gone", got["switched"]["pa"])
        self.assertTrue((self.state / "shared" / "registry" / "pa.json").exists())   # the cache loop spares it

    def test_file_invalid(self):
        (self.reg / "pa.yaml").write_text("v: 1\nname: pa\nnot a key: [\n")
        self.check_fenced()

    def test_off_then_the_same_edit_unfences(self):
        self.entry("pa", on=False)
        got = self.run_py("""
            with registry.switch_lock():
                out["published"] = registry.publish_switch(without={"pa"}) is not None
                out["removed"] = switch_state.remove("pa", STATE)
            d = registry.refresh()["projects"]["pa"]
            out["sandboxed_git"] = policy.git_platform(d)
            out["switch"] = d.get("switch")
        """)
        self.assertTrue(got["published"] and got["removed"])
        self.assertFalse(got["sandboxed_git"])
        self.assertIsNone(got["switch"])


class Paths(Base):
    def test_a_path_edit_is_an_error_and_the_recorded_paths_stay(self):
        a, b = self.ws("pa"), self.ws("pa2")
        self.entry("pa", ws=a)
        self.run_py(f"rec('pa', {str(a)!r})")
        for ws, err in ((b, True), (a, False)):   # A -> B -> A
            self.entry("pa", ws=ws)
            got = self.run_py("""
                i = registry.refresh()
                out["ws"] = i["projects"]["pa"]["paths"]["workspace"]
                out["errors"] = i["errors"].get("pa", [])
            """)
            self.assertEqual(got["ws"], str(a))
            self.assertEqual(bool(got["errors"]), err, got)

    def test_a_runtime_folder_missing_or_another(self):
        a = self.ws("pa")
        self.entry("pa", ws=a, extra="runtime: {}\n")
        (self.svc / "pa").mkdir(parents=True)
        self.run_py(f"rec('pa', {str(a)!r}, {str(self.svc / 'pa')!r})")
        self.entry("pa", ws=a)   # runtime: dropped
        got = self.run_py("""
            i = registry.refresh()
            out["errors"] = i["errors"].get("pa", [])
            out["runtime"] = str(registry.dirs({**i["projects"]["pa"], "name": "pa"})["runtime"])
            out["letter"] = registry.letter_errors({"name": "pa"}, {"name": "pa", "runtime": {}}, "pa", None)
        """)
        self.assertTrue([e for e in got["errors"] if "runtime" in e], got)
        self.assertEqual(got["runtime"], str(self.svc / "pa"))   # dirs() prefers the record's
        self.assertTrue(got["letter"], got)   # manifest.update can't drop runtime:
        self.entry("pa", ws=a, extra="runtime: {}\n")
        self.settings["services_root"] = str(self.tmp / "elsewhere")   # the root moved: the same error
        self.write_settings()
        got = self.run_py("""out["errors"] = registry.refresh(computed=True)["errors"].get("pa", [])""")
        self.assertTrue([e for e in got["errors"] if "runtime folder" in e], got)


class Overlap(Base):
    """Another entry whose folders are, hold or sit inside a recorded folder is published disabled, never from its last
    valid doc; folders compared by identity."""

    def setUp(self):
        super().setUp()
        self.a = self.ws("Alpha")
        self.entry("pa", ws=self.a)

    def record(self):
        self.run_py(f"rec('pa', {str(self.a)!r})")

    def published(self, name="pb") -> dict:
        return self.run_py(f"""
            i = registry.refresh()
            out["doc"] = i["projects"].get({name!r})
            out["errors"] = i["errors"].get({name!r}, [])
        """)

    def assert_disabled(self, got):
        self.assertEqual(got["doc"].get("disabled"), {"overlaps": ["pa"]}, got)
        self.assertNotIn("paths", got["doc"])
        self.assertNotIn("allow_write", got["doc"])
        self.assertTrue(got["errors"])

    def test_a_copy_under_a_new_name_and_inside_and_around(self):
        self.record()
        for ws in (self.a, self.a / "sub", self.a.parent):
            self.entry("pb", ws=ws, on=False)
            self.assert_disabled(self.published())

    @unittest.skipUnless(APPLE, "APFS: case-insensitive, normalization-insensitive, firmlinked")
    def test_another_case_normalization_and_firmlink(self):
        nfd = self.ws(unicodedata.normalize("NFD", "Café"))
        self.entry("pa", ws=nfd)
        self.a = nfd
        self.record()
        for ws in (str(nfd.parent / "CAFÉ"),
                   str(nfd.parent / unicodedata.normalize("NFC", "Café")),
                   "/System/Volumes/Data" + str(nfd)):
            self.entry("pb", ws=ws, on=False)
            self.assert_disabled(self.published())
            self.assertTrue(switch_state.new_project_refusal("pc", [ws], self.state), ws)

    def test_an_overlap_that_predates_the_rebuild_is_never_its_last_valid_doc(self):
        b = self.ws("pb")
        self.entry("pb", ws=b, on=False, extra=f"allow_write:\n  - {self.a}\n")
        self.published()   # pb published (and cached) while A had no record
        self.record()
        self.assert_disabled(self.published())

    def test_a_folder_replaced_by_a_link_under_an_unchanged_yaml(self):
        b = self.ws("pb")
        self.entry("pb", ws=b, on=False)
        self.record()
        self.assertEqual(self.published()["doc"]["paths"]["workspace"], str(b))
        shutil.rmtree(b)
        b.symlink_to(self.a)
        self.assert_disabled(self.published())

    def test_the_rebuild_precondition_refuses_while_one_stands(self):
        self.entry("pb", ws=self.a / "sub", on=False)
        got = self.run_py("""
            import git_rebuild as gr
            ps = registry.refresh()["projects"]
            out["refused"] = gr.overlapping("pa", {**ps["pa"], "name": "pa"}, ps)
        """)
        self.assertEqual(got["refused"], ["pb"])

    def test_lookups_through_the_overlapping_spelling_resolve_to_the_recorded_project(self):
        (self.a / "w").mkdir()
        self.entry("pb", ws=self.a, on=False)
        self.record()
        spelled = self.a.parent / self.a.name.lower() / "w" if APPLE else self.a / "w"
        got = self.run_py(f"""
            registry.refresh()
            import project_git
            out["holding"] = (project_git.holding({str(spelled)!r}) or [None])[0]
            out["at"] = (policy.project_at({str(self.a / 'w')!r}) or {{}}).get("name")
            out["fenced"] = policy.git_platform(project_git.holding({str(spelled)!r})[1])
        """)
        self.assertEqual(got["holding"], "pa")
        self.assertEqual(got["at"], "pa")
        self.assertTrue(got["fenced"])

    def test_two_recorded_projects_overlapping(self):
        self.entry("pb", ws=self.a / "sub")
        (self.a / "sub").mkdir()
        self.record()
        self.run_py(f"rec('pb', {str(self.a / 'sub')!r})")
        got = self.run_py("""
            i = registry.refresh()
            out["a"], out["b"] = i["projects"]["pa"].get("switch"), i["projects"]["pb"].get("switch")
            out["errors"] = i["errors"]
        """)
        self.assertTrue(got["a"] and got["b"])
        self.assertTrue(got["errors"].get("pa") and got["errors"].get("pb"))


class Missing(Base):
    def test_missing_folders_are_compared_from_their_nearest_ancestor(self):
        a = self.ws("pa")
        rec = switch_state.folders(switch_state.record("rebuilt", a))
        self.assertFalse(switch_state.overlap(self.tmp / "ws" / "idea-new", rec))       # a new idea sandbox
        self.assertFalse(switch_state.overlap(self.tmp / "ws" / "new" / "deeper", rec))  # onboarding into a new folder
        self.assertTrue(switch_state.overlap(a / "not" / "yet", rec))                    # inside a recorded one
        # a recorded runtime folder not made yet: an entry next to it isn't refused, one below it is
        rt = switch_state.folders(switch_state.record("rebuilt", a, self.svc / "pa"))
        self.assertFalse(switch_state.overlap(self.svc / "pb", rt))
        self.assertTrue(switch_state.overlap(self.svc / "pa" / "x", rt))

    def test_other_errors_count_as_overlapping(self):
        a = self.ws("pa")
        rec = switch_state.folders(switch_state.record("rebuilt", a))
        for code in (errno.EPERM, errno.ELOOP):
            def st(p, code=code):
                if p == str(self.tmp / "ws" / "pb"):
                    raise OSError(code, os.strerror(code))
                return os.stat(p)
            self.assertTrue(switch_state.overlap(self.tmp / "ws" / "pb", rec, stat_=st))


class Records(Base):
    def test_absent_only_on_enoent_and_enotdir(self):
        self.assertIsNone(switch_state.read("pa", self.state))
        (self.state / "git-broker").mkdir(parents=True)
        (self.state / "git-broker" / "pa").write_text("a file")   # ENOTDIR
        self.assertIsNone(switch_state.read("pa", self.state))
        (self.state / "git-broker" / "pa").unlink()
        f = switch_state.path("pa", self.state)
        f.parent.mkdir()
        f.write_text("{torn")
        self.assertIs(switch_state.read("pa", self.state), switch_state.UNREADABLE)
        with mock.patch.object(switch_state.os, "open", side_effect=PermissionError(errno.EPERM, "denied")):
            self.assertIs(switch_state.read("pa", self.state), switch_state.UNREADABLE)

    def test_an_unreadable_record_is_fenced_with_no_folders(self):
        self.entry("pa")
        f = switch_state.path("pa", self.state)
        f.parent.mkdir(parents=True)
        f.write_text("{torn")
        got = self.run_py("""
            import git_broker
            i = registry.refresh()
            d = i["projects"]["pa"]
            out["fenced"], out["ws"] = isolation.sandboxed(d), (d.get("paths") or {}).get("workspace")
            out["state"] = git_broker.switch_state("pa")
        """)
        self.assertTrue(got["fenced"])
        self.assertIsNone(got["ws"])
        self.assertEqual(got["state"], "recorded, mismatch")

    def test_no_old_doc_publishes_the_minimal_fenced_doc(self):
        self.entry("pb")
        a = self.ws("pa")
        got = self.run_py(f"""
            rec('pa', {str(a)!r}, state="rebuilding")
            d = registry.refresh()["projects"]["pa"]
            out["doc"] = d
        """)
        self.assertEqual(got["doc"]["paths"], {"workspace": str(a)})
        self.assertEqual(got["doc"]["enforce"], {"sandbox": True, "git": "platform"})
        self.assertNotIn("services", got["doc"])

    @unittest.skipIf(os.geteuid() == 0, "root reads a folder whatever its mode")
    def test_a_listing_that_fails_keeps_the_old_index(self):
        self.entry("pa")
        self.run_py("registry.refresh()")
        before = (self.state / "shared" / "registry" / "index.json").read_text()
        (self.state / "git-broker").mkdir(parents=True, exist_ok=True)
        os.chmod(self.state / "git-broker", 0)
        self.addCleanup(os.chmod, self.state / "git-broker", 0o700)
        self.entry("pa", on=False)
        self.run_py("registry.refresh()")
        self.assertEqual((self.state / "shared" / "registry" / "index.json").read_text(), before)

    def test_an_overlay_that_doesnt_validate_keeps_the_last_valid_fenced_doc(self):
        self.entry("pa", extra="purpose: first\n")
        a = self.ws("pa")
        got = self.run_py(f"""
            rec('pa', {str(a)!r})
            registry.refresh()
            first = registry.validate
            registry.validate = lambda doc, stem: ["no"] if doc.get("switch") is None and stem == "pa" and doc.get("purpose") == "second" else first(doc, stem)
            open({str(self.reg / 'pa.yaml')!r}, "a").write("")
            import yaml
            p = pathlib.Path({str(self.reg / 'pa.yaml')!r})
            p.write_text(p.read_text().replace("first", "second"))
            i = registry.refresh()
            out["purpose"] = i["projects"]["pa"].get("purpose")
            out["fenced"] = i["projects"]["pa"].get("switch") is not None
            out["errors"] = i["errors"].get("pa")
        """)
        self.assertTrue(got["fenced"])
        self.assertEqual(got["purpose"], "first", got)

    def test_the_format(self):
        self.entry("pa")
        got = self.run_py("""
            registry.refresh()
            out["format"] = pub()["format"]
            registry.INDEX_FORMAT = 2   # older code
            try:
                registry.published()
            except registry.NoIndex as e:
                out["published"] = str(e)
            try:
                registry.refresh()
            except registry.NoIndex as e:
                out["refresh"] = str(e)
        """)
        self.assertEqual(got["format"], 3)
        self.assertIn("newer code", got["published"])
        self.assertIn("newer code", got["refresh"])

    def test_states(self):
        a = self.ws("pa")
        (a / ".git").mkdir()
        self.entry("pa")
        got = self.run_py(f"""
            import git_broker
            out["none"] = git_broker.switch_state("pa", {{"enforce": {{"sandbox": True, "git": "platform"}}}})
            out["off"] = git_broker.switch_state("pa", {{"enforce": {{"sandbox": True}}}})
            rec('pa', {str(a)!r}, state="rebuilding")
            out["rebuilding"] = git_broker.switch_state("pa")
            rec('pa', {str(a)!r})
            out["rebuilt"] = git_broker.switch_state("pa")
            os.rename({str(a / '.git')!r}, {str(a / 'old')!r}); os.mkdir({str(a / '.git')!r})
            out["git"] = git_broker.switch_state("pa")
        """)
        self.assertEqual(got, {"none": "on, not rebuilt", "off": "off", "rebuilding": "on, not rebuilt",
                               "rebuilt": "rebuilt", "git": "recorded, mismatch"})


class Commands(Base):
    """The rebuild's two writes and off, against the registry, under its lock."""

    def setUp(self):
        super().setUp()
        self.a = self.ws("pa")
        (self.a / ".git").mkdir()
        self.entry("pa")

    def test_off_publishes_before_it_unlinks_and_renders_after_the_lock(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            rec('pa', {str(self.a)!r})
            registry.refresh()
            seen = []
            def render(p):
                with registry.refresh_lock(exclusive=True, wait_s=0) as held:
                    seen.append(bool(held))
                seen.append(switch_state.read("pa") is None)
                return 0
            real = registry.publish_switch
            def publish(without=frozenset()):
                seen.append(switch_state.read("pa") is not None)   # the record still there while it publishes
                return real(without)
            registry.publish_switch = publish
            out["code"] = w.off_command("pa", ask=lambda q: "y", render=render)
            out["seen"] = seen
            out["switch"] = pub()["projects"]["pa"].get("switch")
            out["again"] = w.off_command("pa", ask=lambda q: "y", render=lambda p: 0)   # idempotent
        """)
        self.assertEqual(got["code"], 0)
        self.assertEqual(got["seen"][:3], [True, True, True])
        self.assertIsNone(got["switch"])
        self.assertEqual(got["again"], 0)

    def test_off_with_a_publish_that_fails_keeps_the_record(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            rec('pa', {str(self.a)!r})
            registry.publish_switch = lambda without=frozenset(): None
            out["code"] = w.off_command("pa", ask=lambda q: "y", render=lambda p: 0)
            out["kept"] = switch_state.read("pa") is not None
        """)
        self.assertEqual(got, {"code": 1, "kept": True})

    def test_off_from_a_linked_worktree_refuses(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            rec('pa', {str(self.a)!r})
            hubconf.worktree_lookup = lambda: True
            out["code"] = w.off_command("pa", ask=lambda q: "y", render=lambda p: 0)
            out["kept"] = switch_state.read("pa") is not None
        """)
        self.assertEqual(got, {"code": 1, "kept": True})

    def test_the_rebuild_against_a_registry_edit(self):
        b = self.ws("pb")
        got = self.run_py(f"""
            import git_rebuild_write as w, git_broker
            sw = w.Switch()
            pinned = sw.begin("pa")
            out["begin"] = pub()["projects"]["pa"]["switch"]["state"]
            out["state"] = git_broker.switch_state("pa")
            p = pathlib.Path({str(self.reg / 'pa.yaml')!r})
            p.write_text(p.read_text().replace({str(self.a)!r}, {str(b)!r}))   # a path edit mid-rebuild
            out["pinned_ws"] = registry.refresh()["projects"]["pa"]["paths"]["workspace"]
            try:
                sw.finish("pa", pinned, "20261204-000000")
            except w.Refused as e:
                out["finish"] = str(e)
            out["after"] = switch_state.read("pa")["state"]
        """)
        self.assertEqual(got["begin"], "rebuilding")
        self.assertEqual(got["state"], "on, not rebuilt")
        self.assertEqual(got["pinned_ws"], str(self.a))
        self.assertIn("changed its folders", got["finish"])
        self.assertEqual(got["after"], "rebuilding")

    def test_a_new_overlapping_entry_mid_rebuild(self):
        got = self.run_py(f"""
            import git_rebuild_write as w
            sw = w.Switch()
            pinned = sw.begin("pa")
            pathlib.Path({str(self.reg / 'pb.yaml')!r}).write_text("v: 1\\nname: pb\\npaths:\\n  workspace: {self.a / 'x'}\\n")
            out["pb"] = registry.refresh()["projects"]["pb"].get("disabled")
            try:
                sw.finish("pa", pinned, "t")
            except w.Refused as e:
                out["finish"] = str(e)
            out["after"] = switch_state.read("pa")["state"]
        """)
        self.assertEqual(got["pb"], {"overlaps": ["pa"]})
        self.assertIn("overlap", got["finish"])
        self.assertEqual(got["after"], "rebuilding")

    def test_the_rebuild_writes_rebuilt_last(self):
        got = self.run_py("""
            import git_rebuild_write as w, git_broker
            sw = w.Switch()
            pinned = sw.begin("pa")
            r = sw.finish("pa", pinned, "20261204-000000")
            out["state"] = git_broker.switch_state("pa")
            out["published"] = pub()["projects"]["pa"]["switch"]["state"]
        """)
        self.assertEqual(got, {"state": "rebuilt", "published": "rebuilt"})

    def test_a_begin_whose_publish_fails_takes_the_record_back(self):
        got = self.run_py("""
            import git_rebuild_write as w
            registry.publish_switch = lambda without=frozenset(): None
            try:
                w.Switch().begin("pa")
            except w.Refused as e:
                out["why"] = str(e)
            out["record"] = switch_state.read("pa")
        """)
        self.assertIn("taken back", got["why"])
        self.assertIsNone(got["record"])

    def test_the_precondition_and_a_record_standing(self):
        got = self.run_py(f"""
            import git_rebuild as gr
            rec('pa', {str(self.a)!r})
            ps = registry.refresh()["projects"]
            own = gr.own_entry("pa", {{**ps["pa"], "name": "pa"}})
            out["match"] = gr.switch_refusals("pa", own, ps, STATE)
            os.rename({str(self.a / '.git')!r}, {str(self.a / 'g2')!r}); os.mkdir({str(self.a / '.git')!r})
            out["git_only"] = gr.switch_refusals("pa", own, ps, STATE)   # only the .git differs: rebuilt over
            rec('pa', {str(self.a)!r}, state="rebuilding")
            out["leftover"] = gr.switch_refusals("pa", own, ps, STATE)
            rec('pa', {str(self.ws('elsewhere'))!r})
            out["paths"] = gr.switch_refusals("pa", own, ps, STATE)
            switch_state.path("pa").write_text("{{torn")
            out["unreadable"] = gr.switch_refusals("pa", own, ps, STATE)
            p = pathlib.Path({str(self.reg / 'pa.yaml')!r})
            p.write_text(p.read_text().replace("  git: platform\\n", ""))
            rec('pa', {str(self.a)!r})
            ps = registry.refresh()["projects"]
            out["yaml_off"] = policy.git_platform(gr.own_entry("pa", {{**ps["pa"], "name": "pa"}}))
            out["published_on"] = policy.git_platform(ps["pa"])
        """)
        self.assertEqual(got["match"], [])
        self.assertEqual(got["git_only"], [])
        self.assertEqual(got["leftover"], [])
        self.assertTrue(got["paths"] and "git-broker off" in got["paths"][0])
        self.assertTrue(got["unreadable"])
        self.assertFalse(got["yaml_off"])        # S7: a record alone doesn't make it eligible
        self.assertTrue(got["published_on"])


class Refusals(Base):
    def test_uninstall_renames_and_new_names(self):
        a = self.ws("pa")
        self.entry("pa")
        got = self.run_py(f"""
            rec('pa', {str(a)!r})
            import importlib.util
            spec = importlib.util.spec_from_file_location("uninstall", os.path.join(sys.argv[1], "uninstall.py"))
            u = importlib.util.module_from_spec(spec); spec.loader.exec_module(u)
            out["uninstall"] = u.switch_records_refusal()
            out["new_name"] = switch_state.new_project_refusal("pa", [])
            out["new_folder"] = switch_state.new_project_refusal("pz", [{str(a / 'inner')!r}])
            out["fine"] = switch_state.new_project_refusal("pz", [{str(self.tmp / 'ws' / 'pz')!r}])
        """)
        self.assertIn("git-broker off", got["uninstall"])
        self.assertTrue(got["new_name"] and got["new_folder"])
        self.assertIsNone(got["fine"])
        r = subprocess.run([sys.executable, str(BIN / "switch_state.py"), "recorded", "pa", "pq"], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "pa"))   # rename-project.sh's question
        r = subprocess.run([sys.executable, str(BIN / "project-rename.py"), "pa", "pq", "--json"], env=self.env,
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("switched_on", r.stdout + r.stderr)

    def test_doctor_names_the_escape(self):
        (self.state / "git-broker" / "pa").mkdir(parents=True)
        (self.state / "git-broker" / "pa" / "repos.json").write_text(json.dumps({"repos": [{"git": "/x/.git",
                                                                                            "workspace": True}]}))
        self.entry("pa")
        got = self.run_py("""
            registry.refresh()
            from importlib.machinery import SourceFileLoader
            import importlib.util
            loader = SourceFileLoader("agenthub_cli", os.path.join(sys.argv[1], "agenthub"))
            spec = importlib.util.spec_from_loader("agenthub_cli", loader)
            m = importlib.util.module_from_spec(spec); loader.exec_module(m)
            rows = []
            m.doctor_switch_records(lambda level, text, fix=None: rows.append([level, text]))
            out["rows"] = rows
        """)
        self.assertTrue([r for r in got["rows"] if "no switch record" in r[1]], got)


class Backups(unittest.TestCase):
    def test_a_backup_leaves_the_record_out_and_a_restore_drops_one(self):
        import backup
        import hubconf
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="swb")).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with mock.patch.object(hubconf, "STATE", tmp / "state"), \
                mock.patch.object(backup, "owner_included", lambda: [tmp / "state"]):
            self.assertIn(f"{tmp / 'state'}/git-broker/*/switch.json", backup.switch_excludes())
        f = tmp / "restored" / "x" / "git-broker" / "pa" / "switch.json"
        f.parent.mkdir(parents=True)
        f.write_text("{}")
        (f.parent / "repos.json").write_text("{}")
        self.assertEqual(backup.drop_switch_records(tmp / "restored"), [f])
        self.assertTrue((f.parent / "repos.json").exists())


class Accessor(unittest.TestCase):
    def test_every_reader_of_rebuilt_goes_through_switch_state(self):
        """"Is this project rebuilt?" is asked only through git_broker.switch_state (or rebuilt_at); the broker's
        repos.json is read for which repos it owns, never for that question, outside the files that keep it."""
        keepers = {"git_broker.py", "git_rebuild_write.py", "agenthub"}
        bad = []
        for f in sorted(BIN.iterdir()):
            if not f.is_file() or f.suffix not in ("", ".py") or f.name == "switch_state.py":
                continue
            try:
                text = f.read_text()
            except UnicodeDecodeError:
                continue
            if "git_broker.rebuilt(" in text or "def rebuilt(" in text:
                bad.append(f"{f.name}: rebuilt()")
            if ("repos_file(" in text or "repos.json" in text) and f.name not in keepers \
                    and "repos.json" not in "".join(text.split('"""')[1:2]):
                bad.append(f"{f.name}: reads repos.json")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
