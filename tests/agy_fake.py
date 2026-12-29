"""A stand-in agy for tests: it says what the real 1.6.5 says with --output-format stream-json (measured 12-29), and can use the
run's tool server as the real one does: started from mcp_config.json, spoken to over stdio."""
import pathlib
import sys

SCRIPT = r'''#!{python}
import json, os, pathlib, subprocess, sys, time
A = {conf!r}
home = pathlib.Path(os.environ["HOME"])
if "--version" in sys.argv:
    print("1.6.5"); sys.exit(0)
brief = sys.stdin.read()
state = home / ".gemini" / "antigravity-cli"
(state / "brain" / "c1").mkdir(parents=True, exist_ok=True)
(state / "brain" / "c1" / "t.txt").write_text(brief)
(state / "conversation_summaries.db").write_text(brief)
def say(**k): print(json.dumps(k), flush=True)
if A.get("note"):
    pathlib.Path(A["note"]).write_text(json.dumps({{"argv": sys.argv[1:], "env": dict(os.environ), "brief": brief, "cwd": os.getcwd()}}))
if A.get("before"):
    say(status="ERROR", error=A["before"], finished_reason="error"); sys.exit(1)
say(event="init", init={{"model": "gemini-fake", "tools": []}})
if A.get("sleep"):
    time.sleep(A["sleep"])
text = A.get("answer", "")
if A.get("calls"):
    s = json.loads((home / ".gemini" / "config" / "mcp_config.json").read_text())["mcpServers"]["project"]
    p = subprocess.Popen([s["command"], *s["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    def ask(i, method, **params):
        p.stdin.write(json.dumps({{"jsonrpc": "2.0", "id": i, "method": method, "params": params}}) + "\n"); p.stdin.flush()
        return json.loads(p.stdout.readline())
    ask(0, "initialize", protocolVersion="2025-06-18")
    got = [ask(i, "tools/call", name=n, arguments=a)["result"]["content"][0]["text"] for i, (n, a) in enumerate(A["calls"], 1)]
    p.stdin.close(); p.wait()
    text = json.dumps(got)
r = {{"status": A.get("status", "SUCCESS"), "response": text, "conversation_id": "c1", "num_turns": 3,
     "usage": {{"input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 2}}}}
if A.get("reason"): r["finished_reason"] = A["reason"]
if A.get("error"): r["error"] = A["error"]
if not A.get("cut"): say(event="result", result=r)
sys.exit(A.get("code", 0))
'''


def write(folder, **conf) -> pathlib.Path:
    exe = pathlib.Path(folder) / "bin" / "agy"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text(SCRIPT.format(python=sys.executable, conf=conf))
    exe.chmod(0o755)
    return exe


def sign_in(home) -> pathlib.Path:
    f = pathlib.Path(home) / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("contract-token")
    return f


def gone(test, pid: int) -> None:
    """The process ends within ten seconds (init may take a moment to reap it)."""
    import os
    import time
    for _i in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    test.fail(f"process {pid} still runs")
