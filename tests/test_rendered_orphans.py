"""render-project-settings: what it kept for a project that is no longer registered and whose workspace is gone is
removed; one whose workspace is still there keeps everything (its folder may still hold the platform's settings).

    bin/py -m unittest tests.test_rendered_orphans
"""
import contextlib
import io
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from test_settings_kept import Base  # noqa: E402


class Orphans(Base):
    def leave(self, name: str, ws: pathlib.Path) -> list[pathlib.Path]:
        """What the platform keeps of a project, as a run of it would have left it."""
        r, w = self.m.RENDERED, {"workspace": str(ws)}
        files = [r / f"{name}.json", r / "known" / f"{name}.json", r / "renders" / f"{name}.json",
                 r / "coming" / f"{name}.json", r / "saved" / name / "before.json",
                 r / "sessions" / f"{name}.codex.json", r / "sessions" / f"{name}.codex" / "abc.txt"]
        for f in files:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps(w))
        return files

    def prune(self) -> str:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.m.prune_orphans(self.index)
        return out.getvalue()

    def test_a_gone_project_with_its_folder_gone_leaves_nothing(self):
        self.on()
        files = self.leave("gone", self.tmp / "ws" / "gone")
        out = self.prune()
        self.assertFalse([f for f in files if f.exists()], out)
        for d in ("saved/gone", "sessions/gone.codex"):
            self.assertFalse((self.m.RENDERED / d).exists(), d)
        self.assertIn("gone", out)

    def test_a_registered_project_keeps_its_records(self):
        self.on()
        kept = sorted(p for p in self.m.RENDERED.rglob("*") if p.is_file())
        self.assertTrue(kept)
        self.prune()
        self.assertEqual(sorted(p for p in self.m.RENDERED.rglob("*") if p.is_file()), kept)

    def test_one_whose_folder_is_still_there_keeps_everything(self):
        ws = self.tmp / "ws" / "left"
        ws.mkdir(parents=True)
        files = self.leave("left", ws)
        self.prune()
        self.assertEqual([f for f in files if f.exists()], files)

    def test_one_with_no_workspace_on_record_is_left(self):
        f = self.m.RENDERED / "saved" / "odd.earlier-1234" / "note.json"
        f.parent.mkdir(parents=True)
        f.write_text("{}")
        self.prune()
        self.assertTrue(f.exists())

    def test_a_name_with_dots_is_read_whole(self):
        files = self.leave("a.b", self.tmp / "ws" / "a.b")
        self.index["projects"]["a"] = {"name": "a", "paths": {"workspace": str(self.tmp / "ws" / "a")}}
        self.prune()
        self.assertFalse([f for f in files if f.exists()])


if __name__ == "__main__":
    unittest.main()
