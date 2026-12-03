#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Commit title format: Conventional Commits (https://www.conventionalcommits.org/).

  <type>[(<scope>)][!]: <description>

The types are the same set as the assistant's repo (both generate release notes from the same cliff.toml: feat bumps
minor, fix/perf bump patch, ! bumps major); scope is a part of this repo (free text). A breaking change adds `!` and
says `BREAKING CHANGE: …` in the body. Titles git makes itself (Merge …, Revert "…") pass; `fixup!`/`squash!` only on
your own branch, the merge gate refuses them.

Used by: the platform's commit-msg hook (render-project-settings, repos with `commits: conventional`), and bin/merge-branch before merging a project with `commits: conventional`
in its registry entry.

  commit_title.py --file <COMMIT_EDITMSG>    commit-msg hook: prints the reason and exits 1 when the title is wrong, or,
                                             in the platform's own repo, when the message names a private project
                                             (bin/private_names.py)
  commit_title.py <title>                    check one line

In the platform's own repo the title is also refused when it carries the work's own bookkeeping (a design's step or
slice, a review round, an open point's letter, a plan's letter, the review's findings, what the owner answered): its
history is public and the release notes are made from the titles, so a title says what the change makes different
for someone who has read none of the design documents. Where the work came from goes in the body.
"""
from __future__ import annotations

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402

_ = i18n.domain(__file__)

TYPES = ("feat", "fix", "perf", "refactor", "test", "docs", "build", "ci", "chore", "revert")
PATTERN = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^()\s][^()]*)\))?(?P<bang>!)?: (?P<desc>\S.*)$")
GIT_MADE = re.compile(r"""^(Merge (branch|remote-tracking branch|tag|commit|pull request) |Revert ")""")
AUTOSQUASH = re.compile(r"^(fixup|squash|amend)! ")


# the work's own bookkeeping, never what the change does (the platform's own repo; see the header)
BOOKKEEPING = [re.compile(p) for p in (
    r"(?i)\bsteps? \d+[a-z]?\b", r"(?i)\bslices? [a-z0-9]\b", r"\br\d+\b", r"\b[Pp]lan [A-Z]\b",
    r"(?i)\bopen points?\b", r"\b[Pp]oints? [A-Z](?:[–-][A-Z])?\b", r"(?i)\breview'?s? (?:findings|round)",
    r"(?i)\b(?:blind|cold|code|design) review\b", r"(?i)\breview round\b", r"(?i)\bshould-fix\b",
    r"(?i)\bowner'?s? (?:answers?|decisions?|decides?|accepts?|ok|choices?|chose)\b", r"(?i)\bas built\b", r"\b[A-Z]-\d+\b",
    r"\bM\d+(?:[–-]M?\d+)?\b")]


def bookkeeping(title: str) -> str | None:
    """the first piece of the work's bookkeeping the title carries, or None"""
    for pattern in BOOKKEEPING:
        if m := pattern.search(title):
            return m.group(0)
    return None


def help_text() -> str:
    return _("Format: <type>[(<scope>)][!]: <description>, where type is {types}; "
             "e.g. `fix(hubbus): dispatch no longer retries on an unsupported runtime`", types=" / ".join(TYPES))


def problem(title: str, final: bool = False, public: bool | None = None) -> str | None:
    """None = fine; otherwise the reason, for people. final = about to land on main (no fixup!/squash!). public = the
    platform's own repo, whose titles may not carry the work's bookkeeping (None: asks platform_repo())."""
    title = title.strip()
    if not title:
        return _("the title is empty")
    if GIT_MADE.match(title):
        return None
    if AUTOSQUASH.match(title):
        return _("fixup!/squash! must be folded in first with `git rebase --autosquash`") if final else None
    m = PATTERN.match(title)
    if not m:
        return _("not in the Conventional Commits format. {help}", help=help_text())
    if m["type"] not in TYPES:
        return _("type `{type}` is not in the list. {help}", type=m["type"], help=help_text())
    if (public if public is not None else platform_repo()) and (word := bookkeeping(m["desc"])):
        return _("`{word}` is the work's own bookkeeping, which a reader of the public history and release notes "
                 "can't follow: say what the change makes different, and put where it came from (the design's step, "
                 "the review, the owner's answer) in the body", word=word)
    return None


def title_of(message: str) -> str:
    """the commit message's first line that is neither empty nor a comment (the commit-msg hook's file has # comments)"""
    for line in message.splitlines():
        if line.strip() and not line.startswith("#"):
            return line
    return ""


SCISSORS = "# ------------------------ >8 ------------------------"


def platform_repo() -> bool:
    """The commit is in the platform's own repo (its main checkout or a linked worktree of it), whose history is public."""
    import subprocess
    try:   # never in the way of another project's commit
        import hubconf
        r = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True,
                           text=True)
        return r.returncode == 0 and pathlib.Path(r.stdout.strip()).resolve() == (hubconf.MAIN / ".git").resolve()
    except Exception:
        return False


def private_in(message: str) -> list[str]:
    """the private project names the message mentions, when it is a commit in the platform's own repo"""
    import private_names
    # git's comment lines and, with `git commit -v`, the diff under the scissors line are not the message (the pre-push
    # check reads the messages as they were committed, whatever was stripped)
    message = message.split(SCISSORS, 1)[0]
    text = "\n".join(line for line in message.splitlines() if not line.startswith("#"))
    return private_names.found(text) if platform_repo() else []


def main(argv: list[str]) -> int:
    if argv[:1] == ["--file"] and len(argv) == 2:
        with open(argv[1], encoding="utf-8") as f:
            message = f.read()
        title = title_of(message)
        import private_names
        try:
            named = private_in(message)
        except private_names.ListError as e:
            print(_("commit message: the private-names list can't be read ({error}); fix it, then commit", error=e),
                  file=sys.stderr)
            return 1
        if named:
            print(_("commit message: it names a private project ({names}); the platform's history is public: say "
                    "\"a project\" instead", names=", ".join(named)), file=sys.stderr)
            return 1
    elif len(argv) == 1:
        title = argv[0]
    else:
        print(_(__doc__), file=sys.stderr)
        return 2
    why = problem(title)
    if why:
        print(_("commit title: {why}\n  title: {title}", why=why, title=repr(title.strip())), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
