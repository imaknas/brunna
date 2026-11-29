#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""`brunna rules [<topic>]`: a procedure of the platform's rules for a project's agents, printed when an agent needs it
(docs/design/rules-on-demand.md). With no topic, the topics and when to read each; with one, its text filled (owner,
content language). Only the platform's templates (templates/rules/topics/, templates/rules/): nothing a project or a
letter writes reaches it, so a session runs it anywhere, sandboxed or not (policy.SESSION_SUBCOMMANDS). The MCP server's
`rules` tool answers the same (prompts.topics / prompts.topic).

    rules.py                 the list
    rules.py <topic>         one topic; exit 2 when there is no such topic
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402
import names  # noqa: E402
import prompts  # noqa: E402

_ = i18n.domain(__file__)


def rows() -> str:
    """The topics, one line each: its name and when to read it (the MCP server's rules tool lists the same)."""
    topics = prompts.topics()
    width = max(map(len, topics), default=0)
    return "\n".join(f"  {n:<{width}}  {prompts.fill(about)}" for n, about in topics.items())


def listing() -> str:
    head = _("Procedures of this project's rules: `{cli} rules <topic>` prints one. Read it at the moment its line says, "
             "and again after the context is compacted.", cli=names.current("cli"))
    return head + "\n" + rows()


def main(argv: list[str]) -> int:
    if not argv:
        print(listing())
        return 0
    if len(argv) > 1 or argv[0].startswith("-"):
        print(_("usage: {cli} rules [<topic>]", cli=names.current("cli")), file=sys.stderr)
        return 2
    text = prompts.topic(argv[0])
    if text is None:
        print(_("no such topic: {name}; `{cli} rules` lists them", name=argv[0][:80], cli=names.current("cli")),
              file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
