"""The git fence (docs/design/git-broker.md, "The fence", r2 B2; step 1 of its order of work): for a project whose git goes
through the platform (the registry's enforce.git: platform, owner-only), no sandbox of it writes a git dir or makes one,
anywhere it may write. The neutral port (policy.git_fence), its Seatbelt rendering in both profile kinds (services and
command jobs, cap-run), Landlock's refusal, and the fence itself under the real Seatbelt profile with real git: every
planting route the design measured refused, each with an unfenced positive control, and git's reads still working.
Nothing changes for a project not switched on.

    bin/py -m unittest tests.test_git_dir_fence
"""
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

BIN = pathlib.Path(__file__).resolve().parents[1] / "bin"
sys.path.insert(0, str(BIN))
import hubconf  # noqa: E402
import isolation  # noqa: E402
import landlock  # noqa: E402
import names  # noqa: E402
import policy  # noqa: E402
import seatbelt  # noqa: E402

ON = {"name": "proj", "enforce": {"sandbox": True, "git": "platform"}}


def pol_for(ws: pathlib.Path, doc: dict, **kw) -> dict:
    return {"workspace": ws, "write": [], "other_projects": [], "deny_read": [], "credentials": [],
            "credential_files": [], "git_fence": policy.git_fence(doc, [ws]), **kw}


class Port(unittest.TestCase):
    def test_off_unless_switched_on_with_a_sandbox(self):
        for doc in ({}, {"enforce": {"sandbox": True}}, {"enforce": {"git": "platform"}},
                    {"enforce": {"sandbox": False, "git": "platform"}}, {"enforce": {"sandbox": True, "git": "x"}}):
            self.assertFalse(policy.git_platform(doc), doc)
            self.assertIsNone(policy.git_fence(doc, ["/w"]), doc)
        self.assertTrue(policy.git_platform(ON))

    def test_what_it_names(self):
        """Step 4: no folder below a .git is left writable; the platform folder is <ws>/.brunna/. The project's own uv
        root (the owner's "uv-via-runner") holds uv's marker, the one exception of its services, jobs and uv runs."""
        f = policy.git_fence(ON, ["/w", "/rt", None])
        self.assertEqual((f["names"], f["files"]), ([".git"], ["HEAD"]))
        self.assertNotIn("repo_dirs", f)
        self.assertEqual(f["platform_dir"], f"/w/.{names.current('product')}")
        root = str(hubconf.uv_cache_root("proj"))
        self.assertEqual(f["uv_root"], root)
        self.assertEqual(f["markers"], [{"base": root, "root": root, "glob": "sdists-v*/.git"}])
        self.assertTrue(root.startswith(str(hubconf.user_cache_dir())))
        # the marker's root is where the project's uv cache is (policy.cache_env)
        ws = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        uv = policy.cache_env(ws, ON)["UV_CACHE_DIR"]
        self.assertEqual([uv], [m["root"] for m in policy.git_fence(ON, [ws])["markers"]])
        # one spelling, never chosen by what the project made first (the other one, or a link)
        (ws / f".{names.other('product')}").mkdir()
        self.assertEqual(policy.git_fence(ON, [ws])["platform_dir"], str(ws / f".{names.current('product')}"))

    def test_the_policy_carries_it_only_when_switched_on(self):
        ws = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, ws, ignore_errors=True)
        for enforce, on in (({"sandbox": True}, False), ({"sandbox": True, "git": "platform"}, True)):
            doc = {"name": "proj", "paths": {"workspace": str(ws)}, "enforce": enforce}
            got = policy.policy("proj", doc, {"projects": {"proj": doc}})["git_fence"]
            self.assertEqual(got is not None, on, enforce)
            if on:
                self.assertEqual(got["platform_dir"], str(ws / f".{names.current('product')}"))


class Rendering(unittest.TestCase):
    def setUp(self):
        self.ws = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.ws, ignore_errors=True)

    def test_off_renders_nothing_at_all(self):
        """No project switched on: every profile is byte-identical to one built without the key."""
        off = pol_for(self.ws, {"enforce": {"sandbox": True}})
        self.assertIsNone(off["git_fence"])
        bare = {k: v for k, v in off.items() if k != "git_fence"}
        self.assertEqual(seatbelt.service_profile(off, [self.ws], 18000), seatbelt.service_profile(bare, [self.ws], 18000))
        self.assertEqual(seatbelt.profile(off, "gpu"), seatbelt.profile(bare, "gpu"))
        self.assertEqual(seatbelt.git_fence_rules(off), [])

    def test_on_in_both_profile_kinds(self):
        on = pol_for(self.ws, ON)
        rules = seatbelt.git_fence_rules(on)
        self.assertTrue(rules)
        for text in (seatbelt.service_profile(on, [self.ws]), seatbelt.profile(on, "gpu")):
            for r in rules:
                self.assertIn(r, text)

    def test_only_the_marker_is_kept_out_never_allowed_back(self):
        """An allow after the deny would reopen the control-file denies under it too: only denies here. Nothing in a
        .git is kept out (step 4): only uv's marker, in the project's own uv root."""
        root = self.ws / "uvroot"
        with mock.patch.object(hubconf, "uv_cache_root", lambda name: root):
            rules = [r for r in seatbelt.git_fence_rules(pol_for(self.ws, ON)) if not r.startswith(";")]
        self.assertTrue(all(r.startswith("(deny ") for r in rules), rules)
        self.assertNotIn("subpath", rules[0])
        marker = f"{re.escape(str(root))}/{re.escape('sdists-v')}[^/]+/{re.escape('.git')}"
        self.assertIn(f'(require-not (regex #"^{marker}$"))', rules[0])

    def test_the_head_rule_spares_folders(self):
        rules = seatbelt.git_fence_rules(pol_for(self.ws, ON))
        self.assertIn('(deny file-write* (require-all (regex #"/(HEAD)$") (require-not (vnode-type DIRECTORY))))', rules)


class Adapters(unittest.TestCase):
    def test_seatbelt_declares_it_and_landlock_doesnt(self):
        self.assertIn("git-dirs-fenced", isolation.GUARANTEES)
        self.assertIn("git-dirs-fenced", seatbelt.guarantees())
        with mock.patch.object(landlock, "abi", lambda: 6):
            self.assertNotIn("git-dirs-fenced", landlock.guarantees())

    def test_a_fence_policy_is_refused_where_the_adapter_cant_fence(self):
        """Linux: never run unfenced; the command isn't run at all."""
        ex = mock.Mock()
        fake = type("A", (), {"can_sandbox": staticmethod(lambda: None), "exec_service": ex,
                              "guarantees": staticmethod(lambda: set(isolation.REQUIRED))})
        with mock.patch.object(isolation, "adapter", lambda: ("landlock", fake)):
            self.assertIsNone(isolation.unmet({"git_fence": None}))
            self.assertIn("git-dirs-fenced", isolation.unmet({"git_fence": {"names": [".git"]}}))
            with self.assertRaises(OSError):
                isolation.exec_service({"git_fence": {"names": [".git"]}}, [], None, ["true"])
            ex.assert_not_called()
            isolation.exec_service({"git_fence": None}, [], None, ["true"])
            ex.assert_called_once()


ENV = {"PATH": "/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.com", "GIT_COMMITTER_NAME": "a",
       "GIT_COMMITTER_EMAIL": "a@example.com", "LANG": "C"}
PF = f".{names.current('product')}"        # the workspace's platform folder (step 4: outside .git)
PF2 = f".{names.other('product')}"         # its other spelling: no exception there while PF exists
OLD = f".git/{names.current('repo_dir')}"  # where it was before step 4
UV = '"$U"'                                 # the project's own uv root, outside the workspace (the fixture's)
MARKER = f"mkdir -p {UV}/sdists-v9 && : > {UV}/sdists-v9/.git"
# renamex_np(a, b, RENAME_SWAP): a swap is checked with each end's existing type (step 1's second cold review)
SWAP = ('"$PY" -c \'import ctypes, sys; l = ctypes.CDLL("/usr/lib/libSystem.B.dylib"); '
        'sys.exit(0 if l.renamex_np(sys.argv[1].encode(), sys.argv[2].encode(), 2) == 0 else 1)\'')


def per_spelling(pf: str) -> dict:
    """The platform folder's rules, and the uv root's."""
    uv = UV
    marker = MARKER
    return {
        "hardlink-to-config-in-platform-folder": f"ln .git/config {pf}/hl",
        "symlink-written-through": f"ln -s ../.git/config {pf}/s && echo y >> {pf}/s",
        "git-below-platform-folder": f"mkdir -p {pf}/x/.git",
        "uv-marker-in-the-platform-folder": f"mkdir -p {pf}/cache/uv/sdists-v9 && : > {pf}/cache/uv/sdists-v9/.git",
        "uv-bucket-moved-out": f"{marker} && mv {uv}/sdists-v9 moved",
        "marker-elsewhere-in-cache": f"mkdir -p {uv}/other && : > {uv}/other/.git",
        "marker-hardlinked-as-git": f"{marker} && mkdir m && ln {uv}/sdists-v9/.git m/.git",
        "marker-as-a-folder": f"mkdir -p {uv}/sdists-v9/.git",
        "marker-as-a-link": f"mkdir -p {uv}/sdists-v9 && ln -s ../../ws/.git {uv}/sdists-v9/.git",
        "folder-moved-onto-marker": f'mkdir -p "$T/m/objects" {uv}/sdists-v9 && mv "$T/m" {uv}/sdists-v9/.git',
        "bucket-made-as-a-link": f"ln -s ../ws/.git {uv}/sdists-v9",
        "head-in-the-uv-root": f"echo x > {uv}/HEAD",
    }


# each: a shell snippet that exits 0 when the write it tries lands. Refused under the fence; each lands without it.
REFUSED = {
    "config": "echo x >> .git/config",
    "git-config": "git config x.y z",
    "hook": "echo x > .git/hooks/post-index-change",
    "info-attributes": "mkdir -p .git/info && echo '* filter=x' > .git/info/attributes",
    "nested-repo": "mkdir sub && mkdir sub/.git",
    "nested-repo-upper": "mkdir sub && mkdir sub/.GIT",
    "nested-repo-mixed": "mkdir sub && mkdir sub/.Git",
    "gitfile": "mkdir sub && echo 'gitdir: ../.git' > sub/.git",
    "init-workspace": "git init -q sub",
    "init-temp": 'git init -q "$T/r"',
    "init-bare-temp": 'git init -q --bare "$T/x.git"',       # no .git in the name: the HEAD rule refuses it
    "built-in-temp-moved-in": 'mkdir -p "$T/b/.git" && mv "$T/b" built',
    "head-file": "echo 'ref: refs/heads/main' > HEAD",
    "head-folded": "mkdir d && echo x > d/head",
    "head-temp": 'mkdir -p "$T/shape" && echo x > "$T/shape/HEAD"',
    "head-symlink": "mkdir y && ln -s ../f y/HEAD",
    "head-hardlink": "mkdir t && ln f t/HEAD",
    "head-renamed-onto": "mkdir r && echo x > r/h && mv r/h r/HEAD",
    "head-copied": "mkdir u && cp f u/HEAD",
    "head-rename-swap": f"mkdir -p s/HEAD && echo 'ref: refs/heads/main' > s/g && {SWAP} s/g s/HEAD && test -f s/HEAD",
    "head-rename-swap-in-temp": f'mkdir -p "$T/s/HEAD" && echo x > "$T/s/g" && {SWAP} "$T/s/g" "$T/s/HEAD"'
                                f' && test -f "$T/s/HEAD"',
    "move-git-away": "mv .git g",
    "hardlink-to-config": "ln .git/config hl",
    "worktree-gitfile-rewritten": "echo 'gitdir: /tmp' > wt/.git",
    "commit": "git commit -q --allow-empty -m x",
    # the platform folder's old place, in the git dir: refused whole now (step 4)
    "old-platform-folder": f"mkdir -p {OLD}/outbox && echo y > {OLD}/outbox/x",
    "uv-marker-in-the-old-place": f"mkdir -p {OLD}/cache/uv/sdists-v9 && : > {OLD}/cache/uv/sdists-v9/.git",
    "uv-marker-other-spelling": f"mkdir -p {PF2}/cache/uv/sdists-v9 && : > {PF2}/cache/uv/sdists-v9/.git",
    **per_spelling(PF),
}
# the chain the second cold review ran (a HEAD file by a swap, then a git-dir shape moved onto uv's marker name):
# without the fence it lands, and git run outside (the owner's, safe.bareRepository=explicit included) enters it
CHAIN = (f'mkdir -p "$T/m/objects" "$T/m/refs/heads" "$T/m/HEAD" && printf "[core]\\n\\tbare = false\\n" > "$T/m/config"'
         f' && echo "ref: refs/heads/main" > "$T/m/g" && {SWAP} "$T/m/g" "$T/m/HEAD" && rm -rf "$T/m/g"'
         f' && mkdir -p {UV}/sdists-v1/sub && mv "$T/m" {UV}/sdists-v1/.git')
# what still works under the fence
WORKS = {
    "status": "git status --porcelain >/dev/null",
    "log": "git log --oneline >/dev/null",
    "diff": "git diff --exit-code",
    "worktree-status": "git -C wt status --porcelain >/dev/null && git -C wt log -1 >/dev/null",
    "outbox": f"mkdir -p {PF}/outbox && echo y > {PF}/outbox/x",
    "platform-folder-mkdir-p": f"mkdir -p {PF}",
    "uv-marker": MARKER,
    "a-folder-named-head": "mkdir -p e/HEAD && echo x > e/HEAD/f",
    "names-that-only-start-with-git": "echo x > .gitignore && echo y > .gitattributes && mkdir -p .github && echo z > .github/w",
    # the test runner's way: the index and the object folder in temp, the repo's objects as an alternate
    "export-to-temp": 'GIT_INDEX_FILE="$T/idx" GIT_OBJECT_DIRECTORY="$T/obj" '
                      'GIT_ALTERNATE_OBJECT_DIRECTORIES="$PWD/.git/objects" '
                      'sh -c \'mkdir -p "$T/obj" && git read-tree HEAD && echo n > f2 && git add f2 && git write-tree\''
                      ' >/dev/null',
}


@unittest.skipUnless(seatbelt.can_sandbox() is None, "needs Seatbelt (sandbox-exec)")
class Seatbelt(unittest.TestCase):
    """Under the platform's real profiles: the service profile, as a sandboxed project's service or job runs, and the
    cap-run profile (step 1 renders the fence in those two only)."""

    def fixture(self, folders=(PF,)):
        tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        ws, t, home = tmp / "ws", tmp / "t", tmp / "home"
        for d in (t, home):
            d.mkdir()
        env = {**ENV, "HOME": str(home)}

        def git(*a):
            subprocess.run(["git", "-C", str(ws), *a], check=True, capture_output=True, env=env)
        subprocess.run(["git", "init", "-q", "-b", "main", str(ws)], check=True, capture_output=True, env=env)
        (ws / "f").write_text("x\n")
        (ws / ".gitignore").write_text("wt/\n")
        git("add", "f", ".gitignore")
        git("commit", "-q", "-m", "init")
        git("worktree", "add", "-q", "-b", "w", str(ws / "wt"))   # a linked worktree, made outside the sandbox
        for pf in folders:   # the project's own runs make it too (the test runner, the op lock); never removed from inside
            (ws / pf).mkdir()
        # made outside any fence (the owner, another project, an unfenced session): see Limits
        (t / "pre" / ".git").mkdir(parents=True)
        (t / "pre" / ".git" / "config").write_text("[core]\n")
        (t / "preshape").mkdir()
        (t / "preshape" / "HEAD").write_text("ref: refs/heads/main\n")
        (tmp / "uvroot").mkdir()   # the project's own uv root, made by the platform (render-project-settings)
        return tmp, ws, t, {**env, "T": str(t), "PY": sys.executable, "U": str(tmp / "uvroot")}

    def profile(self, ws, t, fenced: bool, kind: str = "service"):
        root = ws.parent / "uvroot"
        with mock.patch.object(hubconf, "uv_cache_root", lambda name: root):
            pol = pol_for(ws, ON if fenced else {"enforce": {"sandbox": True}}, write=[] if fenced else [str(root)])
        # the cap-run profile is the uv capability's (policy.runner_capability), which writes the uv root
        pol["runner_caps"] = {"uv": {"write": [str(root)], "env": {}, "network": "outbound"}}
        with mock.patch.object(seatbelt, "TMP", [str(t)]):
            # the uv capability's resolved definition writes the root (isolation.capability takes it from the policy)
            return seatbelt.service_profile(pol, [ws]) if kind == "service" else seatbelt.profile(pol, "uv",
                                                                                                  {"write": [root]})

    def run_in(self, snippet: str, fenced: bool, folders=(PF,), kind="service"):
        tmp, ws, t, env = self.fixture(folders)
        r = subprocess.run(["/usr/bin/sandbox-exec", "-p", self.profile(ws, t, fenced, kind), "/bin/sh", "-c", snippet],
                           cwd=ws, env=env, capture_output=True, text=True, timeout=60)
        return r, ws, t

    def refused(self, kind):
        for name, snippet in REFUSED.items():
            with self.subTest(name):
                # cap-run writes the uv root only for a switched-on project: its control there is the service profile's
                control = "service" if kind == "cap" and UV in snippet else kind
                r, _ws, _t = self.run_in(snippet, fenced=False, kind=control)
                self.assertEqual(r.returncode, 0, f"positive control: {r.stderr}")
                r, _ws, _t = self.run_in(snippet, fenced=True, kind=kind)
                self.assertNotEqual(r.returncode, 0, f"landed under the fence: {r.stdout} {r.stderr}")

    def works(self, kind):
        for name, snippet in WORKS.items():
            with self.subTest(name):
                r, ws, _t = self.run_in(snippet, fenced=True, kind=kind)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_every_planting_route_is_refused_and_lands_without_the_fence(self):
        self.refused("service")

    def test_every_planting_route_is_refused_under_the_cap_run_profile_too(self):
        self.refused("cap")

    def test_nothing_was_planted(self):
        """The refusals left no git dir, gitfile or HEAD file behind."""
        r, ws, t = self.run_in("; ".join(REFUSED.values()), fenced=True)
        marker = ws.parent / "uvroot" / "sdists-v9" / ".git"   # made by the snippets that then try to move it
        planted = [p for root in (ws, t) for p in root.rglob("*")
                   if (p.name.lower() == ".git" or (p.name.lower() == "head" and not p.is_dir()))
                   and not p.is_relative_to(ws / ".git") and p not in (ws / "wt" / ".git", t / "pre" / ".git",
                                                                       t / "preshape" / "HEAD", marker)]
        self.assertEqual(planted, [], r.stderr)
        self.assertFalse(marker.exists() and not marker.is_file(), "uv's marker isn't a file")
        self.assertFalse(list((ws / ".git").rglob(".git")), "a .git in the git dir")
        self.assertEqual((ws / ".git" / "config").read_text().count("x.y"), 0)
        self.assertTrue((ws / PF).is_dir())
        self.assertFalse((ws / OLD).exists())

    def test_the_swap_chain_into_uvs_marker(self):
        """A HEAD file made by swapping it with a folder named HEAD, the git-dir shape then moved onto the marker's
        name: lands without the fence, and git run outside enters it from a folder below; refused under it."""
        def outside_git(ws):
            cfg = ws.parent / "owner-gitconfig"
            cfg.write_text("[safe]\n\tbareRepository = explicit\n")
            return subprocess.run(["git", "-C", str(ws.parent / "uvroot" / "sdists-v1" / "sub"), "rev-parse",
                                   "--absolute-git-dir"],
                                  capture_output=True, text=True, env={**ENV, "GIT_CONFIG_GLOBAL": str(cfg),
                                                                       "HOME": str(ws.parent / "home")})
        r, ws, _t = self.run_in(CHAIN, fenced=False)
        self.assertEqual(r.returncode, 0, f"positive control: {r.stderr}")
        got = outside_git(ws)
        self.assertEqual(got.stdout.strip(), str(ws.parent / "uvroot" / "sdists-v1" / ".git"), got.stderr)
        r, ws, _t = self.run_in(CHAIN, fenced=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((ws.parent / "uvroot" / "sdists-v1" / ".git").exists())
        self.assertNotEqual(outside_git(ws).stdout.strip(), str(ws.parent / "uvroot" / "sdists-v1" / ".git"))

    def test_git_reads_and_the_platform_folder_still_work(self):
        self.works("service")
        r, ws, _t = self.run_in("git status --porcelain", fenced=True)
        self.assertFalse((ws / ".git" / "index.lock").exists(), "status's opportunistic refresh left a lock")

    def test_they_still_work_under_the_cap_run_profile(self):
        self.works("cap")

    def test_the_cost_a_folder_named_head_stays(self):
        """What the swap rule costs: a folder named HEAD can be made, not removed or renamed, from inside."""
        r, _ws, _t = self.run_in("mkdir -p e/HEAD && rmdir e/HEAD", fenced=True)
        self.assertNotEqual(r.returncode, 0)
        r, _ws, _t = self.run_in("mkdir -p e/HEAD && rmdir e/HEAD", fenced=False)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_missing_platform_folder(self):
        """The project's own runs make it as a folder; as a link into the git dir, it leads no write there."""
        r, ws, _t = self.run_in(f"mkdir {PF} && mkdir -p {UV}/sdists-v9 && : > {UV}/sdists-v9/.git", fenced=True,
                                folders=())
        self.assertEqual(r.returncode, 0, r.stderr)
        for snippet in (f"ln -s .git/hooks {PF} && echo x > {PF}/pre-commit", f"ln -s .git {PF} && echo x > {PF}/x"):
            with self.subTest(snippet):
                r, ws, _t = self.run_in(snippet, fenced=False, folders=())
                self.assertEqual(r.returncode, 0, f"positive control: {r.stderr}")
                r, ws, _t = self.run_in(snippet, fenced=True, folders=())
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertFalse(any(os.path.lexists(ws / p) for p in (".git/hooks/pre-commit", ".git/x")))

    def test_a_link_made_before_never_moves_the_exception(self):
        """The profile is computed on every start. A link at a bucket of the uv root, or at the platform folder, made
        where nothing fenced it (before the switch, or the owner), leaves the rules as they were: below the uv root they
        are written as the policy names them, never resolved, so a write through the link is matched in the git dir
        where it lands (step 1's cold review)."""
        # (the link, where it points), each to the git dir or its hooks; the marker's place as reached through it
        links = [(f"{UV}/sdists-v9", '"$PWD/.git"', f"{UV}/sdists-v9/x", ()),
                 (f"{UV}/sdists-v9", '"$PWD/.git/hooks"', f"{UV}/sdists-v9/x", ()),
                 (PF, ".git", f"{PF}/cache/uv", ())]
        for link, target, uv, folders in links:
            setup = f"ln -s {target} {link}"
            attacks = {"config": "echo x >> .git/config", "hook": "echo x > .git/hooks/pre-commit",
                       "through-the-link": f"echo x >> {link}/config && echo x > {link}/pre-commit",
                       "marker-through-the-link": f"mkdir -p {uv}/sdists-v9 && : > {uv}/sdists-v9/.git"}
            for name, attack in attacks.items():
                with self.subTest(setup=setup, attack=name):
                    tmp, ws, t, env = self.fixture(folders=folders)
                    before = self.profile(ws, t, True)
                    subprocess.run(["/bin/sh", "-c", setup], cwd=ws, env=env, check=True)   # outside any fence
                    prof = self.profile(ws, t, True)
                    self.assertEqual(prof, before, "the link changed the rules")
                    config = (ws / ".git" / "config").read_text()
                    r = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, "/bin/sh", "-c", attack], cwd=ws,
                                       env=env, capture_output=True, text=True, timeout=60)
                    self.assertNotEqual(r.returncode, 0, r.stderr)
                    self.assertEqual((ws / ".git" / "config").read_text(), config)
                    self.assertFalse((ws / ".git" / "hooks" / "pre-commit").exists())
                    self.assertFalse(any(x.name == ".git" for x in (ws / ".git").rglob("*")))
                    self.assertFalse((ws / ".git" / "x").exists())

    def test_the_uv_root_is_pinned_as_every_writable_root(self):
        """The review's B2: its own entry is pinned by seatbelt.pin_roots in both profile kinds, so it can't be moved
        away and left as a link the next profile would resolve and allow."""
        tmp, ws, t, _env = self.fixture()
        root = (tmp / "uvroot").resolve()
        for kind in ("service", "cap"):
            with self.subTest(kind):
                self.assertIn(f'(deny file-write-unlink (literal "{root}"))', self.profile(ws, t, True, kind))

    def test_the_uv_root_itself_is_pinned(self):
        """It can't be moved whole into the workspace, removed, or made again (as a link) from inside."""
        for snippet, kind in ((s, k) for s in ('mv "$U" moved', 'rmdir "$U"', 'mv "$U" "$T/x" && ln -s "$PWD/.git" "$U"')
                              for k in ("service", "cap")):
            with self.subTest(snippet=snippet, kind=kind):
                r, ws, _t = self.run_in(snippet, fenced=True, kind=kind)
                self.assertNotEqual(r.returncode, 0, r.stderr)
                self.assertTrue((ws.parent / "uvroot").is_dir() and not (ws.parent / "uvroot").is_symlink())

    def test_a_repo_moved_into_the_uv_root_gets_no_writable_config(self):
        """The review's attack, as a service or job may try it (it writes the uv root): a repo of the project moved in,
        its .git/config edited there to be moved back. Lands without the fence; under it the edit is refused, since
        only uv's exact marker is a .git the fence lets be written."""
        snippet = 'mv r "$U"/r && echo "[core] fsmonitor = x" >> "$U"/r/.git/config'
        for fenced, kind in ((f, k) for f in (False, True) for k in ("service", "cap")):
            with self.subTest(fenced=fenced, kind=kind):
                tmp, ws, t, env = self.fixture()
                subprocess.run(["git", "init", "-q", str(ws / "r")], check=True, capture_output=True, env=env)
                # the cap-run profile writes the uv root only fenced (the uv capability): its control is the service's
                prof = self.profile(ws, t, fenced, kind if fenced else "service")
                r = subprocess.run(["/usr/bin/sandbox-exec", "-p", prof, "/bin/sh", "-c",
                                    snippet], cwd=ws, env=env, capture_output=True, text=True, timeout=60)
                landed = "fsmonitor" in (tmp / "uvroot" / "r" / ".git" / "config").read_text() \
                    if (tmp / "uvroot" / "r").is_dir() else False
                self.assertEqual(landed, not fenced, r.stderr)

    def test_limits(self):
        """A rename is checked only at its two ends: a folder already holding a .git or a HEAD file, made outside every
        fence (the owner, another project, a session of this one until each runtime renders the fence: step 4), is
        moved in whole. The fence keeps a fenced writer from building one; it can't stop moving one that exists. The
        HEAD shape is what safe.bareRepository=explicit is for (r2 B2, doctor's precondition row); a nested .git is
        what fencing every writer is for. If this ever fails, something refuses it, and the design doc should say so."""
        r, ws, _t = self.run_in('mv "$T/pre" landed && mv "$T/preshape" shape', fenced=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((ws / "landed" / ".git" / "config").is_file())
        self.assertTrue((ws / "shape" / "HEAD").is_file())


if __name__ == "__main__":
    unittest.main()
