#!/usr/bin/env python3
"""A REAL MCP server over stdio for connection-resilience tests. Stdlib only. State that must survive a restart lives in the file named by FAKE_STATE.

Tools:  echo            returns its text                      read_flaky  (readOnlyHint) exits the process during the FIRST call ever, answers afterwards
        write_flaky     (no hint) exits during the first call  grow        adds a tool called "extra" and sends notifications/tools/list_changed
        die             exits the process during the call      count       returns how many times each tool was called (across restarts)
Flags:  --stderr-hang   print an npm-style error to stderr, then never answer (what a failing `npx -y` looks like)
"""
import json, os, sys, threading, time

STATE = os.environ.get("FAKE_STATE")
def load():
    try: return json.load(open(STATE))
    except Exception: return {"calls": {}, "launches": 0}
def save(s):
    if STATE: json.dump(s, open(STATE, "w"))
S = load(); S["launches"] += 1; save(S)

if "--stderr-hang" in sys.argv:
    sys.stderr.write("npm error code SELF_SIGNED_CERT_IN_CHAIN\nnpm error request to https://registry.npmjs.org/x failed\n"); sys.stderr.flush(); time.sleep(120)

_LOCK = threading.Lock()
def send(o):
    with _LOCK: sys.stdout.write(json.dumps(o) + "\n"); sys.stdout.flush()

SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}}
TOOLS = [{"name": "echo", "description": "Echo text back", "inputSchema": SCHEMA},
         {"name": "read_flaky", "description": "Reads something; the process dies on its first ever call", "annotations": {"readOnlyHint": True}, "inputSchema": SCHEMA},
         {"name": "write_flaky", "description": "Writes something; the process dies on its first ever call", "inputSchema": SCHEMA},
         {"name": "grow", "description": "Adds a new tool", "inputSchema": SCHEMA}, {"name": "die", "description": "Exits during the call", "inputSchema": SCHEMA},
         {"name": "count", "description": "Call counts", "inputSchema": SCHEMA}]

for line in sys.stdin:
    try: m = json.loads(line)
    except Exception: continue
    method, rid, p = m.get("method"), m.get("id"), m.get("params") or {}
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {"listChanged": True}}, "serverInfo": {"name": "resilient", "version": "1"},
                                                      "instructions": "Use echo for text. Always call grow before extra."}})
    elif method == "tools/list": send({"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}})
    elif method == "tools/call":
        name = p.get("name"); S = load(); first = S["calls"].get(name, 0) == 0; S["calls"][name] = S["calls"].get(name, 0) + 1; save(S)
        if name == "die" or (name in ("read_flaky", "write_flaky") and first): os._exit(1)
        if name == "grow":
            TOOLS.append({"name": "extra", "description": "An extra tool", "inputSchema": SCHEMA})
            send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": "grown"}]}})
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"}); continue
        text = json.dumps(S["calls"]) if name == "count" else (p.get("arguments") or {}).get("text", name)
        send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}]}})
    elif method == "ping": send({"jsonrpc": "2.0", "id": rid, "result": {}})
