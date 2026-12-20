#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""Reads and writes a project's files for a confined run whose agent has none of its own (docs/design/run-rule-tools.md): the
platform's run server (bin/mcp_server.py, through bin/run_tools.py) starts it once per call, as the project: in the
sandbox of the project's own jobs where it is sandboxed, as the user otherwise.

Standard library and nofollow.py only: inside a sandbox the registry and the settings can't be read, so what is refused
is computed outside, before the model acts, and handed in. This keeps the rules; the sandbox is the second wall.

  run_files.py < request     one JSON object on stdin: {op, args, folder, refused, write?, limit_s}; one JSON object on stdout:
                             {"text": …} or {"why": <a code below>, …}. Nothing else is an answer.

ops: read_file {path, offset?, limit?}, find_files {pattern, path?}, search_files {pattern, path?, files?}; and where the run's
rules name a file to write, edit_file {path, old_text, new_text, all?} and write_file {path, content}, with the request's
write: {patterns (relative to the folder; the path must match one whole), paths and names as refused's, never written though
they may be read, notes_only: of the notes folder nothing but the notes}.

refused (Refused): what the run never reads, whatever the project's sandbox would let it:
  paths   absolute paths, resolved: each and everything under it
  names   relative patterns ("conf/key.txt", ".env*"), each matched at any depth: the entry and everything under it
A name is compared as it is in its folder, never as it was asked for, so no spelling the volume opens as another gets past;
and folded (fold), since a volume that ignores case keeps .GIT as git's own.
"""
from __future__ import annotations

import fnmatch
import json
import os
import pathlib
import re
import resource
import signal
import stat
import sys
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import nofollow  # noqa: E402

TOOLS = ("read_file", "find_files", "search_files")
EDITS = ("edit_file", "write_file")
FILE_MAX = 4 << 20        # a file larger than this is not read
OUT_MAX = 60_000          # characters of one answer
LINE_MAX = 400            # characters of one matching line shown
FOUND_MAX = 500           # paths or lines of one answer
ENTRIES_MAX = 200_000     # files and folders one search looks at
# folders of made or downloaded files, which a search goes into only when its path names one
MADE = frozenset({"node_modules", ".venv", "venv", "__pycache__"})
# a linked checkout inside the folder (a .git file: an agent's worktree, a submodule) likewise, but for the notes' own
NOTES = ".agent-memory"
# what a volume may drop from a name when it compares it (HFS+ ignores these, as git's own check of .git knows)
IGNORED = dict.fromkeys([*range(0x200c, 0x2010), *range(0x202a, 0x202f), *range(0x206a, 0x2070), 0xfeff])


class No(Exception):
    """Why a call isn't done, as a code and its values; the server says it in words."""

    def __init__(self, why: str, **values):
        super().__init__(why)
        self.why, self.values = why, values


def fold(name: str) -> str:
    """name as a volume that ignores case and Unicode form compares it (the long s is an s)."""
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name.translate(IGNORED)).casefold())


def components(path: str) -> tuple[str, ...]:
    return tuple(p for p in str(path).split("/") if p not in ("", "."))


def under(path, top) -> bool:
    """Whether path is top or below it, as a volume that ignores case would tell."""
    a, b = (tuple(map(fold, components(str(p)))) for p in (path, top))
    return a[:len(b)] == b


class Refused:
    """What a run doesn't read under its folder. Both lists are compared folded (fold)."""

    def __init__(self, folder: str, paths=(), names=()):
        self.base = components(folder)
        self.paths = [tuple(map(fold, components(p))) for p in paths]
        self.names = [tuple(map(fold, components(n))) for n in names]

    def hit(self, parts) -> bool:
        """Whether the entry at parts (under the folder) is refused, or is under one that is. A name that matches wholly
        in the folder's own path says nothing: the folder was given."""
        full = tuple(map(fold, (*self.base, *parts)))
        if any(full[:len(p)] == p for p in self.paths):
            return True
        for pat in self.names:
            for i in range(max(0, len(self.base) - len(pat) + 1), len(full) - len(pat) + 1):
                if all(fnmatch.fnmatchcase(full[i + k], g) for k, g in enumerate(pat)):
                    return True
        return False


def asked(path) -> tuple[str, ...]:
    """The parts of a path a call names, relative to the run's folder ("" and "." are the folder itself)."""
    if not isinstance(path, str) or "\0" in path:
        raise No("path")
    if path.startswith(("/", "~")):
        raise No("outside", path=path)
    parts = components(path)
    if ".." in parts:
        raise No("outside", path=path)
    return parts


def same(a: str, b: str) -> bool:
    return unicodedata.normalize("NFC", a) == unicodedata.normalize("NFC", b)


def opened(folder: str, parts, refused: Refused) -> int:
    """A descriptor of the folder at parts, one component at a time, no link followed; each is taken only by the name its
    folder lists, and refused as that name."""
    fd = os.open(folder, nofollow.DIR | os.O_CLOEXEC)
    try:
        done = ()
        for p in parts:
            name = listed(fd, p, done, refused)
            try:
                nfd = os.open(name, nofollow.DIR | nofollow.FLAGS, dir_fd=fd)
            except OSError:
                raise No("not-folder", path="/".join((*done, name)), link=is_link(fd, name)) from None
            os.close(fd)
            fd, done = nfd, (*done, name)
        return fd
    except BaseException:
        os.close(fd)
        raise


def listed(fd: int, name: str, above, refused: Refused) -> str:
    """The name's entry in an open folder, by its own spelling."""
    path = "/".join((*above, name))
    if refused.hit((*above, name)):
        raise No("refused", path=path)
    try:
        got = next((e for e in os.listdir(fd) if same(e, name)), None)
    except OSError as e:
        raise No("error", path=path, error=e.strerror) from None
    if got is None:
        raise No("missing", path=path)
    if refused.hit((*above, got)):
        raise No("refused", path=path)
    return got


def is_link(fd: int, name: str) -> bool:
    try:
        return stat.S_ISLNK(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode)
    except OSError:
        return False


def content(fd: int, name: str, path: str) -> bytes:
    """A regular file's bytes, opened in its open folder; no link followed, no FIFO waited on."""
    try:
        f = os.open(name, os.O_RDONLY | os.O_NONBLOCK | nofollow.FLAGS, dir_fd=fd)
    except OSError as e:
        if is_link(fd, name):
            raise No("link", path=path) from None
        raise No("error", path=path, error=e.strerror) from None
    st = os.fstat(f)
    if not stat.S_ISREG(st.st_mode):
        os.close(f)
        raise No("folder" if stat.S_ISDIR(st.st_mode) else "not-file", path=path)
    if st.st_nlink > 1:   # its other name may be one that is refused, and can't be told from here
        os.close(f)
        raise No("names", path=path)
    with os.fdopen(f, "rb") as fh:
        if st.st_size > FILE_MAX:
            raise No("too-large", path=path, size=st.st_size, most=FILE_MAX)
        data = fh.read(FILE_MAX + 1)
    if len(data) > FILE_MAX:
        raise No("too-large", path=path, size=len(data), most=FILE_MAX)
    return data


def number(args: dict, key: str, default: int) -> int:
    v = args.get(key)
    if v is None:
        return default
    if not isinstance(v, int) or isinstance(v, bool) or v < 1:
        raise No("number", key=key)
    return v


def read_file(folder: str, refused: Refused, args: dict) -> dict:
    parts = asked(args.get("path"))
    if not parts:
        raise No("folder", path=".")
    path = "/".join(parts)
    start, count = number(args, "offset", 1), number(args, "limit", 1 << 30)
    fd = opened(folder, parts[:-1], refused)
    try:
        data = content(fd, listed(fd, parts[-1], parts[:-1], refused), path)
    finally:
        os.close(fd)
    if b"\0" in data:
        raise No("binary", path=path)
    lines = data.decode("utf-8", "replace").splitlines(keepends=True)
    out, n = [], 0
    for line in lines[start - 1:start - 1 + count]:
        if n + len(line) > OUT_MAX:
            if not out:   # one line longer than an answer: its start, said
                return {"text": line[:OUT_MAX], "cut": "line", "line": start, "of": len(lines)}
            break
        out.append(line)
        n += len(line)
    last = start - 1 + len(out)
    more = last < len(lines)
    return {"text": "".join(out), **({"cut": "lines", "from": start, "to": last, "of": len(lines)} if more or start > 1 else {})}


def glob_regex(pattern: str, anywhere: bool = True) -> re.Pattern:
    """A file pattern over a path under the folder searched: * and ? stay in one name, ** crosses folders, {a,b} is either;
    one with no / is a name at any depth (anywhere: not in a rule, which is read as it is written)."""
    if not isinstance(pattern, str) or not pattern or len(pattern) > 500:
        raise No("pattern")
    parts = asked(pattern)
    if not parts:
        raise No("pattern")
    if len(parts) == 1 and anywhere:
        parts = ("**", *parts)
    parts = [p for i, p in enumerate(parts) if p != "**" or parts[i + 1:i + 2] != ("**",)]   # a run of them is one
    out = ""
    for i, p in enumerate(parts):
        last = i == len(parts) - 1
        out += (".*" if last else "(?:[^/]+/)*") if p == "**" else name_regex(p) + ("" if last else "/")
    return re.compile(out, re.S)


def name_regex(p: str) -> str:
    """One name of a file pattern. Braces that hold no comma or aren't closed are themselves; so is everything else."""
    out, i = "", 0
    while i < len(p):
        c, end = p[i], p.find("}", i)
        if c == "*":
            while p[i + 1:i + 2] == "*":   # a run of them is one: two unbounded repeats side by side take for ever (what still does, main's alarm ends)
                i += 1
            out += "[^/]*"
        elif c == "?":
            out += "[^/]"
        elif c == "{" and "," in p[i:end if end > 0 else i]:
            out += "(?:" + "|".join(name_regex(x) for x in p[i + 1:end].split(",")) + ")"
            i = end
        else:
            out += re.escape(c)
        i += 1
    return out


def walk(folder: str, refused: Refused, parts):
    """(an open folder, its files' names, its path) under parts, what read_file would refuse left out, links left out, in
    order. Ends with a None when ENTRIES_MAX was reached."""
    top = opened(folder, parts, refused)
    seen = 0
    try:
        for root, dirs, files, fd in os.fwalk(".", dir_fd=top, follow_symlinks=False):
            here = (*parts, *components(root))
            if here != tuple(parts) and here[-1] != NOTES and ".git" in files:
                dirs[:] = []
                continue
            seen += len(dirs) + len(files)
            if seen > ENTRIES_MAX:
                yield None
                return
            dirs[:] = sorted(d for d in dirs if d not in MADE and not refused.hit((*here, d)) and not is_link(fd, d))
            yield fd, sorted(f for f in files if not refused.hit((*here, f))), here
    finally:
        os.close(top)


def find_files(folder: str, refused: Refused, args: dict) -> dict:
    want, parts = glob_regex(args.get("pattern")), asked(args.get("path") or "")
    found, size, cut = [], 0, None
    for step in walk(folder, refused, parts):
        if step is None:
            cut = "entries"
            break
        fd, files, here = step
        for f in files:
            if want.fullmatch("/".join((*here[len(parts):], f))) and not is_link(fd, f):
                path = "/".join((*here, f))
                if len(found) == FOUND_MAX or size + len(path) > OUT_MAX:
                    cut = "found"
                    break
                found.append(path)
                size += len(path) + 1
        if cut:
            break
    return {"text": "\n".join(found), **({"cut": cut, "n": len(found)} if cut else {})}


def search_files(folder: str, refused: Refused, args: dict) -> dict:
    pattern = args.get("pattern")
    if not isinstance(pattern, str) or not pattern or len(pattern) > 1000:
        raise No("pattern")
    try:
        want = re.compile(pattern)
    except (re.error, RecursionError, OverflowError) as e:
        raise No("regex", error=str(e)) from None
    files_like = glob_regex(args["files"]) if args.get("files") else None
    parts = asked(args.get("path") or "")
    found, size, cut = [], 0, None
    for step in list_one(folder, refused, parts) or walk(folder, refused, parts):
        if step is None:
            cut = "entries"
            break
        fd, files, here = step
        for f in files:
            path = "/".join((*here, f))
            if files_like and not files_like.fullmatch("/".join((*here[len(parts):], f))):
                continue
            try:
                data = content(fd, f, path)
            except No:   # a link, a FIFO, a file too large: as if it weren't there
                continue
            if b"\0" in data[:8192]:
                continue
            for i, line in enumerate(data.decode("utf-8", "replace").splitlines(), 1):
                if want.search(line):
                    row = f"{path}:{i}:{line[:LINE_MAX]}"
                    if len(found) == FOUND_MAX or size + len(row) > OUT_MAX:
                        cut = "found"
                        break
                    found.append(row)
                    size += len(row) + 1
            if cut:
                break
        if cut:
            break
    return {"text": "\n".join(found), **({"cut": cut, "n": len(found)} if cut else {})}


def place(folder: str, refused: Refused, write: dict, path) -> tuple[tuple[str, ...], os.stat_result | None]:
    """Where a call writes: (the path's parts as the volume has them, the file there or None). A folder on the way that isn't
    there is made by the write; one spelled otherwise there is named instead of written through."""
    parts = asked(path)
    if not parts:
        raise No("folder", path=".")
    shown = "/".join(parts)
    if any(ord(c) < 32 or 0xd800 <= ord(c) < 0xe000 for c in shown):
        raise No("path")
    kept = Refused(folder, write["paths"], write["names"])
    mine = [i for i, p in enumerate(parts) if fold(p) == NOTES]
    if refused.hit(parts):
        raise No("refused", path=shown)
    if kept.hit(parts) or write["notes_only"] and any(parts[i + 1:i + 2] != ("memory",) or len(parts) < i + 3 for i in mine):
        raise No("kept", path=shown)
    if not any(glob_regex(p, anywhere=False).fullmatch(shown) for p in write["patterns"]):
        raise No("rule", path=shown, rules=write["patterns"])
    fd, got = os.open(folder, nofollow.DIR | os.O_CLOEXEC), ()
    try:
        for i, p in enumerate(parts):
            there = os.listdir(fd)
            # a folder holding a HEAD may be a git folder, whatever it is called: a config written beside it runs commands
            if any(fold(e) == "head" for e in there):
                raise No("kept", path=shown)
            name = next((e for e in there if same(e, p)), None)
            if name is None:
                if (other := next((e for e in there if fold(e) == fold(p)), None)):
                    raise No("spelling", path=shown, name=other)
                return (*got, *parts[i:]), None
            got = (*got, name)
            if i == len(parts) - 1:
                return got, os.stat(name, dir_fd=fd, follow_symlinks=False)
            try:
                nfd = os.open(name, nofollow.DIR | nofollow.FLAGS, dir_fd=fd)
            except OSError:
                raise No("not-folder", path="/".join(got), link=is_link(fd, name)) from None
            os.close(fd)
            fd = nfd
    finally:
        os.close(fd)


def put(folder: str, parts, st, data: bytes) -> None:
    if len(data) > FILE_MAX:
        raise No("too-large", path="/".join(parts), size=len(data), most=FILE_MAX)
    nofollow.replace(folder, "/".join(parts), data, stat.S_IMODE(st.st_mode) if st else None)


def current(folder: str, refused: Refused, parts) -> bytes:
    fd = opened(folder, parts[:-1], refused)
    try:
        return content(fd, parts[-1], "/".join(parts))
    finally:
        os.close(fd)


def text_of(args: dict, key: str) -> str:
    v = args.get(key)
    if not isinstance(v, str):
        raise No("text", key=key)
    try:
        v.encode()
    except UnicodeEncodeError:
        raise No("text", key=key) from None
    return v


def write_file(folder: str, refused: Refused, args: dict, write: dict) -> dict:
    data = text_of(args, "content").encode()
    parts, st = place(folder, refused, write, args.get("path"))
    if st is not None:
        current(folder, refused, parts)   # a regular file of one name, or it isn't replaced
    put(folder, parts, st, data)
    return {"text": "", "wrote": "/".join(parts), "new": st is None}


def edit_file(folder: str, refused: Refused, args: dict, write: dict) -> dict:
    old, new = text_of(args, "old_text"), text_of(args, "new_text")
    parts, st = place(folder, refused, write, args.get("path"))
    path = "/".join(parts)
    if st is None:
        raise No("missing", path=path)
    if not old or old == new:
        raise No("nothing", path=path)
    try:
        text = current(folder, refused, parts).decode()
    except UnicodeDecodeError:
        raise No("binary", path=path) from None
    n = text.count(old)
    if (size := len(text.encode()) + n * (len(new.encode()) - len(old.encode()))) > FILE_MAX:   # before it is made
        raise No("too-large", path=path, size=size, most=FILE_MAX)
    if n == 0:
        raise No("absent", path=path)
    if n > 1 and args.get("all") is not True:
        raise No("several", path=path, n=n)
    put(folder, parts, st, text.replace(old, new).encode())
    return {"text": "", "edited": path, "n": n}


def list_one(folder: str, refused: Refused, parts):
    """The one file a search's path names, as walk's step; None when it names a folder."""
    if not parts:
        return None
    fd = opened(folder, parts[:-1], refused)
    name = listed(fd, parts[-1], parts[:-1], refused)
    if stat.S_ISREG(os.stat(name, dir_fd=fd, follow_symlinks=False).st_mode):
        return [(fd, [name], parts[:-1])]   # the process ends with this call: the descriptor goes with it
    os.close(fd)
    return None


OPS = {"read_file": read_file, "find_files": find_files, "search_files": search_files}
WRITING = {"edit_file": edit_file, "write_file": write_file}


def answer(req: dict) -> dict:
    """One request's answer; what a call may not do is an answer too ({"why": …})."""
    folder = req["folder"]
    refused = Refused(folder, req["refused"]["paths"], req["refused"]["names"])
    try:
        if req["op"] in WRITING:
            return WRITING[req["op"]](folder, refused, req["args"], req["write"])
        return OPS[req["op"]](folder, refused, req["args"])
    except No as e:
        return {"why": e.why, **e.values}
    except (OSError, ValueError) as e:
        e = e if isinstance(e, OSError) else OSError(str(e))
        return {"why": "error", "path": str((req["args"] or {}).get("path") or "."), "error": e.strerror or str(e)}


def main() -> int:
    req = json.loads(sys.stdin.buffer.read())
    # a pattern the model wrote can take for ever: the signal's own action ends the process, which nothing in it delays
    signal.signal(signal.SIGALRM, signal.SIG_DFL)
    signal.alarm(int(req["limit_s"]))
    try:   # a walk holds one folder open per level, and the limit it starts with may be 256
        hard = resource.getrlimit(resource.RLIMIT_NOFILE)[1]
        resource.setrlimit(resource.RLIMIT_NOFILE, (4096 if hard == resource.RLIM_INFINITY else min(4096, hard), hard))
    except (OSError, ValueError):
        pass
    sys.stdout.write(json.dumps(answer(req)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
