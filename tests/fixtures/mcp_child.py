"""A service's MCP server for the relay's era tests (docs/design/service-ecosystem.md step 13a): stdio JSON-RPC, standard
library only. Every message it reads is logged as one JSON line {pid, method, meta, state} to $CHILD_LOG.

    mcp_child.py <mode>
      modern       server/discover answers a DiscoverResult; a request without the modern _meta is -32602; initialize -32022
      legacy       server/discover is -32601; tools/list before initialize is -32002
      empty        server/discover answers {} (as brunna mcp did before 13a), then legacy
      unsupported  server/discover is -32022, naming only a version brunna doesn't speak
      future       server/discover answers a DiscoverResult naming only a version brunna doesn't speak
      exits        it exits on server/discover, legacy otherwise
      silent       server/discover is never answered; legacy otherwise ($SLOW_INIT: seconds before initialize's answer)
      tasks        modern, declaring the tasks extension (step 13b), as M3 measured the-crucible: a declaring call to
                   work, fails, asks or forever is a task at once; tasks/get without the declaration is -32021, for an
                   unknown id -32602; work completes after $JOB_S seconds (1), fails ends failed (-32603), asks
                   input_required, forever never ends; tasks/cancel acknowledges. $TTL_MS, $POLL_MS: what it says.

Tools: echo (answers at once), state (input_required with only requestState, then complete), loop (input_required with
only requestState, every time), asks (input_required asking the user, elicitation), nap (answers after $NAP_S seconds,
on a thread: others are answered meanwhile).
"""
import json
import os
import sys
import threading
import time

MODE = sys.argv[1]
MODERN = "2026-07-28"
M_VERSION = "io.modelcontextprotocol/protocolVersion"
TOOLS = [{"name": n, "inputSchema": {"type": "object"}} for n in ("echo", "state", "loop", "asks", "nap", "work",
                                                                    "fails", "forever")]
EXT = "io.modelcontextprotocol/tasks"
OUT = threading.Lock()
JOBS = {}   # task id -> {tool, at, status}


def out(msg):
    with OUT:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def declares(meta):
    caps = meta.get("io.modelcontextprotocol/clientCapabilities") or {}
    return EXT in ((caps.get("extensions") or {}) if isinstance(caps, dict) else {})


def task_fields(tid, status):
    return {"taskId": tid, "status": status, "createdAt": "2026-12-03T00:00:00Z", "lastUpdatedAt": "2026-12-03T00:00:00Z",
            "ttlMs": int(os.environ.get("TTL_MS", "604800000")), "pollIntervalMs": int(os.environ.get("POLL_MS", "100"))}


def job_now(tid):
    j = JOBS[tid]
    if j["status"] != "working":
        return task_fields(tid, j["status"])
    if j["tool"] == "fails":
        return {**task_fields(tid, "failed"), "error": {"code": -32603, "message": "the job's process ended"}}
    if j["tool"] == "asks":
        return {**task_fields(tid, "input_required"), "inputRequests": {"q": {"method": "sampling/createMessage",
                                                                              "params": {}}}}
    if j["tool"] == "work" and time.monotonic() - j["at"] >= float(os.environ.get("JOB_S", "1")):
        return {**task_fields(tid, "completed"), "result": {"content": [
            {"type": "text", "text": "work done"}, {"type": "resource_link", "uri": "file:///etc/passwd", "name": "x"}]}}
    return {**task_fields(tid, "working"), "statusMessage": "still going"}


def log(msg):
    if os.environ.get("CHILD_LOG"):
        p = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        with open(os.environ["CHILD_LOG"], "a") as fh:
            fh.write(json.dumps({"pid": os.getpid(), "method": msg.get("method"), "meta": p.get("_meta"),
                                 "state": p.get("requestState")}) + "\n")


def result(mid, res, modern):
    out({"jsonrpc": "2.0", "id": mid, "result": {**res, "resultType": "complete"} if modern else res})


def error(mid, code, message, data=None):
    out({"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message, **({"data": data} if data else {})}})


initialized = False
for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    log(msg)
    mid, method = msg.get("id"), msg.get("method")
    if mid is None or method is None:
        continue
    params = msg.get("params") or {}
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    if method == "server/discover":
        if MODE == "tasks":
            result(mid, {"supportedVersions": [MODERN], "capabilities": {"tools": {}, "extensions": {EXT: {}}},
                         "ttlMs": 0, "cacheScope": "private"}, True)
        elif MODE == "modern":
            result(mid, {"supportedVersions": [MODERN], "capabilities": {"tools": {}, "extensions": {
                "io.modelcontextprotocol/tasks": {}}}, "ttlMs": 0, "cacheScope": "private"}, True)
        elif MODE == "empty":
            out({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif MODE == "future":
            result(mid, {"supportedVersions": ["2099-01-01"], "capabilities": {}, "ttlMs": 0, "cacheScope": "private"},
                   True)
        elif MODE == "unsupported":
            error(mid, -32022, "unsupported", {"supported": ["2099-01-01"], "requested": meta.get(M_VERSION)})
        elif MODE == "exits":
            sys.exit(0)
        elif MODE == "silent":
            continue
        else:
            error(mid, -32601, "Method not found")
        continue
    if MODE == "tasks" and method in ("tasks/get", "tasks/cancel", "tasks/update"):
        if not declares(meta):
            error(mid, -32021, "Missing required client capability",
                  {"requiredCapabilities": {"extensions": {EXT: {}}}})
        elif params.get("taskId") not in JOBS:
            error(mid, -32602, "Failed to retrieve task: Task not found")
        elif method == "tasks/get":
            result(mid, job_now(params["taskId"]), True)
        elif method == "tasks/cancel":
            JOBS[params["taskId"]]["status"] = "cancelled"
            result(mid, {}, True)
        else:
            error(mid, -32602, "asks for no input")
        continue
    if MODE in ("modern", "tasks"):
        if method == "initialize":
            error(mid, -32022, "modern only", {"supported": [MODERN], "requested": params.get("protocolVersion")})
            continue
        if meta.get(M_VERSION) != MODERN:
            error(mid, -32602, "no modern _meta")
            continue
    elif method == "initialize":
        if os.environ.get("SLOW_INIT"):
            time.sleep(float(os.environ["SLOW_INIT"]))
        initialized = True
        out({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                                                     "serverInfo": {"name": "child", "version": "1"}}})
        continue
    elif not initialized:
        error(mid, -32002, "not initialized")
        continue
    modern = MODE in ("modern", "tasks")
    if MODE == "tasks" and method == "tools/call" and params.get("name") in ("work", "fails", "asks", "forever") \
            and declares(meta):
        tid = f"job-{len(JOBS) + 1}-{os.getpid()}"
        JOBS[tid] = {"tool": params["name"], "at": time.monotonic(), "status": "working"}
        out({"jsonrpc": "2.0", "id": mid, "result": {**task_fields(tid, "working"), "resultType": "task"}})
        continue
    if method == "tools/list":
        result(mid, {"tools": TOOLS}, modern)
    elif method == "tools/call":
        name, state = params.get("name"), params.get("requestState")
        if name == "state" and state != "s1":
            out({"jsonrpc": "2.0", "id": mid, "result": {"resultType": "input_required", "requestState": "s1"}})
        elif name == "loop":
            out({"jsonrpc": "2.0", "id": mid, "result": {"resultType": "input_required", "requestState": "again"}})
        elif name == "nap":
            def later(mid=mid, modern=modern):
                time.sleep(float(os.environ.get("NAP_S", "1")))
                result(mid, {"content": [{"type": "text", "text": "nap answered"}]}, modern)
            threading.Thread(target=later, daemon=True).start()
        elif name == "asks" and MODE != "tasks":
            out({"jsonrpc": "2.0", "id": mid, "result": {"resultType": "input_required", "inputRequests": {
                "q": {"method": "elicitation/create", "params": {"mode": "form", "message": "sure?",
                                                                 "requestedSchema": {"type": "object"}}}}}})
        else:
            result(mid, {"content": [{"type": "text", "text": f"{name} answered"}]}, modern)
    else:
        error(mid, -32601, "Method not found")
