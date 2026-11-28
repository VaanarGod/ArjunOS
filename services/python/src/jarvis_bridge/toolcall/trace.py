"""A record of everything that happens between a model and an MCP tool, step by step.

The one thing this log exists to make unmistakable: a model REQUESTING a tool is not the app RUNNING it. Every entry carries `executed`:

    model_output / model_requested / parsed / validated / rejected  -> executed = False  (words and checks; nothing ran)
    executing                                                         -> executed = False  (the app is about to run it)
    executed                                                          -> executed = True   (the MCP server really answered, or really failed)

Entries are kept in memory (a ring buffer). Writing them to a file is off by default because raw model output and tool results can hold private
text; when switched on the file lives in the app's private state folder. Everything is passed through the same secret redaction as the rest of the
bridge before it is stored.
"""
from __future__ import annotations
import json, os, threading, time
from collections import deque
from pathlib import Path
from ..security.redact import redact, redact_text

CAPS = {"raw": 4000, "result": 20_000, "text": 1500}


class ToolTrace:
    def __init__(self, maxlen: int = 2000, path: str | Path | None = None):
        self._buf: deque = deque(maxlen=maxlen)
        self._seq = 0
        self._lock = threading.Lock()
        self.path = Path(path) if path else None            # None = memory only

    def _clean(self, data: dict) -> dict:
        out = {}
        for k, v in data.items():
            if isinstance(v, str): out[k] = redact_text(v)[:CAPS["result"] if k in ("result", "text_full") else CAPS["raw"]]
            else: out[k] = redact(v)
        return out

    def log(self, kind: str, turn: str = "", *, executed: bool | None = False, **data) -> dict:
        with self._lock:
            self._seq += 1
            e = {"seq": self._seq, "ts": round(time.time(), 3), "turn": turn, "kind": kind, "executed": executed, **self._clean(data)}
            self._buf.append(e)
            if self.path is not None:
                try:
                    self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                    with open(self.path, "a", encoding="utf-8") as f: f.write(json.dumps(e, ensure_ascii=False) + "\n")
                    os.chmod(self.path, 0o600)
                except OSError: pass                         # a full disk must never break a chat
        return e

    def entries(self, *, turn: str | None = None, since: int = 0, limit: int = 300) -> list:
        with self._lock: rows = [e for e in self._buf if e["seq"] > since and (turn is None or e["turn"] == turn)]
        return rows[-limit:]

    def turns(self, limit: int = 30) -> list:
        """One summary line per chat turn that used tools, newest last: what was asked, how many calls really ran."""
        with self._lock: rows = list(self._buf)
        seen: dict = {}
        for e in rows:
            t = e["turn"]
            if not t: continue
            s = seen.setdefault(t, {"turn": t, "first_seq": e["seq"], "ts": e["ts"], "requested": 0, "executed": 0, "rejected": 0, "mode": "", "query": ""})
            if e["kind"] == "offered": s["mode"], s["query"] = e.get("mode", ""), e.get("query", "")
            elif e["kind"] == "model_requested": s["requested"] += 1
            elif e["kind"] == "rejected": s["rejected"] += 1
            elif e["kind"] == "executed": s["executed"] += 1
        return list(seen.values())[-limit:]

    def clear(self):
        with self._lock: self._buf.clear()

    def set_file(self, path: str | Path | None):
        self.path = Path(path) if path else None


def describe(e: dict) -> dict:
    """How one entry reads in a log panel: a label that says WHO acted (the model asked / the app checked / the app ran), a one-line summary, and the whole
    entry as indented text. Computed when asked for, so a client only ever shows strings and never has to interpret the structured fields."""
    k, name = e.get("kind", ""), e.get("name", "")
    args = json.dumps(e.get("arguments") if "arguments" in e else e.get("args"), ensure_ascii=False)[:160] if ("arguments" in e or "args" in e) else ""
    if k == "offered":
        label, summary = "SHOWN TO MODEL", f"{e.get('mode', '')}: {len(e.get('with_cards', []))} tools in detail, {len(e.get('names_only', []))} by name. Request: {e.get('query', '')[:80]}"
    elif k == "model_output": label, summary = "MODEL SAID", (e.get("raw", "").strip().replace("\n", " ")[:200] or "(nothing)") + (f"  [{e['native_calls']} native call(s)]" if e.get("native_calls") else "")
    elif k == "model_requested": label, summary = "MODEL ASKED (not run)", f"{name} {args}" + (f"  UNREADABLE: {e['problem']}" if e.get("problem") else "")
    elif k == "validated": label, summary = ("CHECKED: valid" if e.get("ok") else "CHECKED: invalid"), f"{name} " + ("; ".join(e.get("errors") or []) or ("repaired: " + "; ".join(e["repairs"]) if e.get("repairs") else "ok"))
    elif k == "rejected": label, summary = "NOT RUN", f"{name}: {e.get('reason', '')[:200]}"
    elif k == "executing": label, summary = "ABOUT TO RUN", f"{name} {args}"
    elif k == "executed":
        if e.get("executed"): label = "RAN" + ("" if e.get("ok") else " (the server reported an error)" if e.get("status") != "lost" else " (connection lost)")
        else: label = "NOT RUN (" + str(e.get("status", "")) + ")"
        summary = f"{name} {e.get('ms', '')} ms, {e.get('chars', 0)} chars: {e.get('result', '').strip().replace(chr(10), ' ')[:140]}"
    elif k in ("server_connected", "server_failed", "server_reconnecting", "tools_changed", "tools_discovered", "tools_refresh_failed", "supervisor_error"):
        label = {"server_connected": "SERVER CONNECTED", "server_failed": "SERVER FAILED", "server_reconnecting": "RECONNECTING", "tools_changed": "TOOLS CHANGED", "tools_discovered": "TOOLS DISCOVERED"}.get(k, k.upper())
        summary = f"{e.get('server', '')}: " + (f"{len(e.get('tools', []))} tools" if k == "tools_discovered" and isinstance(e.get("tools"), list) else e.get("error") or
                                                (f"+{len(e.get('added', []))} -{len(e.get('removed', []))}" if k == "tools_changed" else f"{e.get('tools', '')} tools" if k == "server_connected" else ""))
    else:
        label, summary = k.upper().replace("_", " "), (e.get("reason") or e.get("query") or e.get("detail") or e.get("written") or "")[:200] if isinstance(e.get("reason") or e.get("query") or e.get("detail") or e.get("written") or "", str) else ""
    return {"label": label, "summary": summary.strip(), "detail": json.dumps({x: y for x, y in e.items() if x not in ("label", "summary", "detail")}, indent=2, ensure_ascii=False, default=str)}
