# SPDX-License-Identifier: MIT
# Copied/adapted from Hermes Agent tools/code_execution_rpc.py (_handle_rpc_request: token check → allow-list → call budget →
# dispatch → log; _rpc_server_loop: newline-delimited JSON over a local socket) and tools/code_execution_tool.py
# (generate_hermes_tools_module: a generated stub module whose functions call the parent over RPC, plus the json_parse /
# shell_quote / retry helpers). Copyright (c) 2025 Nous Research.
# Changes for ArjunOS: the script itself needs the user's approval (it is shown in full), it runs under macOS Seatbelt with no
# network except the one RPC socket and no writes outside the workspace, and EVERY call it makes goes through PolicyEngine:
# read-only tools are registered SAFE, the terminal and MCP tools keep their own approval cards.
"""Programmatic tool use: one sandboxed Python script may call several ArjunOS tools over local RPC in one turn."""
from __future__ import annotations
import asyncio, json, os, secrets, sys, time
from pathlib import Path
from typing import Callable
from ..security.policy import ActionRequest, ExecutionBudget, PolicyEngine, Risk, Verdict
from ..security.redact import redact_text
from ..security.untrusted import wrap_untrusted

TOOL_ID = "script:run"
MAX_CODE = 20_000
MAX_CALLS = 20
TIMEOUT = 120.0
OUTPUT_CAP = 64 * 1024

STUBS = {
    "web_search": ("query", "Search the web (needs web search switched on). Returns a list of {title, url, snippet}."),
    "recall": ("query", "Search the notes the user asked ArjunOS to remember."),
    "history_search": ("query", "Search the user's past conversations. Returns matching excerpts."),
    "read_file": ("path", "Read a text file inside the workspace folder."),
    "list_files": ("path='.'", "List a folder inside the workspace."),
    "shell": ("command", "Run one allowed terminal command (the user approves each one)."),
    "mcp": ("name, args=None", "Call an MCP tool 'server.tool' with a dict of arguments (approval rules of that tool apply)."),
}
SAFE_TOOLS = ("web_search", "recall", "history_search", "read_file", "list_files")

_HEADER = '''"""ArjunOS tool stubs (generated). Each function calls ArjunOS over a local socket; every call is checked by its policy."""
import json, os, shlex, socket, threading, time
_sock = None
_lock = threading.Lock()

def json_parse(text):
    if isinstance(text, str) and text.startswith("\\ufeff"): text = text[1:]
    return json.loads(text, strict=False)

def shell_quote(s):
    return shlex.quote(s)

def retry(fn, max_attempts=3, delay=2):
    last = None
    for attempt in range(max_attempts):
        try: return fn()
        except Exception as e:
            last = e
            if attempt < max_attempts - 1: time.sleep(delay * (2 ** attempt))
    raise last

def _call(tool, args):
    global _sock
    req = json.dumps({"tool": tool, "args": args, "token": os.environ.get("ARJUN_RPC_TOKEN", "")}) + "\\n"
    with _lock:
        if _sock is None:
            _sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM); _sock.connect(os.environ["ARJUN_RPC_SOCKET"]); _sock.settimeout(310)
        _sock.sendall(req.encode())
        buf = b""
        while not buf.endswith(b"\\n"):
            chunk = _sock.recv(65536)
            if not chunk: raise RuntimeError("ArjunOS closed the connection")
            buf += chunk
    res = json.loads(buf.decode())
    if isinstance(res, dict) and res.get("error"): raise RuntimeError(res["error"])
    return res.get("result") if isinstance(res, dict) else res

'''


def generate_module(tools: list) -> str:
    out = [_HEADER]
    for name in sorted(tools):
        sig, doc = STUBS[name]
        params = [p.split("=")[0].strip() for p in sig.split(",") if p.strip()]
        args = "{" + ", ".join(f"{p!r}: {p}" for p in params) + "}"
        out.append(f"def {name}({sig}):\n    {doc!r}\n    return _call({name!r}, {args})\n")
    return "\n".join(out)


def describe(tools: list) -> str:
    return ("<script>python code</script> — run ONE short Python script that calls several tools at once (the user approves the script). "
            "Import them with `from arjun_tools import " + ", ".join(sorted(tools)) + "` and print() what you want back. No network, no "
            f"installing packages, at most {MAX_CALLS} tool calls, files only inside the workspace. Use it only when a task needs several tool calls.")


def seatbelt_profile(workspace: str, python: str, read_roots: list, socket_path: str, homes: list) -> str:
    from ..tools.sandbox import _sb
    reads = " ".join(f"(subpath {_sb(p)})" for p in [workspace, *read_roots])
    return "\n".join([
        "(version 1)", "(allow default)",
        "(deny network*)",
        f"(allow network-outbound (remote unix-socket (path-literal {_sb(socket_path)})))",       # the RPC socket and nothing else
        "(deny process-fork)", "(deny process-exec*)", f"(allow process-exec* (literal {_sb(python)}))",
        "(deny file-write*)", f'(allow file-write* (subpath {_sb(workspace)}) (literal "/dev/null"))',
        "(deny file-write-unlink)",
        f"(deny file-read-data {' '.join(f'(subpath {_sb(h)})' for h in homes)})", f"(allow file-read-data {reads})", ""])


class ScriptRunner:
    APPROVAL_WAIT = 300.0

    def __init__(self, workspace: Path, policy: PolicyEngine, audit, dispatch: dict, *, enabled: Callable[[], bool] = lambda: True):
        """dispatch: tool name -> async (args: dict, emit) -> result (JSON-serialisable). Each one does its own policy check."""
        self.workspace = Path(workspace); self.policy, self.audit, self.dispatch = policy, audit, dispatch
        self.enabled = enabled
        policy.register_tool(TOOL_ID, Risk.APPROVAL_REQUIRED)
        for t in SAFE_TOOLS: policy.register_tool(f"script:{t}", Risk.SAFE)
        self.python = os.path.realpath(sys.executable)

    @staticmethod
    def available() -> bool:
        from ..tools.sandbox import SeatbeltBackend
        return SeatbeltBackend.available()

    def tools(self) -> list:
        return [t for t in STUBS if t in self.dispatch]

    def describe(self) -> str:
        return describe(self.tools())

    async def _approve(self, code: str, emit, base: dict) -> bool:
        req = ActionRequest(actor="agent", agent_id="jarvis", tool_id=TOOL_ID, target="python script", args={"code": code})
        d = self.policy.authorize(req)
        if d.verdict is Verdict.NEEDS_APPROVAL:
            emit({"approval": {"id": d.approval_id, "tool": "script", "args": {"code": code}}})
            emit({"tool": {**base, "status": "waiting_approval"}})
            deadline = time.monotonic() + self.APPROVAL_WAIT
            while time.monotonic() < deadline and self.policy.approval_status(d.approval_id) == "pending": await asyncio.sleep(0.1)
            if self.policy.approval_status(d.approval_id) != "approved": return False
            d = self.policy.authorize(req, approval_id=d.approval_id)
        return d.allowed

    async def run(self, code: str, emit: Callable[[dict], None], tid: int = 0) -> str:
        code = (code or "").strip().removeprefix("```python").removeprefix("```").removesuffix("```").strip()
        base = {"id": tid, "name": "script", "args": {"code": code[:4000]}}
        if not self.enabled(): return "Scripts are turned off in Settings."
        if not self.available(): emit({"tool": {**base, "status": "error", "error": "no OS sandbox"}}); return "Scripts need the macOS sandbox, which is not available."
        if not code or len(code) > MAX_CODE: return f"The script must be between 1 and {MAX_CODE} characters."
        if not await self._approve(code, emit, base):
            emit({"tool": {**base, "status": "error", "error": "not approved"}}); return "The user did not approve the script. Do not retry; explain this to the user."
        emit({"tool": {**base, "status": "running"}})
        res = await self.execute(code, emit)
        emit({"tool": {**base, "status": "done" if res["exit_code"] == 0 else "error", "exit_code": res["exit_code"],
                       "output": res["output"][:6000], "calls": res["calls"]}})
        return wrap_untrusted("script output", res["output"][:12000] + (f"\n[tool calls: {', '.join(c['tool'] for c in res['calls'])}]" if res["calls"] else ""))

    async def execute(self, code: str, emit=lambda ev: None) -> dict:
        run_dir = self.workspace / "programs" / secrets.token_hex(4)
        run_dir.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(16)
        sock_path = str(run_dir / "rpc.sock")
        if len(sock_path.encode()) > 100:                            # macOS socket paths are limited to 104 bytes
            alt = Path.home() / ".arjun-rpc"; alt.mkdir(mode=0o700, exist_ok=True)
            sock_path = str(alt / f"{secrets.token_hex(4)}.sock")
        (run_dir / "arjun_tools.py").write_text(generate_module(self.tools()), encoding="utf-8")
        (run_dir / "script.py").write_text(code, encoding="utf-8")
        calls: list = []
        task_id = "script_" + token[:8]
        self.policy.begin_task(task_id, ExecutionBudget(max_tool_calls=MAX_CALLS, max_identical_calls=5))

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            try:
                while True:
                    line = await reader.readline()
                    if not line: break
                    try: req = json.loads(line.decode())
                    except (ValueError, UnicodeDecodeError): resp = {"error": "invalid request"}
                    else: resp = await self._handle(req, token, task_id, calls, emit)
                    writer.write((json.dumps(resp, default=str) + "\n").encode()); await writer.drain()
            except (ConnectionError, asyncio.IncompleteReadError): pass
            finally: writer.close()

        server = await asyncio.start_unix_server(handle, path=sock_path)
        os.chmod(sock_path, 0o600)
        from ..tools.sandbox import _real_home
        prof = seatbelt_profile(str(run_dir.resolve()), self.python, [sys.base_prefix, os.path.dirname(os.path.dirname(self.python))],
                                sock_path, sorted({_real_home(), "/Users"}))
        env = {"PATH": "/usr/bin:/bin", "HOME": str(run_dir), "TMPDIR": str(run_dir), "LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1",
               "ARJUN_RPC_SOCKET": sock_path, "ARJUN_RPC_TOKEN": token, "PYTHONPATH": str(run_dir)}
        t0 = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec("/usr/bin/sandbox-exec", "-p", prof, self.python, "-S", "-E", "script.py", cwd=str(run_dir), env=env,
                                                        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                                                        start_new_session=True)
            try: out, _ = await asyncio.wait_for(proc.communicate(), TIMEOUT); timed_out = False
            except asyncio.TimeoutError:
                try: os.killpg(proc.pid, 9)
                except ProcessLookupError: pass
                out, timed_out = b"", True
        finally:
            server.close(); await server.wait_closed()
            try: os.unlink(sock_path)
            except OSError: pass
        text = redact_text(out[:OUTPUT_CAP].decode("utf-8", "replace")) + ("\n[stopped: the script ran too long]" if timed_out else "")
        self.audit.record(actor="agent", agent_id="jarvis", tool_id=TOOL_ID, decision="allow", outcome="ok" if proc.returncode == 0 else "error",
                          detail={"calls": len(calls), "seconds": round(time.monotonic() - t0, 2), "timed_out": timed_out})
        return {"exit_code": None if timed_out else proc.returncode, "output": text.strip() or "(no output)", "calls": calls}

    async def _handle(self, req: dict, token: str, task_id: str, calls: list, emit) -> dict:
        if not secrets.compare_digest(str(req.get("token") or "").encode(), token.encode()): return {"error": "unauthorized"}
        tool, args = str(req.get("tool") or ""), req.get("args") or {}
        if tool not in self.dispatch or not isinstance(args, dict): return {"error": f"Tool {tool!r} is not available. Available: {', '.join(self.tools())}"}
        if len(calls) >= MAX_CALLS: return {"error": f"Tool call limit reached ({MAX_CALLS})."}
        if tool in SAFE_TOOLS:                                      # every call is checked and audited, read-only ones included
            d = self.policy.authorize(ActionRequest(actor="agent", agent_id="jarvis", tool_id=f"script:{tool}", target=redact_text(json.dumps(args))[:200],
                                                    args=args, task_id=task_id))
            if not d.allowed: return {"error": f"Blocked by policy: {d.reason}"}
        t0 = time.monotonic()
        try: result = await self.dispatch[tool](args, emit)
        except Exception as e: result = {"error": redact_text(str(e))[:500]}
        calls.append({"tool": tool, "seconds": round(time.monotonic() - t0, 2)})
        if isinstance(result, dict) and "error" in result and len(result) == 1: return result
        return {"result": result}
