"""The system's temp folder is no place for what the platform runs, loads or trusts as the user: a whole-repo rule,
read from every file under bin/ in a second, so it runs in the `static` tier at every commit
(docs/design/merge-throughput.md step 1; moved out of test_agent_folder_git, where it ran only in the full suite).

    bin/py -m unittest tests.test_system_temp
"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class SystemTempIsNoPlaceForIt(unittest.TestCase):
    """The system's temp folder is every sandboxed project's to write. What the platform runs, loads or trusts as the user goes in
    hubconf.private_tmp; these are the uses left, each with its reason in docs/design/mailbox-session-first.md. A new one has to say why.
    A hint, not a proof: it reads lines, so a call split over lines or a path built elsewhere goes unseen."""
    LEFT = {"bin/gen-index-roster.sh", "bin/config-check", "bin/testguard.py", "bin/test-runner.py", "bin/sync-local-setup.sh", "bin/runtime_acp.py", "bin/seatbelt.py", "bin/landlock.py",
            "bin/cap-runner.py", "bin/linux-test", "bin/lint", "bin/conformance.py",
            # they name the temp area only to deny control names there, and a canary stages a tree there to prove it
            # (docs/design/runtime-codex.md, Step 4 r2, review A-B2); nothing of the platform's goes there
            "bin/runtime_claude.py", "bin/conformance_claude.py",
            # Codex's runs deny the temp roots to their tools and keep their own TMPDIR in the run's home; a profile
            # canary writes /tmp to prove it refused (runtime-codex.md, Step 1 r2, S2)
            "bin/runtime_codex.py", "bin/conformance_codex.py",
            # it only reads the temp area, to report folders shaped like a git dir there (git-config-fence.md r2 S1);
            # its own copies go in private_tmp
            "bin/git_fence.py",
            # brunna push names the temp areas only to refuse a local origin there (git-broker.md, "Owner-run push");
            # its own bundle goes in private_tmp
            "bin/git_remote.py",
            # a print's TMPDIR is its job's scratch folder in platform state, never a temp area (capabilities.md, "pdf"
            # r1); its download stages in private_tmp
            "bin/pdf_renderer.py",
            # it names TMPDIR only as an environment name a service's secret may not take (service-ecosystem.md,
            # step 1); it makes no temp folder
            "bin/service_manifest.py",
            # a confined run's command is told the TMPDIR its server was started with, which is the run's own, under private_tmp
            # (run-rule-tools.md, "Commands"); it makes no temp folder
            "bin/mcp_server.py",
            # an installed service's TMPDIR is its own cache/tmp, never a temp area (service-ecosystem.md, step 2a):
            # policy names it, sandboxed-run makes the folder
            "bin/policy.py", "bin/sandboxed-run",
            # service check's import try (service-ecosystem.md, step 10): two folders that hold nothing (empty, or one
            # fixed sentence), removed at once, and outside every instance folder, which an import refuses by design
            "bin/service-cmd.py",
            # the git broker's hook forwarder is compiled with clang's TMPDIR in its own build folder, made in
            # private_tmp (git-broker.md, step 3: xcrun's cache and clang's objects in the user's temp folder are a
            # project's to write)
            "bin/git_hooks.py",
            # a project's own git hook runs with its TMPDIR in the project's own <workspace>/.brunna/hook/, never a temp
            # area every sandboxed project writes (git-broker.md, step 3 slice 2's review)
            "bin/project-hook.py",
            # its probe mounts a fresh tmpfs over /tmp inside a mount namespace of its own child and tries the binds
            # there: nothing is written to the system's temp folder (capabilities.md, "12-04: the protected files on
            # Linux")
            "bin/landlock_mounts.py",
            # a project's test_setup command runs with the TMPDIR of its export's own run folder, under private_tmp
            # (delegated-branches.md, "The project's packages in an export"); it makes no temp folder
            "bin/delegate_setup.py",
            # a run's TMPDIR and its commands' are in their own run folder, under private_tmp (runtime-antigravity.md); the version
            # check's empty home is in the store's staging folder, and conformance only has a command write its own TMPDIR
            "bin/export_server.py", "bin/runtime_antigravity.py", "bin/conformance_antigravity.py"}
    USE = __import__("re").compile(r"tempfile[.](?:mkdtemp|TemporaryDirectory|NamedTemporaryFile|mkstemp|gettempdir|TemporaryFile)[(]"
                                   r"|[$][(]mktemp|[\"' ]/tmp[/\"' ]|/private/tmp|/var/folders|TMPDIR")
    MOVED = __import__("re").compile(r"dir=(?:hubconf[.])?(?:private_tmp[(][)]|STATE\b)")   # both denied to every sandbox

    def test_only_those_two_folders_count_as_moved(self):
        for line in ("tempfile.mkdtemp(dir=other)", "tempfile.mkdtemp(prefix='x', dir=hubconf.STATEFUL)", 'TMPDIR="$tmp" run'):
            self.assertTrue(self.USE.search(line) and not self.MOVED.search(line), line)
        for line in ("tempfile.mkdtemp(dir=hubconf.private_tmp())", "tempfile.mkdtemp(dir=hubconf.STATE)", "tempfile.mkdtemp(dir=private_tmp())"):
            self.assertTrue(self.MOVED.search(line), line)

    def test_no_new_one(self):
        found = set()
        for f in sorted((ROOT / "bin").rglob("*")):
            rel = str(f.relative_to(ROOT))
            if not f.is_file() or rel.startswith("bin/evals/") or "__pycache__" in rel:
                continue
            try:
                text = f.read_text()
            except UnicodeDecodeError:
                continue
            for line in text.splitlines():
                if self.USE.search(line) and not self.MOVED.search(line) and not line.lstrip().startswith("#"):
                    found.add(rel)
        self.assertEqual(sorted(found - self.LEFT), [])


if __name__ == "__main__":
    unittest.main()
