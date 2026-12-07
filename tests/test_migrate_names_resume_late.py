"""brunna migrate-names interrupted at the late steps and gone on with --resume (docs/design/rename-migrate.md, "Release").

    bin/py -m unittest tests.test_migrate_names_resume_late
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_migrate_names_e2e as e2e  # noqa: E402


class ResumeLate(e2e.Resume, e2e.Base):
    points = e2e.LATE


if __name__ == "__main__":
    unittest.main()
