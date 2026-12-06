#!/bin/sh -c exec${IFS}"${0%/*}/py"${IFS}"$0"${IFS}"$@"
"""The git broker service (docs/design/git-broker.md, step 6; the library and its protocol: bin/git_broker.py), declared
in the sandbox module (modules/sandbox.yaml, beside cap-runner; open point 12).

  git-broker.py        bind every switched-on project's two sockets, follow the registry, serve until stopped
                       (SIGTERM, SIGINT)
A start that can't serve (a system whose sandbox can't fence git dirs, Linux's Landlock; hooks that can't be checked;
another broker serving this platform) binds nothing and doesn't exit: it says why, then tries again every RETRY_S,
saying so again only when the reason changes, so keepalive never restarts it in a loop (step 6c).
When the checkout's commit has moved on (code_watch; docs/design/service-code.md D3) it exits at the first rescan with
no call running, and the service manager starts the new code; callers meanwhile fail closed ("can't be reached").
"""
from __future__ import annotations

import pathlib
import signal
import sys
import threading

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import code_watch  # noqa: E402
import git_broker  # noqa: E402

# platform modules the broker imports inside functions: imported at start (code_watch.preload; service-code.md D4)
PRELOAD = ("commit_title", "conformance", "git_compose", "git_fence", "git_network", "git_remote", "isolation",
           "memory_paths", "policy", "project_git", "registry", "runtime_ports", "runtime_store", "seatbelt")


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__)
        return 0 if argv[0] in ("-h", "--help") else 2
    git_broker.raise_nofile()   # launchd's default soft limit (256) is a few dozen calls
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_a: stop.set())
    watch = code_watch.Watch("git-broker")
    code_watch.preload(PRELOAD)
    said = None
    while not stop.is_set():
        if watch.stale():   # the new code is started by the service manager
            return 0
        broker = git_broker.Broker()
        try:
            broker.start()
        except Exception as e:   # noqa: BLE001 (an Answer, or anything else: never an exit restarted in a loop)
            broker.close()
            why = str(e) if isinstance(e, git_broker.Answer) else f"{type(e).__name__}: {e}"
            if why != said:
                print(why, file=sys.stderr, flush=True)
                said = why
            stop.wait(git_broker.RETRY_S)
            continue
        if said is not None:
            print(git_broker.serving_text(), file=sys.stderr, flush=True)
            said = None
        try:
            broker.serve(stop, watch)
            if not stop.is_set():
                return 0   # the code moved on and nothing was running
        finally:
            broker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
