"""registry.refresh() as several processes run it at once (the scheduler's tick, render-services, every model call):
one refresh at a time under the registry's lock, each file written whole under a name of its own, a cache whose
content didn't change left as it is, and a refresh that can't take the lock publishes nothing and returns what is
published."""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
BIN = ROOT / "bin"

REFRESH = textwrap.dedent("""
    import json, sys
    sys.path.insert(0, sys.argv[1])
    import registry
    n = int(sys.argv[2])
    for _ in range(n):
        got = registry.refresh()
    print(json.dumps(sorted(got["projects"])))
""")

HOLD = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, sys.argv[1])
    import registry
    with registry.refresh_lock(exclusive=True) as held:
        print("held" if held else "not held", flush=True)
        time.sleep(float(sys.argv[2]))
""")


class Refresh(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.state = self.tmp / "state"
        self.cfg = self.tmp / "config"
        (self.cfg / "projects").mkdir(parents=True)
        (self.cfg / "hub.json").write_text(json.dumps({"v": 1, "registry_dir": "projects",
                                                       "owner": {"address": "owner", "tag": "owner"}}))
        for name in ("pa", "pb", "pc"):
            self.add(name)
        self.cache = self.state / "shared" / "registry"
        self.env = {**{k: v for k, v in os.environ.items()
                       if not k.startswith(("AGENT_HUB_", "BRUNNA_")) or k in ("AGENT_HUB_PYTHON", "BRUNNA_PYTHON")},
                    "HOME": str(self.tmp / "home"), "AGENT_HUB_CONFIG": str(self.cfg),
                    "AGENT_HUB_STATE": str(self.state), "AGENT_HUB_LANG_UI": "en"}

    def add(self, name):
        ws = self.tmp / "ws" / name
        ws.mkdir(parents=True)
        (self.cfg / "projects" / f"{name}.yaml").write_text(f"v: 1\nname: {name}\npaths:\n  workspace: {ws}\n")

    def start(self, script, *args):
        return subprocess.Popen([sys.executable, "-c", script, str(BIN), *map(str, args)], env=self.env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def refresh(self, n=1, script=REFRESH):
        p = self.start(script, n)
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out + err)
        return json.loads(out.splitlines()[-1]), err

    def test_many_at_once_never_leave_a_torn_index(self):
        self.refresh()
        procs = [self.start(REFRESH, 8) for _ in range(5)]
        self.addCleanup(lambda: [p.kill() for p in procs if p.poll() is None])
        seen = 0
        while any(p.poll() is None for p in procs):
            try:
                text = (self.cache / "index.json").read_text()
            except FileNotFoundError:   # never: it is replaced by a rename, not removed
                self.fail("index.json was missing while refreshes ran")
            self.assertEqual(sorted(json.loads(text)["projects"]), ["brunna", "pa", "pb", "pc"])
            seen += 1
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, out + err)
            self.assertEqual(json.loads(out.splitlines()[-1]), ["brunna", "pa", "pb", "pc"])
        self.assertGreater(seen, 0)
        left = sorted(p.name for p in self.cache.iterdir() if not p.name.endswith(".json"))
        self.assertEqual(left, [], "no temp file of any writer is left beside the index")

    def test_a_cache_whose_content_is_the_same_is_not_rewritten(self):
        self.refresh()
        before = (self.cache / "pa.json").stat()
        index_before = (self.cache / "index.json").stat()
        time.sleep(0.05)
        self.refresh()
        after = (self.cache / "pa.json").stat()
        self.assertEqual((before.st_ino, before.st_mtime_ns), (after.st_ino, after.st_mtime_ns))
        self.assertNotEqual(index_before.st_ino, (self.cache / "index.json").stat().st_ino, "the index is replaced whole")

    def test_the_old_shared_temp_name_goes(self):
        self.refresh()
        (self.cache / "index.json.tmp").write_text("{half")
        self.refresh()
        self.assertFalse((self.cache / "index.json.tmp").exists())

    def test_a_refresh_that_cant_take_the_lock_publishes_nothing(self):
        self.refresh()
        pub = (self.cache / "index.json").read_text()
        self.add("pd")   # a new entry the held-back refresh would publish
        holder = self.start(HOLD, 30)
        self.addCleanup(lambda: holder.poll() is None and holder.kill())
        self.addCleanup(lambda: holder.poll() is not None or holder.communicate())
        self.assertEqual(holder.stdout.readline().strip(), "held")
        got, err = self.refresh(script=REFRESH.replace("import registry", "import registry; registry.LOCK_WAIT_S = 0.3"))
        self.assertEqual(got, ["brunna", "pa", "pb", "pc"], "the published index, not its own")
        self.assertIn("refresh lock wasn't free", err)
        self.assertEqual((self.cache / "index.json").read_text(), pub)
        self.assertFalse((self.cache / "pd.json").exists())
        holder.kill()
        holder.communicate()
        got, _err = self.refresh()
        self.assertIn("pd", got)

    def test_the_lock_is_in_state_not_beside_the_index(self):
        # the cache folder is readable in every sandbox; a reader there could hold every refresh back
        self.refresh()
        self.assertTrue((self.state / "registry-refresh.lock").exists())
        self.assertFalse(any("lock" in p.name for p in self.cache.iterdir()))


if __name__ == "__main__":
    unittest.main()
