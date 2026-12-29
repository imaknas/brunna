"""Copies bytes between stdin/stdout and one unix socket, nothing else: what a coding agent inside a wall starts as its tool
server, while the real one (bin/export_server.py) is outside it (docs/design/runtime-antigravity.md A3). Started by the
platform's Python in isolated mode with the socket's path as its only argument, which the agent can't choose. It names no
project, folder or tool. Standard library only.
"""
import os
import socket
import sys
import threading


def main() -> int:
    folder, name = os.path.split(sys.argv[1])
    os.chdir(folder)   # a socket's path may hold about 100 bytes: the name alone always fits
    s = socket.socket(socket.AF_UNIX)
    s.connect(name)

    def up():
        while (d := os.read(0, 1 << 16)):
            s.sendall(d)
        s.shutdown(socket.SHUT_WR)
    threading.Thread(target=up, daemon=True).start()
    while (d := s.recv(1 << 16)):
        while d:
            d = d[os.write(1, d):]
    return 0


if __name__ == "__main__":
    sys.exit(main())
