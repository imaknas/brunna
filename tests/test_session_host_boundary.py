"""A session host's syntax lives only in its adapter (docs/design/session-hosts.md, "The extension point"): its
command, its environment variables and its socket appear in bin/session_host_<name>.py and
bin/conformance_session_host_<name>.py, never elsewhere in the platform's code. Mentions in words stay (the panel in
integrations/, docs, help texts that name the app): what is checked is a use of the host, not its name.

    bin/py -m unittest tests.test_session_host_boundary
"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCOPE = ("bin", "modules", "contracts")

# per host: its command run (as a list item, or a command line naming one of its subcommands), its environment
# variables, its socket. A host added later adds its row here with its adapter
HOSTS = {
    "herdr": [
        re.compile(r"""["']herdr["']"""),
        re.compile(r"\bherdr\s+(?:agent|pane|tab|workspace|session|server|api|integration|worktree|notification|plugin)\b"),
        re.compile(r"\bHERDR_[A-Z_]+"),
        re.compile(r"herdr\.sock\b"),
    ],
}


def adapter_files() -> set[str]:
    """Only real adapters (session_host_ports.adapters: NAME matches) and their checks are exempt: a helper module beside
    them is scanned like any other."""
    import sys
    sys.path.insert(0, str(ROOT / "bin"))
    import session_host_ports
    names = session_host_ports.adapters(listed_only=False)
    return {f"bin/session_host_{n}.py" for n in names} | {f"bin/conformance_session_host_{n}.py" for n in names}


def scanned() -> list[pathlib.Path]:
    out, exempt = [], adapter_files()
    for d in SCOPE:
        for f in sorted((ROOT / d).rglob("*")):
            rel = str(f.relative_to(ROOT))
            if not f.is_file() or "__pycache__" in f.parts or rel in exempt:
                continue
            out.append(f)
    return out


class SessionHostBoundary(unittest.TestCase):
    def test_no_host_syntax_outside_its_adapter(self):
        found = []
        for f in scanned():
            try:
                lines = f.read_text().splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for i, line in enumerate(lines, 1):
                for host, pats in HOSTS.items():
                    if any(p.search(line) for p in pats):
                        found.append(f"{f.relative_to(ROOT)}:{i}: {host}: {line.strip()[:100]}")
        self.assertEqual(found, [], "a session host's command, variables or socket belong in its adapter")

    def test_the_patterns_catch_uses_and_pass_mentions(self):
        pats = HOSTS["herdr"]
        for bad in ['subprocess.run(["herdr", "agent", "list"])', "out = sh('herdr pane process-info')",
                    'os.environ["HERDR_ENV"]', 'sock = home / "herdr.sock"']:
            self.assertTrue(any(p.search(bad) for p in pats), bad)
        for ok in ["the herdr mod in integrations/herdr/", "Paseo, Orca or herdr make elsewhere",
                   "the same one the herdr panel gives it", "session_host_herdr.panes()"]:
            self.assertFalse(any(p.search(ok) for p in pats), ok)

    def test_it_scans_the_platforms_code(self):
        names = {str(f.relative_to(ROOT)) for f in scanned()}
        self.assertIn("bin/session_host_ports.py", names, "the port itself is neutral")
        self.assertIn("bin/glance.py", names)
        self.assertNotIn("bin/session_host_fake.py", names)


if __name__ == "__main__":
    unittest.main()
