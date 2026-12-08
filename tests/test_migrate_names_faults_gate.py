"""brunna migrate-names killed at a few fixed points that cover its windows, in the gate (the sweep over every point is
tests/test_migrate_names_faults.py, slow): inside the user-settings child between Codex's hooks.json and its
config.toml, between the MCP server's registration under the new name and the old one's removal, at the owner's file's
write, at the project's tool file's write, and at a link re-pointed in the render. Each is resumed with the owner's edits
between and then rolled back (the chain), and rolled back straight from the crash.

    bin/py -m unittest tests.test_migrate_names_faults_gate
"""
from __future__ import annotations

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_migrate_names_faults as tf  # noqa: E402

NEW = tf.NEW

# each a point of the counted run, by what it is (the first one matching), plus an offset
WINDOWS = [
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


if __name__ == "__main__":
    unittest.main()
