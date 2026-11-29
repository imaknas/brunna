#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The platform's templates for models and agents, filled in one place (docs/design/i18n.md, step 5): the judgment
points' prompts (templates/prompts/<name>.md), the agent rules every project's rules file carries
(templates/agent-instructions.md + templates/rules/<name>.md), the MCP server's instructions and the platform's other
prompt texts. The templates name no one.

    import prompts
    text = prompts.render("librarian-state", project=p, memory_section=m, ...)   # templates/prompts/<name>.md
    text = prompts.fill(template_text, project=p, ...)                           # any template text
    text, missing = prompts.agent_rules(["engineering"])                         # the rules file's managed block

A template's placeholders are `{{name}}` (single braces stay text: prompts carry JSON examples). fill() fills, besides
the values passed in:
  owner, owner_alias, assistant     the configured names: the owner's tag, the address agents mail the owner at
                                    (hubconf.owner_alias), the assistant's name; or the ones passed in (an eval pins
                                    them)
  content_language                  the language the model or agent writes in: {settings} language.content, or lang=
  todo_heading, tag_owner, tag_agent, tag_tbd, todo_none, key_marker, key_pattern
                                    the to-do block's tokens in the content language's set (contracts/state-todo.v2.md,
                                    bin/todo_tokens.py; every reader accepts both sets). key_marker is a line's marker
                                    with an example key, key_pattern the same with `<key>` in its place
A placeholder left unfilled is an error, not text sent to a model or an agent. Values are inserted in one pass: a
`{{…}}` inside a value (a memory diff, a letter) stays as it is. The language values are looked up only when the text
uses them.
"""
from __future__ import annotations

import pathlib
import re
import sys
from typing import Callable

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402
import todo_tokens  # noqa: E402

_ = i18n.domain(__file__)

DIR = hubconf.ROOT / "templates" / "prompts"
PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")
RULE_NAME = re.compile(r"[a-z0-9-]+")   # a rule in templates/rules/<name>.md, a topic in TOPICS/<name>.md
# the rules block's procedures, one file per topic (docs/design/rules-on-demand.md): the template names each where the
# block carries it with an include line; a topic file's first line says when to read it, and the block leaves it out
TOPICS = "templates/rules/topics"
INCLUDE = re.compile(r"^<!-- topic: ([a-z0-9-]+) -->$", re.M)
ABOUT = re.compile(r"\A<!-- about: ([^\n]*?) -->\n")   # the first line only, never further
LANGUAGE_NAMES = {"zh-Hant": "Traditional Chinese (zh-Hant)", "en": "English"}
# the to-do block's token set per content language (bin/todo_tokens.py); key_marker's {owner} and {key} are filled
# per use
TOKENS = todo_tokens.SETS
LANGUAGE_KEYS = {"content_language", "todo_heading", "tag_owner", "tag_agent", "tag_tbd", "todo_none", "key_marker",
                 "key_pattern"}


def language_values(lang: str, owner: str) -> dict[str, str]:
    t = TOKENS[lang]
    return {"content_language": LANGUAGE_NAMES[lang], "todo_heading": t["todo_heading"],
            "tag_owner": todo_tokens.tag(lang, "owner", owner), "tag_agent": todo_tokens.tag(lang, "agent", owner),
            "tag_tbd": todo_tokens.tag(lang, "tbd", owner), "todo_none": t["todo_none"],
            "key_marker": todo_tokens.marker(lang, owner, "task-…"),
            "key_pattern": todo_tokens.marker(lang, owner, "<key>")}


def fill(text: str, *, lang: str | None = None, owner: str | None = None, assistant: str | None = None,
         **values) -> str:
    used = set(PLACEHOLDER.findall(text))
    if not used:
        return text
    owner = owner if owner is not None else hubconf.owner_tag()
    known = {"owner": owner, "assistant": assistant if assistant is not None else hubconf.assistant_name(),
             "owner_alias": hubconf.owner_alias()}
    if used & LANGUAGE_KEYS:
        known |= language_values(lang or hubconf.lang_content(), owner)
    known |= {k: str(v) for k, v in values.items()}
    missing = sorted(used - known.keys())
    if missing:
        raise KeyError(f"no value for {', '.join(missing)}")
    return PLACEHOLDER.sub(lambda m: known[m.group(1)], text)


def render(name: str, **kw) -> str:
    """templates/prompts/<name>.md filled (the file's last newline is not part of the prompt)"""
    try:
        return fill((DIR / f"{name}.md").read_text().removesuffix("\n"), **kw)
    except KeyError as e:
        raise KeyError(f"prompt {name}: {e.args[0]}") from None


def listed_rules(rules_file: pathlib.Path, project: dict | None) -> list[str]:
    """The optional rules a project's agents get: the names its memory branch's RULES lists (one per word), and the ones
    its registry entry decides (commits: conventional: the merge gate checks titles, so the rules carry the
    explanation). What sync-local-setup.sh writes into a rules file, and hub-event into a session's start context. A name
    that isn't one (RULE_NAME: lowercase letters, digits, dashes) is left out and said on stderr: it would name a path."""
    listed = []
    for name in (rules_file.read_text().split() if rules_file.exists() else []):
        if RULE_NAME.fullmatch(name):
            listed.append(name)
        else:
            print(_("{file} lists {name!r}, which isn't a rule's name; left out", file=rules_file, name=name[:80]),
                  file=sys.stderr)
    if (project or {}).get("commits") == "conventional" and "conventional-commits" not in listed:
        listed.append("conventional-commits")
    if (project or {}).get("type") == "idea" and "idea-sandbox" not in listed:   # what it can't do, and how to grow up
        listed.append("idea-sandbox")
    return listed


def _here(rel: str) -> str | None:
    p = hubconf.ROOT / rel
    return p.read_text() if p.exists() else None


def _topic_text(name: str, read: Callable[[str], str | None]) -> str | None:
    """A topic's procedure as the block carries it: its file without the about line, unfilled."""
    text = read(f"{TOPICS}/{name}.md")
    return None if text is None else ABOUT.sub("", text, count=1).strip("\n")


def _expand(template: str, read: Callable[[str], str | None]) -> str:
    """The template with each include line replaced by its topic's procedure. A topic named that has no file is an
    error: a part of the rules silently gone is the one thing this layout must never do."""
    def one(m: re.Match) -> str:
        text = _topic_text(m.group(1), read)
        if text is None:
            raise FileNotFoundError(f"templates/agent-instructions.md includes {m.group(1)!r}, which has no file under {TOPICS}")
        return text
    return INCLUDE.sub(one, template)


def topics() -> dict[str, str]:
    """Every topic `brunna rules` serves, with when to read it (unfilled): the procedures under TOPICS (their about
    line), then the optional rules (templates/rules/<name>.md, their heading). docs/design/rules-on-demand.md."""
    out = {}
    for p in sorted((hubconf.ROOT / TOPICS).glob("*.md")):
        m = ABOUT.match(p.read_text())
        out[p.stem] = m.group(1).strip() if m else ""
    for p in sorted((hubconf.ROOT / "templates" / "rules").glob("*.md")):
        first = p.read_text().lstrip("\n").split("\n", 1)[0]
        out.setdefault(p.stem, first.lstrip("#").strip())
    return out


def topic(name: str, *, lang: str | None = None) -> str | None:
    """One topic, filled: a procedure under TOPICS or an optional rule, or None when there is no such topic. Only the
    platform's templates: nothing a project or a letter writes reaches it."""
    if not RULE_NAME.fullmatch(name or ""):
        return None
    text = _topic_text(name, _here)
    if text is None:
        text = _here(f"templates/rules/{name}.md")
    return None if text is None else fill(text.strip("\n"), lang=lang)


def moved_topics(template: str | None = None) -> list[str]:
    """The procedures the rules block no longer carries (no include line for them in the template, this checkout's
    unless given): a run that loads the block but can't run `brunna rules` (a lease) gets these with its own
    instructions, and the block lists them ({{topic_list}})."""
    included = set(INCLUDE.findall(template if template is not None else _here("templates/agent-instructions.md") or ""))
    return [p.stem for p in sorted((hubconf.ROOT / TOPICS).glob("*.md")) if p.stem not in included]


def _topic_list(template: str, read: Callable[[str], str | None], lang: str | None) -> str:
    """{{topic_list}}: one line per moved topic, the command that prints it and when to read it."""
    cli = names.current("cli")
    lines = []
    for name in moved_topics(template):
        m = ABOUT.match(read(f"{TOPICS}/{name}.md") or "")
        lines.append(f"- `{cli} rules {name}`: {fill(m.group(1), lang=lang) if m else ''}".rstrip(": "))
    return "\n".join(lines)


def rules_hint(*names_: str) -> str:
    """The line a platform message ends with when it meets an agent at the moment it needs a procedure: which topics to
    read, by the command that prints them (docs/design/rules-on-demand.md, "Triggers the platform writes"). A sentence of
    its own, so the messages it ends keep their catalog entries."""
    unknown = [n for n in names_ if not (hubconf.ROOT / TOPICS / f"{n}.md").exists()]
    if unknown or not names_:
        raise KeyError(f"no such topic: {', '.join(unknown) or '(none named)'}")
    cli = names.current("cli")
    return _("How it is done here: {commands}.", commands=_(", ").join(f"`{cli} rules {n}`" for n in names_))


def rules_hint_inline(*names_: str) -> str:
    """rules_hint to end a message that must stay one line (a wake's notice): joined the way the language joins two
    sentences (a space in English, none after a full-width stop)."""
    return _(" {hint}", hint=rules_hint(*names_))


def agent_rules(rules: list[str], *, read: Callable[[str], str | None] | None = None,
                lang: str | None = None) -> tuple[str, list[str]]:
    """The platform's rules for a project's agents, what sync-local-setup.sh puts between the rules file's
    agent-hub:begin/end markers: templates/agent-instructions.md without its title (the first two lines), each of its
    include lines replaced by that topic's procedure (TOPICS), then each templates/rules/<name>.md listed, filled.
    Returns (text, the listed names that have no file).
    read(<path under the hub root>) -> its text, or None when there is no such file (default: this checkout; an eval
    passes an older version's)."""
    read = read or _here
    template = read("templates/agent-instructions.md")
    body = _expand("\n".join(template.splitlines()[2:]), read).strip("\n")
    values = {"topic_list": _topic_list(template, read, lang)} if "{{topic_list}}" in body else {}
    missing = []
    for name in rules:
        text = read(f"templates/rules/{name}.md")
        if text is None:
            missing.append(name)
        else:
            body += "\n\n" + text.strip("\n")
    return fill(body, lang=lang, **values), missing
