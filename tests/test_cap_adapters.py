"""The capability runner's jobs under each OS's adapter (bin/cap-runner.py through bin/isolation.py;
docs/design/capabilities.md, "12-04: the runner on Linux").

Golden: what a capability job's Seatbelt profile is on macOS, for a fixed, fake policy (tests/git_broker_fixture.py),
pinned before the runner learned Linux: a change of it is a change of what runs on the owner's machine.
"""
import json
import os
import pathlib
import sys
import unittest

TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent / "bin"))
import git_broker_fixture as fx  # noqa: E402
import seatbelt  # noqa: E402

GOLDEN = TESTS / "fixtures" / "cap-profiles.json"


def renderings() -> dict[str, str]:
    with fx.fixed_machine():
        return {"gpu": seatbelt.profile(fx.fake_policy(), "gpu")}


class SeatbeltUnchanged(unittest.TestCase):
    def test_the_gpu_profile_is_as_it_was(self):
        if os.environ.get("REGEN_CAP_GOLDEN"):
            GOLDEN.write_text(json.dumps(renderings(), indent=1, ensure_ascii=False) + "\n")
        self.assertEqual(renderings(), json.loads(GOLDEN.read_text()))


if __name__ == "__main__":
    unittest.main()
