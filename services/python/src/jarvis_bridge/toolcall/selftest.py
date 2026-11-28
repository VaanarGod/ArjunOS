"""Check, on YOUR machine, that a real model can use a real MCP server through the tool-calling layer. Prints each step and PASS / FAIL for it.

    python -m jarvis_bridge.toolcall.selftest --model qwen3:4b
    python -m jarvis_bridge.toolcall.selftest --model nemotron-mini:4b --mode text
    python -m jarvis_bridge.toolcall.selftest --model my-model --engine openai --endpoint http://localhost:1234/v1

By default it starts the Open-Meteo server exactly as `npx -y open-meteo-mcp-server` and asks "What's the current weather in Cary, North Carolina?". The server
talks to the real Open-Meteo service (needs internet) unless you pass --api-url, which points both of its upstream settings at a stand-in you run yourself.
Use --server-json to test any other server and --question for any other request.

What each check means (none of them can be satisfied by the model merely SAYING something):
  discovered   the server was started and its tools were read (with their schemas)
  offered      tool definitions were given to the model, in the protocol that was chosen
  requested    the model asked for at least one tool
  valid        at least one request passed validation against the tool's own schema
  executed     the MCP server really ran at least one tool and really answered
  grounded     the final answer contains a number or word that appears in a real tool result, and the model did not answer before running a tool
Every tool is trusted for this run only, in a throwaway state folder, so nothing asks for approval. The simulation of nothing: no tool result is ever made up.
"""
from __future__ import annotations
import argparse, asyncio, json, os, re, sys, tempfile
from pathlib import Path
from ..chat.orchestrator import ChatServices, run_chat
from ..inference.base import ChatMessage
from ..inference.ollama import DEFAULT_URL, OllamaProvider
from ..inference.openai_compat import OpenAICompatProvider
from ..mcp.manager import MCPManager
from ..memory.store import MemoryStore
from ..security.audit import AuditLog
from ..security.policy import PolicyEngine
from ..settings import SettingsStore
from ..tools.websearch import DuckDuckGoSearch
from .session import resolve_mode

DEFAULT_SERVER = {"command": "npx", "args": ["-y", "open-meteo-mcp-server"]}
DEFAULT_QUESTION = "What's the current weather in Cary, North Carolina?"


def _numbers(text: str) -> set:
    return {m for m in re.findall(r"-?\d+(?:\.\d+)?", text) if len(m.lstrip("-").replace(".", "")) >= 2}


def _grounding_tokens(results: list, question: str) -> set:
    """What in a real tool result an answer could only know by having read it: its numbers (two digits or more); for a result with no numbers, its longer words
    that the user's question did not already contain."""
    nums = set().union(*[_numbers(r) for r in results]) if results else set()
    if nums: return nums
    asked = {w.lower() for w in re.findall(r"[A-Za-z]{6,}", question)}
    return {w for r in results for w in re.findall(r"[A-Za-z]{6,}", r) if w.lower() not in asked}


def judge(trace_rows: list, answer: str, question: str = "") -> dict:
    """Which checks passed, from the trace and the final answer alone. The answer counts as grounded only if a real tool result ran first and the answer
    repeats something that only that result contained."""
    first = lambda kind: next((r for r in trace_rows if r["kind"] == kind), None)
    executed = [r for r in trace_rows if r["kind"] == "executed" and r["executed"] and r["ok"]]
    valid = [r for r in trace_rows if r["kind"] == "validated" and r["ok"]]
    first_exec = executed[0]["seq"] if executed else None
    plain = [r for r in trace_rows if r["kind"] == "model_output" and r.get("raw", "").strip()]
    answered_before_any_tool = bool(plain) and (first_exec is None or plain[0]["seq"] < first_exec)
    tokens = _grounding_tokens([r.get("result", "") for r in executed], question)
    return {"discovered": first("tools_discovered") is not None, "offered": first("offered") is not None, "requested": first("model_requested") is not None,
            "valid": bool(valid), "executed": bool(executed), "grounded": bool(executed) and not answered_before_any_tool and any(t in answer for t in tokens)}


async def run(args) -> int:
    d = Path(tempfile.mkdtemp(prefix="arjun-selftest-"))
    audit = AuditLog(); policy = PolicyEngine(audit)
    mcp = MCPManager(d / "mcp", policy, state_file=d / "state.json")
    name = args.name or ("server" if args.server_json else "open-meteo")
    cfg = json.loads(Path(args.server_json).read_text()) if args.server_json else json.loads(json.dumps(DEFAULT_SERVER))
    if args.api_url: cfg["env"] = {**cfg.get("env", {}), "OPEN_METEO_API_URL": args.api_url, "OPEN_METEO_GEOCODING_API_URL": args.api_url}
    for k in ("NPM_CONFIG_USERCONFIG", "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY", "HTTP_PROXY"):
        if os.environ.get(k): cfg.setdefault("env", {}).setdefault(k, os.environ[k])             # what a person behind a proxy would also put in the server's env
    print(f"1. Starting the MCP server: {cfg['command']} {' '.join(cfg.get('args', []))}  (first start may download it)")
    await mcp.save(name, cfg); mcp.approve(name)
    try: await mcp.connect(name)
    except Exception as e:
        print(f"   FAIL discovered: {e}"); await mcp.close(); return 2
    specs = mcp.catalog.specs()
    for sp in specs: mcp.trust_tool(name, sp.name)
    print(f"   {len(specs)} tools discovered, {sum(len(json.dumps(s.input_schema)) for s in specs)} characters of schema, server guidance: {len(mcp.catalog.instructions(name))} characters")

    prov = OllamaProvider(args.endpoint or DEFAULT_URL) if args.engine == "ollama" else OpenAICompatProvider(args.endpoint, provider_id="selftest")
    try:
        supports = (await prov.model_capabilities(args.model)).tools
        mode = resolve_mode(args.mode, supports)
        print(f"2. Model {args.model}: declares tool support = {supports}; protocol chosen = {mode.upper()}")
        st = SettingsStore(d / "s.json")
        st.update(mcp_tool_mode=args.mode, mcp_tool_budget_chars=args.budget, web_search_consented=False)
        svc = ChatServices(MemoryStore(), st, DuckDuckGoSearch(offline=True), mcp=mcp)
        print(f"3. Asking: {args.question}")
        events, answer = [], ""
        async for ev in run_chat(lambda m, msgs, **kw: prov.chat_stream(m, msgs, temperature=0.1, **kw), args.model, [ChatMessage("user", args.question)], svc, supports_tools=supports):
            events.append(ev)
            if "delta" in ev: answer += ev["delta"]
            if "tool" in ev and ev["tool"].get("name", "").startswith(name + "."): print(f"   tool event: {ev['tool'].get('status'):9} {ev['tool'].get('name')} {json.dumps(ev['tool'].get('args', {}))[:100]} {ev['tool'].get('error', '')}")
            if "error" in ev: print(f"   ERROR from the model engine: {ev['error']}")
        rows = mcp.trace.entries(limit=5000)
        print("\n4. What happened (the debug log; 'requested' is only the model asking, 'EXECUTED' is the server really running it):")
        for r in rows:
            k = r["kind"]
            if k == "offered": print(f"   offered      mode={r['mode']} cards={len(r['with_cards'])} (+{len(r['grouped'])} look-alikes) names-only={len(r['names_only'])} native-schema-chars={r['native_schema_chars']}")
            elif k == "model_requested": print(f"   requested    {r['name']} {json.dumps(r['arguments'])[:110]}" + (f"  PROBLEM: {r['problem']}" if r.get("problem") else ""))
            elif k == "validated": print(f"   validated    ok={r['ok']} {r.get('errors') or ''} {('repairs: ' + str(r['repairs'])) if r.get('repairs') else ''}")
            elif k == "rejected": print(f"   REJECTED     not run: {r['reason'][:120]}")
            elif k == "executed": print(f"   EXECUTED     {r['name']} status={r['status']} {r['ms']} ms {r['chars']} chars: {r['result'][:110]!r}")
            elif k in ("loop_guard", "mode_fallback", "find_tools"): print(f"   {k:12} {r.get('reason') or r.get('query') or ''}")
        print(f"\n5. Final answer:\n   {answer.strip()[:600]}")
        checks = judge(rows, answer, args.question)
        print("\n6. Checks:")
        for name, ok in checks.items(): print(f"   {'PASS' if ok else 'FAIL'}  {name}")
        return 0 if all(checks.values()) else 1
    finally:
        await prov.aclose(); await mcp.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", required=True); ap.add_argument("--engine", choices=["ollama", "openai"], default="ollama"); ap.add_argument("--endpoint", help="default: Ollama's address; required for --engine openai (include /v1)")
    ap.add_argument("--mode", choices=["auto", "native", "text"], default="auto"); ap.add_argument("--budget", type=int, default=3600, help="characters of tool descriptions shown to the model")
    ap.add_argument("--question", default=DEFAULT_QUESTION); ap.add_argument("--server-json", help="a JSON file holding the MCP server config to test instead of Open-Meteo")
    ap.add_argument("--name", help="what to call the server (default: open-meteo, or 'server' with --server-json)")
    ap.add_argument("--api-url", help="Open-Meteo only: use a stand-in upstream API at this URL instead of the real service")
    a = ap.parse_args(argv)
    if a.engine == "openai" and not a.endpoint: ap.error("--endpoint is required with --engine openai")
    return asyncio.run(run(a))


if __name__ == "__main__":
    raise SystemExit(main())
