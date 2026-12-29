#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""`brunna todo`: a project's own open to-dos, and closing one when it is done (docs/design/todo-closing.md).

    todo.py                                   the open ones of this folder's project, each with its id
    todo.py done <id>... --note "<evidence>"  done, or no longer needed: says so in today's memory note

A session never writes STATE.md. `done` appends one line per to-do to the project's note of the day,

    - [todo-done <id> <time>] <the to-do's text> → <evidence>

and the registrar (bin/registrar.py, every night) deletes the lines so closed: by the id, the hash of the line's text,
never by judgment. The librarian reads the same note, so a line it has reworded meanwhile is still told apart by a
reader; what neither removed is listed here again the next day. The owner's lines are not closed here: they have a key, and
a report to the owner side closes them (`brunna rules owner-tasks`). Run in the project's folder, sandboxed or not: it
reads STATE.md and writes the note, both in the project's .agent-memory.
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.machinery
import importlib.util
import os
import pathlib
import re
import sys

BIN = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(BIN))
import acts_md  # noqa: E402
import hubconf  # noqa: E402
import i18n  # noqa: E402
import names  # noqa: E402

_ = i18n.domain(__file__)
CLOSED = re.compile(r"^- \[todo-done ([0-9a-f]{10}) (\S+)\] ", re.M)   # group 1 the id, 2 the time


def todo_id(text: str) -> str:
    """A to-do's id: its text's hash (spaces normalised, the label and key left out), so nothing is added to the line."""
    return hashlib.sha1(" ".join(text.split()).encode()).hexdigest()[:10]


def closings(note: str) -> list[tuple[str, str]]:
    """(id, time) of every closing written in a note"""
    return CLOSED.findall(note)


def closing(text: str, why: str, at: str) -> str:
    return f"- [todo-done {todo_id(text)} {at}] {' '.join(text.split())} → {' '.join(why.split())}\n"


def mailbox():
    """bin/hubbus as a module (it has no .py name to import by)."""
    loader = importlib.machinery.SourceFileLoader("hubbus_todo", str(BIN / "hubbus"))
    m = importlib.util.module_from_spec(importlib.util.spec_from_loader("hubbus_todo", loader))
    loader.exec_module(m)
    return m


def project() -> str | None:
    return mailbox().project_of(pathlib.Path(os.getcwd()))


def open_items(base) -> list[acts_md.Line] | None:
    """The to-dos of the project's STATE.md that no note closes yet, one per text; None: no STATE.md to read."""
    import nofollow
    raw = nofollow.read(base, ".agent-memory/STATE.md", cap=8 << 20)
    if raw is None:
        return None
    # what the registrar has not applied yet: once STATE.md is newer than a closing, a line still there is open again
    at = nofollow.lstat(base, ".agent-memory/STATE.md").st_mtime
    since = datetime.datetime.fromtimestamp(at).isoformat(timespec="microseconds")
    done = {i for i, when in recent(base) if when > since}
    out = {}
    for e in acts_md.Doc(raw.decode(errors="replace"), acts_md.profiles(hubconf.owner_tag())).tasks():
        if keyed(e) or todo_id(e.text) not in done:
            out.setdefault((e.owner, todo_id(e.text)), e)
    return list(out.values())


def keyed(e: acts_md.Line) -> bool:
    """The owner's, or a line carrying the key of one of the owner's: never closed by a note."""
    return e.owner == "principal" or e.key is not None


def recent(base) -> list[tuple[str, str]]:
    """The closings of today's and yesterday's notes: what the registrar may not have applied yet."""
    import nofollow
    out = []
    for back in (0, 1):
        day = datetime.date.today() - datetime.timedelta(days=back)
        raw = nofollow.read(base, f".agent-memory/memory/{day.isoformat()}.md", cap=32 << 20)
        out += closings(raw.decode(errors="replace")) if raw else []
    return out


def main(argv: list[str]) -> int:
    cli = names.current("cli")
    ap = argparse.ArgumentParser(prog=f"{cli} todo", description=_("This project's open to-dos; done closes them."))
    sub = ap.add_subparsers(dest="cmd")
    d = sub.add_parser("done", help=_("close to-dos that are done or no longer needed"))
    d.add_argument("ids", nargs="+", metavar="id")
    d.add_argument("--note", required=True, help=_("the evidence: what was done and where it shows, or why it is not needed"))
    a = ap.parse_args(argv)

    import policy
    proj = project()
    mem = policy.notes_dir(proj) if proj else None
    if mem is None:
        print(_("no project with memory notes here: run it in the project's folder"), file=sys.stderr)
        return 1
    base = mem.parent.parent
    try:
        items = open_items(base)
    except OSError as e:
        print(_("STATE.md can't be read: {e}", e=e), file=sys.stderr)
        return 1
    if items is None:
        print(_("{project} has no STATE.md yet", project=proj), file=sys.stderr)
        return 1
    label = dict(zip(acts_md.ASSIGNEES, acts_md.profile(hubconf.lang_content(), hubconf.owner_tag()).labels))
    if a.cmd is None:
        for e in items:
            print(f"{todo_id(e.text) if not keyed(e) else e.key or '-'}  {label[e.owner]}  {e.text}")
        if not items:
            print(_("no open to-dos"))
        return 0

    if not a.note.strip():
        print(_("--note needs the evidence"), file=sys.stderr)
        return 2
    mine = {todo_id(e.text): e for e in items if not keyed(e)}
    theirs = {i for e in items if keyed(e) for i in (e.key, todo_id(e.text)) if i}
    for i in a.ids:   # every id judged before any is written
        if i in mine:
            continue
        if i in theirs:
            print(_("{id} is the owner's to-do: report it to the owner side instead (`{cli} rules owner-tasks`)", id=i, cli=cli),
                  file=sys.stderr)
        else:
            print(_("no open to-do {id}: `{cli} todo` lists them", id=i[:40], cli=cli), file=sys.stderr)
        return 1
    import memory_paths
    import nofollow
    if (mem.parent / ".git").exists() and memory_paths.begun(mem.parent):
        print(_("a merge or the like is under way in {path}; nothing written until somebody finishes it", path=mem.parent),
              file=sys.stderr)
        return 1
    now = datetime.datetime.now()
    text = "".join(closing(mine[i].text, a.note, now.strftime("%Y-%m-%dT%H:%M:%S.%f")) for i in dict.fromkeys(a.ids))
    rel = f".agent-memory/memory/{now.date().isoformat()}.md"
    try:
        had = nofollow.read(base, rel, cap=32 << 20)
        nofollow.append(base, rel, (("\n" if had and not had.endswith(b"\n") else "") + text).encode())
    except OSError as e:
        print(_("the note was not written: {e}", e=e), file=sys.stderr)
        return 1
    print(_("closed {n} {n:to-do|to-dos} in today's note; the line leaves STATE.md tonight", n=len(set(a.ids))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
