"""The platform's rules block for a project's agents (prompts.agent_rules), pinned byte for byte: where each part of it
lives may change (docs/design/rules-on-demand.md: the template's sections become topic files), what an agent reads may
not, unless the golden is written again on purpose.

    bin/py -m unittest tests.test_agent_rules_golden
    bin/py tests/test_agent_rules_golden.py --write     # after a change to what the rules say
"""
import pathlib
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bin"))
import hubconf  # noqa: E402
import prompts  # noqa: E402

GOLDEN = ROOT / "tests" / "fixtures" / "agent-rules"
# the people pinned, so the golden is the same on any machine; every optional rule listed, in a fixed order
NAMES = {"owner_tag": "Alex", "owner_alias": "alex", "assistant_name": "Assistant"}
RULES = ["engineering", "multi-agent-review", "conventional-commits", "idea-sandbox"]


def rendered(lang: str) -> str:
    with mock.patch.multiple(hubconf, **{k: (lambda v=v: v) for k, v in NAMES.items()}):
        text, missing = prompts.agent_rules(RULES, lang=lang)
    assert missing == [], missing
    return text


class Golden(unittest.TestCase):
    def test_the_block_is_unchanged(self):
        for lang in prompts.LANGUAGE_NAMES:
            with self.subTest(lang=lang):
                self.assertEqual(rendered(lang), (GOLDEN / f"{lang}.md").read_text(),
                                 "the rules block changed: if on purpose, write the golden again (--write)")


if __name__ == "__main__":
    if "--write" in sys.argv:
        GOLDEN.mkdir(parents=True, exist_ok=True)
        for lang in prompts.LANGUAGE_NAMES:
            (GOLDEN / f"{lang}.md").write_text(rendered(lang))
            print(GOLDEN / f"{lang}.md")
    else:
        unittest.main()
