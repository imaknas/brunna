"""brunna migrate-names interrupted at the early steps and put back with --rollback (docs/design/rename-migrate.md, "Release").

    bin/py -m unittest tests.test_migrate_names_rollback
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import test_migrate_names_e2e as e2e  # noqa: E402


class RollbackEarly(e2e.Rollback, e2e.Base):
    points = e2e.EARLY


if __name__ == "__main__":
    unittest.main()
