#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""What a git call inside a sandbox of a project whose git goes through the platform may be, and how it runs (the git
broker's allowlists; docs/design/git-broker.md, "The allowlists", r2 S1/S3, r3 S-f, and "Step 2 build list", slice a).
Pure: no git runs, no file is read; any OS. Both the wrapper (bin/git_wrapper.py, inside the sandbox) and the broker
(bin/git_broker.py, outside it) classify every call with it; the broker never trusts the wrapper's answer.

  classify(argv, env) → Call
    kind   in_place   real git, inside the caller's own sandbox, no broker: the read forms, and every call whose
                      environment or global options select a repo, index or object folder (it runs unchanged; a write
                      to a git dir then fails loudly with the fence's refusal; never forwarded with them dropped)
           p1         forwarded, run whole by the git-dir writer (slice a builds these: op says which)
           composed   forwarded, written from plumbing by the git-dir writer and the materialiser (slice b)
           network    forwarded, the network reads (slice d): op fetch-net, pull-net, clone-net, ls-remote; the
                      registry's remote through the owner's git in a bare repo the platform owns, other https URLs
                      through the fetch profile (bin/git_network.py)
           config     forwarded, the config op (slice a: op says which)
           submodule  forwarded, `submodule update` (op submodule-update): answered as done, with nothing run, only
                      in a repo whose index and worktree hold no submodule (the pre-commit framework's clone of a hook
                      repo calls it; git-broker.md, "Step 3, the pre-commit framework's own repos")
           refused    nothing runs: reason says why
    op     for p1 and config: add, rm-cached, commit, hash-object, apply-cached, notes-add, gc, config-set,
           config-unset, remote-add, remote-set-url, remote-remove
    sub    the subcommand; args the arguments after it; cdirs each global -C in order; gopts the global options
           passed on (-c pairs included); env what is passed on to the broker's git; editor: the caller has an
           editor of its own (refused where git would open one: the editor callback is step 8)

Every option is matched exactly against a table per subcommand (short clusters and sticky values parsed against it;
`--` and `--end-of-options` end the options), so an abbreviation, an alias (an unknown subcommand) or an option not in
the table is refused. GIT_TEST_DISALLOW_ABBREVIATED_OPTIONS=true is set for every broker git as well (ENV_FORCED).
The environment: ENV_PASS is passed on; ENV_SELECT makes a call run in place; the editors are noted; ENV_IGNORED
changes nothing a forwarded call does (the pager is off, prompts are off) and is left out; GIT_TRACE* to stderr is
passed on; what a session's own sandbox sets in every command (sandbox_set: exact values, each parsed strictly) is
dropped, and named in Call.dropped (the broker logs the names); every other GIT_* variable refuses a forwarded call
(one naming a program or a file git would write: GIT_EXTERNAL_DIFF, GIT_SSH*, GIT_ASKPASS, GIT_EXEC_PATH,
GIT_TEMPLATE_DIR, GIT_CONFIG*, GIT_PROXY_COMMAND, a trace file, and any not known here). The broker runs git in an
environment of its own and never the caller's, so a dropped variable changes nothing it runs; nothing else is dropped.
"""
from __future__ import annotations

import dataclasses
import os
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import i18n  # noqa: E402

_ = i18n.domain(__file__)

IN_PLACE, P1, COMPOSED, NETWORK, CONFIG, REFUSED = "in_place", "p1", "composed", "network", "config", "refused"
SUBMODULE = "submodule"

# ---------- the environment ----------
ENV_PASS = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_AUTHOR_DATE", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
            "GIT_COMMITTER_DATE", "GIT_LITERAL_PATHSPECS", "GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS",
            "GIT_ICASE_PATHSPECS", "GIT_MERGE_AUTOEDIT", "LANG", "LANGUAGE", "TZ", "NO_COLOR", "TERM")
ENV_SELECT = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
              "GIT_COMMON_DIR")
ENV_EDITOR = ("GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "VISUAL", "EDITOR")
NO_EDITOR = ("", ":", "true", "/usr/bin/true", "/bin/true")
ENV_IGNORED = ("GIT_PAGER", "PAGER", "GIT_TERMINAL_PROMPT", "GIT_PROGRESS_DELAY", "GIT_FLUSH", "GIT_OPTIONAL_LOCKS",
               "GIT_NO_REPLACE_OBJECTS", "GIT_TEST_DISALLOW_ABBREVIATED_OPTIONS", "GIT_ADVICE")
TRACE_TO_STDERR = ("", "0", "1", "2", "true", "false")

# What a coding agent's own sandbox sets for git in every command its sessions run is declared by its adapter, as exact
# values (runtime_ports.sandbox_git_env; docs/design/git-broker.md step 4); sandbox_set drops only those
CONFIG_COUNT_MAX = 16
ENV_FORCED = {"GIT_TEST_DISALLOW_ABBREVIATED_OPTIONS": "true"}


def relevant_env(environ) -> dict[str, str]:
    """What of a caller's environment the classification reads (the wrapper sends this much and nothing else)."""
    return {k: v for k, v in environ.items()
            if k.startswith(("GIT_", "LC_")) or k in ENV_PASS or k in ENV_EDITOR or k == "PAGER"}


# ---------- the global options ----------
GLOBAL_FLAGS = ("--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs")
GLOBAL_SELECT = ("--git-dir", "--work-tree", "--bare", "--namespace", "--exec-path", "--super-prefix", "--config-env",
                 "--glob-pathspecs", "--noglob-pathspecs", "--icase-pathspecs", "--paginate", "-p",
                 "--no-replace-objects", "--list-cmds", "--attr-source")
# -c: only keys that change no file git writes and run nothing (r3 S-f's list); with a fixed value where one is given
INERT_KEYS = {"user.name": None, "user.email": None, "core.quotepath": None, "init.defaultbranch": None,
              "rebase.updaterefs": None, "merge.conflictstyle": None, "diff.renames": None,
              "commit.gpgsign": "false", "log.showsignature": "false",
              # what hook tools put on their calls (git-broker.md step 3 slice 3, M6): lint-staged's and pre-commit's
              # no submodules (the platform serves none), pre-commit's patch applied without line-ending conversion
              "submodule.recurse": ("false", "0"), "core.autocrlf": "false",
              # what the pre-commit framework puts on its clone of a hook repo (git-broker.md, step 3, M8): the
              # broker's git has no fsmonitor, and protocol version 2 is git's default
              "core.usebuiltinfsmonitor": "false", "protocol.version": "2"}
INERT_PREFIXES = ("color.", "advice.")
# accepted and not passed on (git-broker.md step 5, slice 5a): the platform's own memory flows set them for a git of
# their own; the broker's git has its own hooks folder, and its composed operations never autostash
DROPPED_KEYS = {"core.hookspath": "/dev/null", "merge.autostash": "false", "rebase.autostash": "false",
                # project-git-job's worktree-remove (slice 5b): the broker passes --untracked-files=normal itself, and
                # its hardened() sets core.fsmonitor=false
                "status.showuntrackedfiles": "all", "core.fsmonitor": "false"}

# ---------- subcommands by class ----------
READS = {"status", "diff", "log", "show", "blame", "annotate", "grep", "rev-parse", "ls-files", "ls-tree", "cat-file",
         "for-each-ref", "show-ref", "describe", "merge-base", "rev-list", "name-rev", "shortlog", "diff-tree",
         "diff-index", "diff-files", "check-ignore", "check-attr", "check-ref-format", "clean", "count-objects",
         "range-diff", "version", "help", "whatchanged", "cherry", "show-branch", "var", "verify-commit",
         "verify-tag"}
COMPOSED_SUBS = {"mv", "restore", "reset", "switch", "checkout", "merge", "rebase", "cherry-pick", "revert", "am",
                 "init", "clone", "update-index", "read-tree", "write-tree", "symbolic-ref", "update-ref"}
NETWORK_SUBS = {"fetch", "pull", "push", "ls-remote"}
REFUSED_SUBS = ("submodule", "filter-branch", "difftool", "mergetool", "hook", "bisect", "daemon", "instaweb",
                "http-backend", "upload-pack", "receive-pack", "shell", "send-email", "credential", "fast-import",
                "bundle", "replace", "maintenance")


def refused_sub(sub: str) -> str:
    """Why a subcommand is refused by name (the design's list, with the owner's decisions)."""
    serves = _("it serves the repo")
    return {
        "submodule": _("submodules aren't served (the owner's decision)"),
        "filter-branch": _("it runs programs over the history"),
        "difftool": _("it runs a program of the caller's"), "mergetool": _("it runs a program of the caller's"),
        "hook": _("hooks run through the platform's forwarder only"),
        "bisect": _("bisect isn't in the allowlist"),
        "daemon": serves, "instaweb": serves, "http-backend": serves, "upload-pack": serves, "receive-pack": serves,
        "shell": serves,
        "send-email": _("it sends mail with the owner's settings"),
        "credential": _("credentials are never reached from a sandbox"),
        "fast-import": _("it writes objects and refs unchecked"), "bundle": _("bundles are the platform's own"),
        "replace": _("replace refs change what the owner's git shows"),
        "maintenance": _("it writes the owner's global config and schedules jobs"),
    }[sub]
STRATEGIES = ("ort", "recursive", "resolve", "octopus", "ours", "subtree")
REF_NAME = re.compile(r"[A-Za-z0-9._/-]{1,200}")

# per subcommand: each option's exact spelling and its arity (0: none; 1: a value, as the next argument, after = or
# sticky; "=": an optional value, only after = or sticky)
OPTS = {
    "add": {"-n": 0, "--dry-run": 0, "-v": 0, "--verbose": 0, "-f": 0, "--force": 0, "-u": 0, "--update": 0, "-A": 0,
            "--all": 0, "--no-all": 0, "--ignore-removal": 0, "--no-ignore-removal": 0, "-N": 0, "--intent-to-add": 0,
            "--refresh": 0, "--ignore-errors": 0, "--ignore-missing": 0, "--renormalize": 0, "--chmod": 1,
            "--sparse": 0, "-q": 0, "--quiet": 0},
    "rm": {"--cached": 0, "-r": 0, "-f": 0, "--force": 0, "-n": 0, "--dry-run": 0, "-q": 0, "--quiet": 0,
           "--ignore-unmatch": 0, "--sparse": 0},
    "commit": {"-m": 1, "--message": 1, "-F": 1, "--file": 1, "-a": 0, "--all": 0, "--amend": 0, "--no-edit": 0,
               "--allow-empty": 0, "--allow-empty-message": 0, "-q": 0, "--quiet": 0, "--author": 1, "--date": 1,
               "-n": 0, "--no-verify": 0, "--verify": 0, "-s": 0, "--signoff": 0, "--no-signoff": 0, "--cleanup": 1,
               "--trailer": 1, "-o": 0, "--only": 0, "-i": 0, "--include": 0, "--reset-author": 0, "-C": 1,
               "--reuse-message": 1, "--fixup": 1, "--dry-run": 0, "--short": 0, "--porcelain": 0, "--long": 0,
               "-z": 0, "--null": 0, "--status": 0, "--no-status": 0, "-u": "=", "--untracked-files": "=", "-v": 0,
               "--verbose": 0, "--no-post-rewrite": 0},
    "hash-object": {"-w": 0, "-t": 1, "--stdin": 0, "--stdin-paths": 0, "--path": 1, "--no-filters": 0},
    "apply": {"--cached": 0, "--index": 0, "--check": 0, "--stat": 0, "--numstat": 0, "--summary": 0, "--apply": 0,
              "-p": 1, "-C": 1, "--recount": 0, "--unidiff-zero": 0, "-R": 0, "--reverse": 0, "--allow-empty": 0,
              "--inaccurate-eof": 0, "-v": 0, "--verbose": 0, "-q": 0, "--quiet": 0, "--whitespace": 1,
              "--ignore-space-change": 0, "--ignore-whitespace": 0, "--exclude": 1, "--include": 1, "--no-add": 0,
              "--directory": 1, "--binary": 0, "--allow-binary-replacement": 0, "-z": 0},
    "notes": {"--ref": 1},
    "notes add": {"-m": 1, "--message": 1, "-F": 1, "--file": 1, "-f": 0, "--force": 0, "--allow-empty": 0},
    "gc": {"--aggressive": 0, "--auto": 0, "--quiet": 0, "-q": 0, "--prune": "=", "--no-prune": 0, "--force": 0,
           "--keep-largest-pack": 0},
    "config": {"--local": 0, "--unset": 0, "--type": 1, "--bool": 0, "--int": 0, "--path": 0, "--no-type": 0},
    "remote": {"-v": 0, "--verbose": 0},
}
OPTS["notes append"] = OPTS["notes add"]
SIGNING = {"-S", "--gpg-sign", "--signed"}
INTERACTIVE = {"add": {"-p", "--patch", "-i", "--interactive", "-e", "--edit"},
               "commit": {"-p", "--patch", "--interactive"}}
NEEDS_EDITOR = {"commit": {"-e": 0, "--edit": 0, "-c": 1, "--reedit-message": 1, "-t": 1, "--template": 1,
                           "--squash": 1}}


@dataclasses.dataclass
class Call:
    kind: str
    sub: str | None = None
    args: list = dataclasses.field(default_factory=list)
    cdirs: list = dataclasses.field(default_factory=list)
    gopts: list = dataclasses.field(default_factory=list)
    env: dict = dataclasses.field(default_factory=dict)
    editor: bool = False
    op: str | None = None
    reason: str | None = None
    opts: list = dataclasses.field(default_factory=list)     # (spelling, value) parsed against the table
    pos: list = dataclasses.field(default_factory=list)      # positionals, in order
    index_file: str | None = None   # GIT_INDEX_FILE naming an index in a git dir, for a write (a commit's hook tools)
    dropped: list = dataclasses.field(default_factory=list)   # what the caller's sandbox set, never passed on (names)


class Refused(Exception):
    pass


def refused(reason: str, **kw) -> Call:
    return Call(REFUSED, reason=reason, **kw)


def parse(args: list[str], table: dict) -> tuple[list[tuple[str, str | None]], list[str]]:
    """(options, positionals) of args against an exact table; raises Refused for anything not in it."""
    opts, pos, i = [], [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a in ("--", "--end-of-options"):
            pos += args[i:]
            break
        if a == "-" or not a.startswith("-"):
            pos.append(a)
            continue
        if a.startswith("--"):
            name, eq, val = a.partition("=")
            ar = table.get(name)
            if ar is None:
                raise Refused(_("unknown option {option}", option=name))
            if eq:
                if ar == 0:
                    raise Refused(_("{option} takes no value", option=name))
                opts.append((name, val))
            elif ar == 1:
                if i >= len(args):
                    raise Refused(_("{option} needs a value", option=name))
                opts.append((name, args[i]))
                i += 1
            else:
                opts.append((name, None))
            continue
        j = 1
        while j < len(a):
            name = "-" + a[j]
            ar = table.get(name)
            if ar is None:
                raise Refused(_("unknown option {option}", option=name))
            rest = a[j + 1:]
            if ar == 0:
                opts.append((name, None))
                j += 1
                continue
            if rest or ar == "=":
                opts.append((name, rest or None))
            else:
                if i >= len(args):
                    raise Refused(_("{option} needs a value", option=name))
                opts.append((name, args[i]))
                i += 1
            break
    return opts, pos


def _before_dashdash(args):
    out = []
    for a in args:
        if a in ("--", "--end-of-options"):
            break
        out.append(a)
    return out


def _short_has(args, chars) -> bool:
    return any(a.startswith("-") and not a.startswith("--") and len(a) > 1 and any(c in a[1:] for c in chars)
               for a in _before_dashdash(args))


def owner_decisions(sub: str, args: list[str]) -> str | None:
    """The refusals by name that hold for every forwarded subcommand (the owner's decisions, 11-15)."""
    head = _before_dashdash(args)
    for a in head:
        name = a.split("=", 1)[0]
        if name.startswith("--recurse-submodules"):
            return _("submodules aren't served (the owner's decision)")
        restore_staged = sub == "restore" and a.startswith("-S") and not a.startswith("--")   # -S is --staged there
        if (name in SIGNING or (a.startswith("-S") and not a.startswith("--"))) and not restore_staged:
            return _("signing isn't done through the platform: your key is never used on a project's request")
        if name == "--separate-git-dir" or (sub in ("init", "clone") and name in ("--bare", "--mirror")):
            return _("a bare or separate git dir is a shape your own git would enter")
    if sub == "tag" and any(a.split("=", 1)[0] in ("--sign", "--local-user") or a.startswith("-u")
                            or re.fullmatch(r"-[afns]*s[afns]*", a) for a in head):
        return _("signing isn't done through the platform: your key is never used on a project's request")
    if sub in ("merge", "rebase", "pull", "cherry-pick", "revert"):
        for k, a in enumerate(head):
            val = None
            if a.startswith("--strategy="):
                val = a.split("=", 1)[1]
            elif a == "--strategy" and k + 1 < len(head):
                val = head[k + 1]
            elif sub in ("merge", "rebase", "pull") and a == "-s" and k + 1 < len(head):
                val = head[k + 1]
            elif sub in ("merge", "rebase", "pull") and a.startswith("-s") and not a.startswith("--") and len(a) > 2:
                val = a[2:]
            if val is not None and val not in STRATEGIES:
                return _("only git's own merge strategies ({names}): another name makes git look for a program",
                         names=", ".join(STRATEGIES))
    return None


def _inert(pair: str) -> str | None:
    key, eq, val = pair.partition("=")
    if not eq:
        return _("-c {key} without a value", key=key)
    low = key.lower()
    if "\n" in val or len(val) > 200:
        return _("-c {key}: the value isn't plain", key=key)
    if low in INERT_KEYS:
        want = INERT_KEYS[low]
        wants = want if isinstance(want, tuple) else (want,)
        return None if want is None or val.lower() in wants else _("-c {key} only as {key}={value}", key=key,
                                                                    value=wants[0])
    if low.startswith(INERT_PREFIXES):
        return None
    return _("-c {key} isn't one of the settings passed on", key=key)


def split_globals(argv: list[str]) -> tuple[list[str], list[str], list[str], bool, str | None, list[str]]:
    """(cdirs, gopts, -c pairs, selects, sub, args): the global options before the subcommand."""
    cdirs, gopts, pairs, selects, i = [], [], [], False, 0
    while i < len(argv):
        a = argv[i]
        if a == "-C" and i + 1 < len(argv):
            cdirs.append(argv[i + 1])
            i += 2
        elif a == "-c" and i + 1 < len(argv):
            pairs.append(argv[i + 1])
            i += 2
        elif a in GLOBAL_FLAGS:
            gopts.append(a)
            i += 1
        elif a.split("=", 1)[0] in GLOBAL_SELECT or a in ("--version", "-v", "--help", "-h", "--html-path",
                                                           "--man-path", "--info-path"):
            selects = True
            if a in ("--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env", "--attr-source") \
                    and i + 1 < len(argv):
                i += 1
            i += 1
        elif a.startswith("-"):
            selects = True   # an option git may know and this doesn't: never forwarded, run as the caller
            i += 1
        else:
            return cdirs, gopts, pairs, selects, a, argv[i + 1:]
    return cdirs, gopts, pairs, selects, None, []


IN_GIT_DIR_INDEX = re.compile(r"/(?:[^/]+/)*\.git/(?:worktrees/[^/]+/)?(?:index|index\.lock|next-index-[0-9]{1,10}\.lock)")


def index_file(env: dict) -> str | None:
    """GIT_INDEX_FILE when it is the only selector and names an index file in a git dir by an absolute path (what git
    hands a commit's hook under the broker, M4): such a write is forwarded with it, and the broker serves it only in a
    commit's pre-commit window (git-broker.md step 3 slice 3). Any other value keeps selecting "in place" (a temp index
    outside every git dir works there as before)."""
    v = env.get("GIT_INDEX_FILE") or ""
    others = any(env.get(k) for k in ENV_SELECT if k != "GIT_INDEX_FILE")
    return v if v and not others and IN_GIT_DIR_INDEX.fullmatch(v) else None


def config_parameters(text: str) -> list[tuple[str, str | None]] | None:
    """GIT_CONFIG_PARAMETERS as git reads it (config.c; bin/git-ref-guard.c's param() for the new form): entries apart by
    spaces, each 'key=value' (the old form) or 'key'='value' (git's own), in single quotes where git writes a quote as
    '\\'' (and ! as '\\!'); a key with no = has no value (None). None when anything doesn't parse."""
    def quoted(i: int) -> tuple[str, int] | None:
        if i >= len(text) or text[i] != "'":
            return None
        out, i = [], i + 1
        while i < len(text):
            c = text[i]
            if c == "'":
                if text[i + 1:i + 2] == "\\" and i + 3 < len(text) and text[i + 2] in "'!" and text[i + 3] == "'":
                    out.append(text[i + 2])
                    i += 4
                    continue
                return "".join(out), i + 1
            out.append(c)
            i += 1
        return None
    pairs, i = [], 0
    while True:
        while i < len(text) and text[i] == " ":
            i += 1
        if i >= len(text):
            return pairs
        got = quoted(i)
        if got is None:
            return None
        first, i = got
        if text[i:i + 1] == "=":
            got = quoted(i + 1)
            if got is None:
                return None
            value, i = got
            pairs.append((first, value))
        else:
            key, eq, value = first.partition("=")
            pairs.append((key, value if eq else None))
        if i < len(text) and text[i] != " ":
            return None


def _config_key(key: str) -> tuple[str, str | None, str] | None:
    """(section, subsection, name) of a config key, section and name folded as git folds them; None when malformed."""
    head, dot, name = key.rpartition(".")
    if not dot or not head or not name:
        return None
    section, dot, sub = head.partition(".")
    return section.lower(), (sub if dot else None), name.lower()


def tables() -> list[dict]:
    """The protected runtimes' declarations of what their sandboxes set for git (runtime_ports.sandbox_git_env): the one
    thing this module reads, the platform's settings, once per process."""
    global _TABLES
    if _TABLES is None:
        import runtime_ports
        _TABLES = runtime_ports.sandbox_git_env()
    return _TABLES


_TABLES: list[dict] | None = None


def _proxy_pair(key: str, value: str | None, decl: list[dict]) -> bool:
    """A pair a declared sandbox proxy sets: http.proxyAuthMethod=<a declared method>, or an empty credential helper
    for a URL a declared pattern matches whole."""
    k = _config_key(key)
    if k == ("http", None, "proxyauthmethod"):
        return any(value in (d.get("proxy_auth") or ()) for d in decl)
    return bool(k) and k[0] == "credential" and k[2] == "helper" and value == "" and k[1] is not None \
        and any(re.fullmatch(rx, k[1]) for d in decl for rx in d.get("proxy_urls") or ())


def _config_count(env: dict) -> list[tuple[str, str]] | None:
    """GIT_CONFIG_COUNT's pairs (GIT_CONFIG_KEY_<n>, GIT_CONFIG_VALUE_<n> for n below it), read strictly: the count a
    plain decimal, every pair present, no pair numbered past it; None otherwise."""
    count = env.get("GIT_CONFIG_COUNT")
    numbered = [k for k in env if k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))]
    if count is None:
        return [] if not numbered else None
    if not re.fullmatch(r"[1-9][0-9]?", count) or int(count) > CONFIG_COUNT_MAX:
        return None
    n = int(count)
    want = {f"GIT_CONFIG_{kind}_{i}" for i in range(n) for kind in ("KEY", "VALUE")}
    if set(numbered) != want:
        return None
    return [(env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"]) for i in range(n)]


def _session_folder(pairs: list[tuple[str, str]], cwd: str | None) -> bool:
    """Exactly the session folder as safe.directory, whole and below it: two pairs, safe.directory=<folder> and
    safe.directory=<folder>/*, the folder absolute, not /, with no * in it, and holding the call's working folder (as
    named, or as the folder resolves)."""
    if len(pairs) != 2 or any(_config_key(k) != ("safe", None, "directory") for k, _v in pairs):
        return False
    folder, below = pairs[0][1], pairs[1][1]
    if not folder.startswith("/") or folder.rstrip("/") == "" or "*" in folder or "\n" in folder \
            or below != folder.rstrip("/") + "/*" or not cwd:
        return False
    here = os.path.normpath(cwd)
    return any(here == f or here.startswith(f + "/") for f in {os.path.normpath(folder), os.path.realpath(folder)})


def sandbox_set(env: dict, cwd: str | None = None, decl: list[dict] | None = None) -> tuple[list[str], str | None]:
    """(the variables a caller's own sandbox set that are dropped, why one of them refuses the call), against the
    declared tables (decl, tables() by default). Only their exact values are taken:
    - GIT_CONFIG_PARAMETERS, parsed strictly (config_parameters), holding only declared proxy pairs;
    - GIT_CONFIG_COUNT and its pairs, parsed strictly, holding only the session folder (_session_folder), for a
      runtime that declares it;
    - GIT_SSH_COMMAND, a declared command byte for byte, or matched whole by a declared pattern (a command naming its
      sandbox's per-run proxy port).
    Anything else in them refuses, as every unknown GIT_* variable does; GIT_SSH and the rest of GIT_SSH* always."""
    decl = tables() if decl is None else decl
    dropped: list[str] = []
    refuse = lambda var: ([], _("{var} isn't passed through the platform's git", var=var))  # noqa: E731
    if (text := env.get("GIT_CONFIG_PARAMETERS")):
        pairs = config_parameters(text)
        if not pairs or not all(_proxy_pair(k, v, decl) for k, v in pairs):
            return refuse("GIT_CONFIG_PARAMETERS")
        dropped.append("GIT_CONFIG_PARAMETERS")
    pairs = _config_count(env)
    if pairs is None:
        return refuse("GIT_CONFIG_COUNT")
    if pairs:
        if not any(d.get("safe_directory") for d in decl) or not _session_folder(pairs, cwd):
            return refuse("GIT_CONFIG_COUNT")
        dropped += ["GIT_CONFIG_COUNT", *sorted(k for k in env if k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")))]
    if (ssh := env.get("GIT_SSH_COMMAND")):
        if not any(ssh in (d.get("ssh_commands") or ()) or any(re.fullmatch(rx, ssh) for rx in d.get("ssh_command_patterns") or ())
                   for d in decl):
            return refuse("GIT_SSH_COMMAND")
        dropped.append("GIT_SSH_COMMAND")
    return dropped, None


def env_check(env: dict, cwd: str | None = None) -> tuple[dict, bool, str | None, bool, list[str]]:
    """(passed on, the caller has an editor, why refused, selects a repo, dropped). GIT_INDEX_FILE as index_file() takes
    it is neither passed on nor selecting: classify carries it apart. What the caller's own sandbox set (sandbox_set,
    for a call in cwd) is dropped, or refuses the call."""
    passed, editor, selects = {}, False, False
    own_index = index_file(env) is not None
    dropped, why = sandbox_set(env, cwd)
    for k, v in sorted(env.items()):
        if (k == "GIT_INDEX_FILE" and own_index) or k in dropped:
            continue
        if k in ENV_SELECT:
            selects = selects or bool(v)
        elif k in ENV_PASS or k.startswith("LC_"):
            passed[k] = v
        elif k in ENV_EDITOR:
            editor = editor or v.strip() not in NO_EDITOR
        elif k in ENV_IGNORED or not k.startswith("GIT_"):
            continue
        elif k.startswith("GIT_TRACE"):
            if v.strip().lower() in TRACE_TO_STDERR:
                passed[k] = v
            elif why is None:
                why = _("{var} names a file git would write", var=k)
        elif why is None and v != "":
            why = _("{var} isn't passed through the platform's git", var=k)
    return passed, editor, why, selects, dropped


def classify(argv: list[str], env: dict, cwd: str | None = None) -> Call:
    """cwd: the call's working folder, which the session folder its sandbox names must hold (sandbox_set)."""
    cdirs, gopts, pairs, gselect, sub, args = split_globals(list(argv))
    passed, editor, env_why, eselect, dropped = env_check(env, cwd)
    base = {"sub": sub, "args": args, "cdirs": cdirs, "env": passed, "editor": editor, "index_file": index_file(env),
            "dropped": dropped}
    if gselect or eselect or sub is None:
        return Call(IN_PLACE, **base)
    head = _before_dashdash(args)
    if "--help" in head or "-h" in head:
        return Call(IN_PLACE, **base)
    kind, op = kind_of(sub, args)
    if kind == IN_PLACE:
        return Call(IN_PLACE, **base)
    if kind == REFUSED:
        return refused(op, **base)
    if env_why:
        return refused(env_why, **base)
    kept = []
    for pair in pairs:
        key, _sep, val = pair.partition("=")
        if DROPPED_KEYS.get(key.lower()) == val.lower():
            continue
        if (why := _inert(pair)):
            return refused(why, **base)
        kept.append(pair)
    base["gopts"] = [*gopts, *(x for p in kept for x in ("-c", p))]
    if (why := owner_decisions(sub, args)):
        return refused(why, **base)
    if kind == COMPOSED and op is None:
        return Call(kind, **base)
    try:
        if kind == NETWORK:
            return network_checked(op, sub, args, base)
        if kind == SUBMODULE:
            return submodule_checked(op, args, base)
        return checked(kind, op, sub, args, editor, base)
    except Refused as e:
        return refused(str(e), **base)


def kind_of(sub: str, args: list[str]) -> tuple[str, str | None]:
    """(class, op or the reason): by subcommand, then by the form it takes."""
    head = _before_dashdash(args)
    if sub == "submodule" and next((a for a in head if not a.startswith("-")), None) == "update":
        return SUBMODULE, "submodule-update"
    if sub in REFUSED_SUBS:
        return REFUSED, refused_sub(sub)
    if sub.startswith(("credential-", "remote-")):
        return REFUSED, _("it isn't run for a project")
    if sub in READS:
        return IN_PLACE, None
    if sub == "archive":
        return (REFUSED, _("archive --remote reaches another repo")) if any(
            a.split("=", 1)[0] == "--remote" for a in head) else (IN_PLACE, None)
    if sub == "fsck":
        return (REFUSED, _("fsck --lost-found writes into the git dir")) if "--lost-found" in head else (IN_PLACE, None)
    if sub == "format-patch":
        return (IN_PLACE, None) if "--stdout" in head else \
            (REFUSED, _("format-patch writes files: use --stdout"))
    if sub == "hash-object":
        if "--literally" in head:
            return REFUSED, _("hash-object --literally writes objects git wouldn't check")
        return (P1, "hash-object") if "-w" in head or _short_has(args, "w") else (IN_PLACE, None)
    if sub in ("pull", "fetch"):
        pos = _positionals(sub, args)
        return (COMPOSED, f"{sub}-path") if pos and is_path(pos[0]) else (NETWORK, f"{sub}-net")
    if sub == "push":
        return REFUSED, _("the platform pushes for the project: run brunna push (the branch checked out, or name it)")
    if sub == "ls-remote":
        return NETWORK, "ls-remote"
    if sub == "clone":
        pos = _positionals(sub, args)
        return (COMPOSED, "clone") if pos and is_path(pos[0]) else (NETWORK, "clone-net")
    if sub == "symbolic-ref":   # one name and no -d: it only reads which branch HEAD names
        pos = [a for a in head if not a.startswith("-")]
        flags = {a for a in head if a.startswith("-")}
        if len(pos) == 1 and "--" not in args and flags <= {"-q", "--quiet", "--short", "--no-recurse", "--recurse"}:
            return IN_PLACE, None
    if sub in BY_NAME and sub in COMPOSED_SUBS:   # the plumbing by name (branch and tag: by their form, below)
        return P1, sub
    if sub in COMPOSED_SUBS:
        return COMPOSED, sub
    if sub in ("add", "commit", "gc"):
        return P1, sub
    if sub == "rm":
        return (P1, "rm-cached") if "--cached" in head else (COMPOSED, "rm")
    if sub == "apply":
        writes = {"--cached", "--index", "--apply"} & set(head)
        if not writes and {"--check", "--stat", "--numstat", "--summary"} & set(head):
            return IN_PLACE, None
        if "--cached" in head and "--index" not in head:
            return P1, "apply-cached"
        return COMPOSED, "apply"
    if sub == "notes":
        return _notes_kind(args)
    if sub == "branch":
        return _branch_kind(args)
    if sub == "tag":
        return _tag_kind(args)
    if sub == "stash":
        first = next((a for a in head if not a.startswith("-")), None)
        return (IN_PLACE, None) if first in ("list", "show") else (COMPOSED, "stash")
    if sub == "worktree":
        first = next((a for a in head if not a.startswith("-")), None)
        return (IN_PLACE, None) if first == "list" else (COMPOSED, "worktree")
    if sub == "reflog":
        first = next((a for a in head if not a.startswith("-")), None)
        if first in (None, "show", "exists") or first not in ("expire", "delete", "drop"):
            return IN_PLACE, None
        return REFUSED, _("reflog {action} isn't in the allowlist", action=first)
    if sub == "remote":
        return _remote_kind(args)
    if sub == "config":
        return _config_kind(args)
    return REFUSED, _("git {sub} isn't one the platform's git runs (an alias is refused the same way)", sub=sub)


def _notes_kind(args):
    try:
        opts, pos = parse_until_sub(args, OPTS["notes"])
    except Refused as e:
        return REFUSED, str(e)
    action = pos[0] if pos else "list"
    if action in ("list", "show", "get-ref"):
        return IN_PLACE, None
    if action in ("add", "append"):
        return P1, "notes-add"
    return REFUSED, _("notes {action} isn't in the allowlist", action=action)


def parse_until_sub(args, table):
    """notes' own options, before its action: (options, [action, rest…])."""
    opts, i = [], 0
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        name, eq, val = a.partition("=")
        if table.get(name) is None:
            raise Refused(_("unknown option {option}", option=name))
        if eq:
            opts.append((name, val))
            i += 1
        else:
            if i + 1 >= len(args):
                raise Refused(_("{option} needs a value", option=name))
            opts.append((name, args[i + 1]))
            i += 2
    return opts, args[i:]


BRANCH_WRITES = {"-d", "-D", "--delete", "-m", "-M", "--move", "-c", "-C", "--copy", "-u", "--set-upstream-to",
                 "--unset-upstream", "--edit-description", "-f", "--force", "-t", "--track", "--no-track",
                 "--create-reflog"}
BRANCH_LISTS = {"-l", "--list", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
                "--show-current", "-a", "--all", "-r", "--remotes"}


def _branch_kind(args):
    head = _before_dashdash(args)
    names = {a.split("=", 1)[0] for a in head}
    if names & BRANCH_WRITES or _short_has(args, "dDmMcCuft"):
        return P1, "branch"
    pos = [a for a in head if not a.startswith("-")]
    if pos and not names & {"-l", "--list"}:
        if names & (BRANCH_LISTS - {"-a", "--all", "-r", "--remotes"}):
            return IN_PLACE, None   # their value is the positional
        return P1, "branch"
    return IN_PLACE, None


def _tag_kind(args):
    head = _before_dashdash(args)
    names = {a.split("=", 1)[0] for a in head}
    if names & {"-l", "--list", "-v", "--verify"} or any(a.startswith("-n") and not a.startswith("--") for a in head):
        return IN_PLACE, None
    pos = [a for a in head if not a.startswith("-")]
    listing = {"--contains", "--no-contains", "--points-at", "--merged", "--no-merged"}
    if not pos or names & listing and len(pos) <= 1:
        return IN_PLACE, None
    return P1, "tag"


def _remote_kind(args):
    head = _before_dashdash(args)
    pos = [a for a in head if not a.startswith("-")]
    action = pos[0] if pos else None
    if action is None or action == "get-url":
        return IN_PLACE, None
    if action == "show":
        return (IN_PLACE, None) if "-n" in head else \
            (REFUSED, _("remote show asks the remote: use git ls-remote <remote>, or git remote show -n"))
    if action in ("add", "set-url", "remove", "rm"):
        return CONFIG, {"add": "remote-add", "set-url": "remote-set-url"}.get(action, "remote-remove")
    if action in ("prune", "update"):
        return REFUSED, _("remote {action} isn't served: use git fetch --prune <remote>", action=action)
    if action in ("rename", "set-head"):
        return COMPOSED, None
    return REFUSED, _("remote {action} isn't in the allowlist", action=action)


CONFIG_READS = {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "-l", "--list", "--get-color",
                "--get-colorbool", "get", "list"}
CONFIG_SCOPES = {"--global", "--system", "--file", "-f", "--blob", "--worktree"}
CONFIG_WRITES = {"--unset-all", "--add", "--replace-all", "--rename-section", "--remove-section", "-e", "--edit"}


def _config_kind(args):
    head = _before_dashdash(args)
    names = {a.split("=", 1)[0] for a in head}
    if names & CONFIG_READS or (head and head[0] in ("get", "list")):
        return IN_PLACE, None
    if (other := sorted(names & CONFIG_WRITES)):
        return REFUSED, _("config {option} isn't in the allowlist", option=other[0])
    pos = [a for a in head if not a.startswith("-")]
    if head and head[0] in ("set", "unset"):
        pos = pos[1:]
        verb = head[0]
    else:
        verb = "unset" if "--unset" in names else ("set" if len(pos) >= 2 else "get")
    if verb == "get":
        return IN_PLACE, None
    if names & CONFIG_SCOPES:
        return REFUSED, _("only the repo's own config is changed through the platform")
    return CONFIG, f"config-{verb}"


def checked(kind: str, op: str, sub: str, args: list[str], editor: bool, base: dict) -> Call:
    """The forms the broker runs, parsed against their tables (Refused for anything else)."""
    if op in COMPOSED_OPS or op in BY_NAME:
        return composed_checked(kind, op, sub, args, editor, base)
    if sub == "config":
        return _config_checked(op, args, base)
    if sub == "remote":
        return _remote_checked(op, args, base)
    if sub == "notes":
        nopts, rest = parse_until_sub(args, OPTS["notes"])
        for _n, ref in nopts:
            if not REF_NAME.fullmatch(ref) or ".." in ref or (ref.startswith("refs/") and not ref.startswith("refs/notes/")):
                raise Refused(_("--ref names only notes refs"))
        opts, pos = parse(rest[1:], OPTS[f"notes {rest[0]}"])
        if not any(o in ("-m", "--message", "-F", "--file") for o, _v in opts):
            raise Refused(_("notes without -m opens an editor, which the platform's git can't run yet"))
        if len(pos) > 1:
            raise Refused(_("notes {action} takes one object", action=rest[0]))
        return Call(kind, op=op, opts=opts, pos=pos, **base)
    table = {**OPTS[sub], **{n: 0 for n in INTERACTIVE.get(sub, ())}, **NEEDS_EDITOR.get(sub, {})}
    opts, pos = parse(args, table)
    for o, _v in opts:
        if o in INTERACTIVE.get(sub, ()):
            raise Refused(_("git {sub} {option} is interactive: write the patch and use git apply --cached",
                            sub=sub, option=o))
        if o in NEEDS_EDITOR.get(sub, {}):
            raise Refused(_("{option} opens an editor, which the platform's git can't run yet", option=o))
    names = [o for o, _v in opts]
    if sub == "commit":
        sources = {"-m", "--message", "-F", "--file", "-C", "--reuse-message", "--fixup"}
        for o, v in opts:
            if o == "--fixup" and ":" in (v or ""):
                raise Refused(_("--fixup={value} opens an editor, which the platform's git can't run yet", value=v))
        dry = {"--dry-run", "--short", "--porcelain", "--long"} & set(names)
        if editor and not dry and not sources & set(names) and not ("--amend" in names and "--no-edit" in names):
            raise Refused(_("this commit has no message, and your editor can't be run through the platform's git yet: "
                            "give it with -m or -F"))
    if sub == "gc" and pos:
        raise Refused(_("gc takes no arguments"))
    if sub == "hash-object" and "-w" not in names:
        return Call(IN_PLACE, **base)
    return Call(kind, op=op, opts=opts, pos=pos, **base)


def _config_checked(op, args, base):
    head = args
    if head and head[0] in ("set", "unset"):
        head = head[1:]
    opts, pos = parse(head, OPTS["config"])
    names = [o for o, _v in opts]
    if "--type" in names or "--bool" in names or "--int" in names or "--path" in names:
        raise Refused(_("the config op takes plain values"))
    if op == "config-unset":
        if len(pos) != 1:
            raise Refused(_("config --unset takes one key"))
    elif len(pos) != 2:
        raise Refused(_("config takes one key and one value"))
    return Call(CONFIG, op=op, opts=opts, pos=pos, **base)


def _remote_checked(op, args, base):
    opts, pos = parse(args, OPTS["remote"])
    want = {"remote-add": 3, "remote-set-url": 3, "remote-remove": 2}[op]
    if len(pos) != want:
        raise Refused(_("remote {action}: {n} arguments expected", action=pos[0] if pos else "", n=want - 1))
    name = pos[1]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name):
        raise Refused(_("{name} isn't a plain remote name", name=name))
    return Call(CONFIG, op=op, opts=opts, pos=pos, **base)


# ---------- slice b: the composed operations and the by-name P1 set ----------
# Whole under P1, by name (slice b): each checked by the broker (refs, B2) before it runs.
BY_NAME = ("branch", "tag", "update-ref", "symbolic-ref", "update-index", "read-tree", "write-tree")
COMPOSED_OPS = ("switch", "checkout", "reset", "restore", "merge", "rebase", "cherry-pick", "revert", "stash", "apply",
                "am", "rm", "mv", "pull-path", "fetch-path", "clone", "init", "worktree")
_PROGRESS = {"--progress": 0, "--no-progress": 0}
_QUIET = {"-q": 0, "--quiet": 0}
_STRATEGY = {"-s": 1, "--strategy": 1, "-X": 1, "--strategy-option": 1}
_SEQUENCE = {"--continue": 0, "--skip": 0, "--abort": 0, "--quit": 0}
COMPOSED_TABLES = {
    "switch": {"-c": 1, "--create": 1, "-C": 1, "--force-create": 1, "-d": 0, "--detach": 0, "-f": 0, "--force": 0,
               "--discard-changes": 0, "-t": 0, "--track": "=", "--no-track": 0, "--guess": 0, "--no-guess": 0,
               **_QUIET, **_PROGRESS},
    "checkout": {"-b": 1, "-B": 1, "--detach": 0, "-f": 0, "--force": 0, "-t": 0, "--track": "=", "--no-track": 0,
                 "--guess": 0, "--no-guess": 0, **_QUIET, **_PROGRESS},
    "reset": {"--soft": 0, "--mixed": 0, "--hard": 0, "--merge": 0, "--keep": 0, "--no-refresh": 0, "--refresh": 0,
              **_QUIET},
    "restore": {"-s": 1, "--source": 1, "-S": 0, "--staged": 0, "-W": 0, "--worktree": 0, **_QUIET, **_PROGRESS},
    "merge": {"--ff": 0, "--no-ff": 0, "--ff-only": 0, "--squash": 0, "--no-squash": 0, "--commit": 0,
              "--no-commit": 0, "-m": 1, "--message": 1, "-F": 1, "--file": 1, "--no-edit": 0, "-v": 0, "--verbose": 0,
              "--stat": 0, "-n": 0, "--no-stat": 0, "--abort": 0, "--continue": 0, "--quit": 0,
              "--allow-unrelated-histories": 0, "--no-verify": 0, "--verify": 0, **_STRATEGY, **_QUIET},
    "rebase": {"--onto": 1, "-v": 0, "--verbose": 0, "--stat": 0, "-n": 0, "--no-stat": 0, "--no-verify": 0,
               "--verify": 0, "--keep-base": 0, "--no-fork-point": 0, **_SEQUENCE, **_STRATEGY, **_QUIET},
    "cherry-pick": {"-x": 0, "--allow-empty": 0, "-s": 0, "--signoff": 0, "--strategy": 1, "-X": 1,
                    "--strategy-option": 1, **_SEQUENCE},
    "revert": {"--no-edit": 0, "-s": 0, "--signoff": 0, "--strategy": 1, "-X": 1, "--strategy-option": 1,
               **_SEQUENCE},
    "stash push": {"-m": 1, "--message": 1, **_QUIET},
    "stash pop": {"--index": 0, **_QUIET}, "stash apply": {"--index": 0, **_QUIET}, "stash drop": {**_QUIET},
    "stash create": {},
    "stash store": {"-m": 1, "--message": 1, **_QUIET}, "stash clear": {},
    "apply": {k: v for k, v in OPTS["apply"].items() if k not in ("--cached",)},
    "am": {"-s": 0, "--signoff": 0, "-k": 0, "--keep": 0, "--keep-cr": 0, "--no-keep-cr": 0,
           "--committer-date-is-author-date": 0, "--ignore-date": 0, "--whitespace": 1, "-p": 1, "-C": 1,
           "--directory": 1, "--exclude": 1, "--include": 1, **_QUIET},
    "rm": OPTS["rm"],
    "mv": {"-f": 0, "--force": 0, "-k": 0, "-n": 0, "--dry-run": 0, "-v": 0, "--verbose": 0},
    "clone": {"-b": 1, "--branch": 1, "-n": 0, "--no-checkout": 0, "--no-tags": 0, "--single-branch": 0,
              "--no-single-branch": 0, "-v": 0, "--verbose": 0, **_QUIET, **_PROGRESS},
    "init": {"-b": 1, "--initial-branch": 1, "--template": "=", **_QUIET},
    "pull-path": {"--rebase": "=", "-r": 0, "--no-rebase": 0, "--ff": 0, "--no-ff": 0, "--ff-only": 0, "--no-edit": 0,
                  "--no-tags": 0, "-v": 0, "--verbose": 0, "--stat": 0, "-n": 0, "--no-stat": 0, **_QUIET,
                  **_PROGRESS},
    "fetch-path": {"--no-tags": 0, "-v": 0, "--verbose": 0, "--no-write-fetch-head": 0, **_QUIET, **_PROGRESS},
    "worktree add": {"-b": 1, "-B": 1, "--detach": 0, "-f": 0, "--force": 0, "--no-checkout": 0, "--checkout": 0,
                     "--no-track": 0, "--no-guess-remote": 0, **_QUIET},
    "worktree remove": {"-f": 0, "--force": 0},
    "worktree prune": {"-n": 0, "--dry-run": 0, "-v": 0, "--verbose": 0},
    "branch": {"-d": 0, "-D": 0, "--delete": 0, "-f": 0, "--force": 0, "-m": 0, "-M": 0, "--move": 0, "-u": 1,
               "--set-upstream-to": 1, "--unset-upstream": 0, "-t": 0, "--track": "=", "--no-track": 0,
               "--create-reflog": 0, "-r": 0, "--remotes": 0, **_QUIET},
    "tag": {"-a": 0, "--annotate": 0, "-m": 1, "--message": 1, "-F": 1, "--file": 1, "-d": 0, "--delete": 0, "-f": 0,
            "--force": 0, "--no-sign": 0, "--cleanup": 1},
    "update-ref": {"-m": 1, "-d": 0, "--no-deref": 0, "--create-reflog": 0, "--stdin": 0, "-z": 0},
    "symbolic-ref": {"-m": 1, **_QUIET},
    "update-index": {"--add": 0, "--remove": 0, "--force-remove": 0, "--replace": 0, "--cacheinfo": 1,
                     "--index-info": 0, "--refresh": 0, "--really-refresh": 0, "-q": 0, "--chmod": 1,
                     "--assume-unchanged": 0, "--no-assume-unchanged": 0, "--skip-worktree": 0,
                     "--no-skip-worktree": 0, "--info-only": 0, "--stdin": 0, "-z": 0, "--ignore-missing": 0,
                     "--unmerged": 0, "--verbose": 0},
    "read-tree": {"-m": 0, "--reset": 0, "-i": 0, "--trivial": 0, "--aggressive": 0, "--prefix": "=", "--empty": 0,
                  "-n": 0, "--dry-run": 0, "-v": 0, "-q": 0},
    "write-tree": {"--missing-ok": 0, "--prefix": "="},
}
# the network reads (slice d): exact tables; the forms refused with their way are in NETWORK_REFUSED
NETWORK_TABLES = {
    "fetch-net": {"-q": 0, "--quiet": 0, "-v": 0, "--verbose": 0, "-t": 0, "--tags": 0, "-n": 0, "--no-tags": 0,
                  "-p": 0, "--prune": 0, "--no-prune": 0, "--no-write-fetch-head": 0, "--write-fetch-head": 0,
                  "--no-recurse-submodules": 0, **_PROGRESS},
    "pull-net": {**COMPOSED_TABLES["pull-path"], "--no-recurse-submodules": 0},
    "clone-net": {**COMPOSED_TABLES["clone"], "--no-recurse-submodules": 0},
    "ls-remote": {"--heads": 0, "-b": 0, "--branches": 0, "-t": 0, "--tags": 0, "--refs": 0, "--symref": 0, "-q": 0,
                  "--quiet": 0, "--exit-code": 0, "--get-url": 0},
}
NETWORK_REFUSED = {
    **{o: "shallow" for o in ("--depth", "--deepen", "--shallow-since", "--shallow-exclude", "--unshallow",
                              "--update-shallow", "--shallow-submodules")},
    **{o: "program" for o in ("--upload-pack", "--exec")},
    **{o: "submodules" for o in ("--recurse-submodules", "--recursive", "-j", "--jobs")},
    **{o: "remotes" for o in ("--all", "--multiple")},
    "--filter": "partial", "--sparse": "partial", "--refmap": "refmap", "-o": "option", "--server-option": "option",
    "--mirror": "layout", "--bare": "layout", "--separate-git-dir": "layout", "--reference": "layout",
    "--reference-if-able": "layout", "--shared": "layout", "-s": "layout", "--local": "layout", "-l": "layout",
    "--no-hardlinks": "layout", "--dissociate": "layout", "--template": "layout", "-c": "layout", "--config": "layout",
    "--update-head-ok": "layout", "--bundle-uri": "layout", "--origin": "origin",
    "-f": "force", "--force": "force", "--prune-tags": "force", "--refetch": "force", "--atomic": "force",
}


def network_refusal(what: str, option: str) -> str:
    return {
        "shallow": _("{option}: a shallow repo isn't served (the platform's git never writes shallow)", option=option),
        "program": _("{option} runs a program of the caller's on the other side", option=option),
        "submodules": _("{option}: submodules aren't served (the owner's decision)", option=option),
        "remotes": _("{option}: fetch one remote at a time", option=option),
        "partial": _("{option}: partial clones aren't served", option=option),
        "refmap": _("{option}: the platform's git names where fetched refs go", option=option),
        "option": _("{option}: server options aren't passed on", option=option),
        "layout": _("{option} isn't served: the platform makes the repo itself (a plain clone)", option=option),
        "origin": _("{option}: the remote of a clone is called origin", option=option),
        "force": _("{option} isn't served: name a + refspec for a forced update", option=option),
    }[what]


def network_checked(op: str, sub: str, args: list[str], base: dict) -> Call:
    """The network reads, parsed against their tables; the source (a remote's name or a URL) is the broker's to
    check (bin/git_network.py)."""
    table = NETWORK_TABLES[op]
    refusals = {o: w for o, w in NETWORK_REFUSED.items() if o not in table}
    opts, pos = parse(args, {**table, **{o: "=" for o in refusals}})   # refused whatever value follows
    for o, _v in opts:
        if o in refusals:
            raise Refused(network_refusal(refusals[o], o))
    if op == "clone-net" and not pos:
        raise Refused(_("clone needs a URL"))
    if op == "clone-net" and len(pos) > 2:
        raise Refused(_("clone takes a source and a folder"))
    if op == "pull-net" and len(pos) > 2:
        raise Refused(_("pull takes a remote and one branch"))
    return Call(NETWORK, op=op, opts=opts, pos=pos, **base)


# submodule update, the one submodule form served (as a no-op, git_broker.submodule_update): exactly what the pre-commit
# framework passes; any path, or another option, is refused
SUBMODULE_UPDATE = {"--init": 0, "--recursive": 0, "--depth": 1}


def submodule_checked(op: str, args: list[str], base: dict) -> Call:
    """`submodule update [--init] [--recursive] [--depth=<n>]` with no path (the rest is the broker's: it answers done
    only where there is no submodule)."""
    head = _before_dashdash(args)
    k = next(i for i, a in enumerate(head) if not a.startswith("-"))
    if k:
        raise Refused(_("submodules aren't served (the owner's decision)"))
    opts, pos = parse(args[k + 1:], SUBMODULE_UPDATE)
    if pos:
        raise Refused(_("submodules aren't served (the owner's decision)"))
    for o, v in opts:
        if o == "--depth" and not re.fullmatch(r"[1-9][0-9]{0,8}", v or ""):
            raise Refused(_("--depth takes a number"))
    return Call(SUBMODULE, op=op, opts=opts, pos=pos, **base)


# refused with the way said (git_allow's own words, never "unknown option")
COMPOSED_INTERACTIVE = {"checkout": ("-p", "--patch"), "restore": ("-p", "--patch"), "reset": ("-p", "--patch"),
                        "stash push": ("-p", "--patch")}
COMPOSED_REFUSED = {
    "rebase": {"-i": "interactive", "--interactive": "interactive", "--edit-todo": "interactive",
               "--autosquash": "interactive", "-x": "exec", "--exec": "exec", "-r": "merges",
               "--rebase-merges": "merges", "--root": "root", "--autostash": "autostash", "--update-refs": "update-refs",
               "--apply": "apply"},
    "am": {"-3": "3way", "--3way": "3way", "-i": "interactive", "--interactive": "interactive"},
    "merge": {"-e": "editor", "--edit": "editor", "--autostash": "autostash"},
    "cherry-pick": {"-e": "editor", "--edit": "editor", "-n": "no-commit", "--no-commit": "no-commit",
                    "-m": "mainline", "--mainline": "mainline"},
    "revert": {"-e": "editor", "--edit": "editor", "-n": "no-commit", "--no-commit": "no-commit",
               "-m": "mainline", "--mainline": "mainline"},
    "apply": {"--index": "index", "-3": "3way", "--3way": "3way", "--reject": "reject"},
    "switch": {"-m": "merge", "--merge": "merge", "--orphan": "orphan"},
    "checkout": {"-m": "merge", "--merge": "merge", "--orphan": "orphan", "--ours": "stage", "--theirs": "stage"},
    "update-index": {"--split-index": "file", "--no-split-index": "file", "--untracked-cache": "file",
                     "--fsmonitor": "file", "--index-version": "file"},
    "read-tree": {"-u": "materialise", "--index-output": "file"},
}


def composed_refusal(what: str, option: str) -> str:
    return {
        "interactive": _("{option}: interactive rebase and am need the editor callback (a later step of the git "
                         "broker)", option=option),
        "exec": _("{option} runs commands, which the platform's git never does", option=option),
        "merges": _("{option} isn't composed: rebase one line of history", option=option),
        "root": _("{option} isn't composed: name an upstream", option=option),
        "autostash": _("{option} isn't composed: stash, then run it, then pop", option=option),
        "update-refs": _("{option} isn't composed: move each branch yourself", option=option),
        "apply": _("{option}: only the merge backend is composed", option=option),
        "3way": _("{option}: a 3-way am or apply isn't composed (apply the patch to its own base and merge)",
                  option=option),
        "editor": _("{option} opens an editor, which the platform's git can't run yet", option=option),
        "no-commit": _("{option} isn't composed: let it commit, then reset --soft HEAD~1", option=option),
        "mainline": _("{option} isn't composed: a merge commit isn't picked or reverted", option=option),
        "index": _("{option}: apply to the index with git apply --cached, then to the worktree with git apply",
                   option=option),
        "reject": _("{option} writes .rej files beside the worktree's files: apply it whole or not at all",
                    option=option),
        "merge": _("{option} isn't composed: commit or stash the local changes first", option=option),
        "orphan": _("{option} isn't composed: create the branch from a commit", option=option),
        "stage": _("{option} isn't composed: use git restore --source with the commit", option=option),
        "file": _("{option} writes a file of git's beside the index, which the platform's git doesn't",
                  option=option),
        "materialise": _("{option} writes the worktree: use git checkout or git reset --hard", option=option),
    }[what]


def is_path(arg: str) -> bool:
    """A repo argument naming a folder or file (a path, served in slice b) rather than a URL or a remote's name (slice
    d): absolute, ./ or ../, or holding a / without a scheme or an scp-like host."""
    if "://" in arg or re.match(r"^[^/]+:", arg):
        return False
    return arg in (".", "..") or arg.startswith(("/", "./", "../")) or "/" in arg


def _positionals(sub: str, args: list[str]) -> list[str]:
    """The positionals of a call, skipping the values of options that take one (best effort, for the class only: the
    call is parsed exactly afterwards)."""
    table = COMPOSED_TABLES.get(f"{sub}-path") or COMPOSED_TABLES.get(sub) or {}
    pos, i = [], 0
    while i < len(args):
        a = args[i]
        i += 1
        if a in ("--", "--end-of-options"):
            return pos + args[i:]
        if a.startswith("-") and a != "-":
            if table.get(a) == 1 and "=" not in a:
                i += 1
            continue
        pos.append(a)
    return pos


def _action(sub: str, args: list[str]) -> tuple[str, list[str]]:
    """stash's and worktree's action and the arguments after it (stash without one is push)."""
    head = _before_dashdash(args)
    k = next((i for i, a in enumerate(head) if not a.startswith("-")), None)
    if k is None:
        if sub == "stash":
            return "push", args
        raise Refused(_("git worktree needs an action"))
    return args[k], args[:k] + args[k + 1:]


def composed_checked(kind: str, op: str, sub: str, args: list[str], editor: bool, base: dict) -> Call:
    """Slice b's forms, parsed against their tables: (kind, op, options, positionals); the broker checks the rest."""
    key = op
    rest = args
    if op in ("stash", "worktree"):
        action, rest = _action(sub, args)
        if action == "save":
            raise Refused(_("git stash save is the old spelling: use git stash push -m"))
        key = f"{op} {action}"
        if key not in COMPOSED_TABLES:
            raise Refused(_("git {sub} {action} isn't in the allowlist", sub=sub, action=action))
    inter = COMPOSED_INTERACTIVE.get(key, ())
    refusals = COMPOSED_REFUSED.get(key, {})
    table = {**COMPOSED_TABLES[key], **{n: 0 for n in inter}, **{n: 0 for n in refusals}}
    opts, pos = parse(rest, table)
    for o, _v in opts:
        if o in inter:
            raise Refused(_("git {sub} {option} is interactive: write the patch and use git apply --cached",
                            sub=sub, option=o))
        if o in refusals:
            raise Refused(composed_refusal(refusals[o], o))
    names = {o for o, _v in opts}
    if op == "init":
        for o, v in opts:
            if o == "--template" and v != "":
                raise Refused(_("--template is served only empty (--template=): the platform makes the repo without "
                                "a template"))
    if op == "tag" and names & {"-a", "--annotate"} and not names & {"-m", "--message", "-F", "--file"}:
        raise Refused(_("tag -a without -m opens an editor, which the platform's git can't run yet"))
    if op == "update-index":
        for o, v in opts:
            if o == "--cacheinfo" and v is not None and v.count(",") != 2:
                raise Refused(_("--cacheinfo takes <mode>,<object>,<path> as one argument"))
    if op == "checkout" and ("--" in rest or _checkout_paths(pos)):
        key = "checkout-paths"
    if key.startswith("stash ") or key.startswith("worktree "):
        op = key
    return Call(kind, op=key if key == "checkout-paths" else op, opts=opts, pos=pos, **base)


def _checkout_paths(pos: list[str]) -> bool:
    """checkout with more than one positional names paths (the first is then the commit): a lone positional is a
    branch or a commit (git's own guess, a path of that name, isn't made: `checkout -- <path>` says it)."""
    return len(pos) > 1


def message(call: Call) -> str:
    """What the caller is told when nothing runs (exit 2)."""
    return _("git: can't be done here ({why}); nothing was run", why=call.reason)
