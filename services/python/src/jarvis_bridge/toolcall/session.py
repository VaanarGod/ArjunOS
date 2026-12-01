"""One chat turn of tool use: offer tools, read the model's request, check it, run it for real, report what really happened.

The rules this class enforces, whatever the model or the server:
  * Nothing runs because a model said so. A request is checked first: the name must be one that was offered, the arguments must satisfy the tool's
    own JSON schema (after conservative repairs), and it must not be an exact repeat of a call already made this turn.
  * A request that fails a check is NOT run. The model gets a plain-language reason and the tool's card, and may try again a limited number of times.
  * The text the model receives as a tool's result is only ever what the MCP server returned, or an honest statement that the call did not run.
    Nothing is filled in on the server's behalf.
  * Limits stop loops: consecutive bad requests, total real calls, and identical repeats.
"""
from __future__ import annotations
import json, secrets, time
from dataclasses import dataclass
from ..security.redact import redact
from . import render
from .catalog import ToolCatalog
from .protocol import FIND_TOOLS, NativeProtocol, TextProtocol, ToolRequest, result_text
from .schema import validate_args
from .spec import ToolSpec
from .trace import ToolTrace


NATIVE_MAX_SIBLINGS = 3                 # look-alike tools given their own function definition per card (the rest are reachable by name and find_tools)


@dataclass
class Outcome:
    text: str                       # exactly what goes back to the model as the tool's result
    executed: bool                  # the MCP server was really called
    ok: bool                        # and it answered without reporting an error
    status: str                     # executed | rejected | needs_card | find_tools | stopped
    spec: ToolSpec | None = None
    args: dict | None = None        # the arguments that were really sent (after repairs)


def resolve_mode(setting: str, model_supports_tools: bool | None, learned: str | None = None) -> str:
    """native | text. 'auto' uses native function calling only when the model is known to support it; an unknown model gets the text protocol, which
    works with every model. A model that was found not to support native calls stays on text."""
    if setting == "text" or learned == "text": return "text"
    if setting == "native": return "native"
    return "native" if model_supports_tools is True else "text"


class McpToolSession:
    def __init__(self, mcp, catalog: ToolCatalog, cfg, trace: ToolTrace, *, query: str, mode: str, turn: str | None = None):
        self.mcp, self.catalog, self.cfg, self.trace, self.query = mcp, catalog, cfg, trace, query
        self.mode, self.turn = mode, turn or secrets.token_hex(4)
        self.expanded: set = set()
        self.memo: dict = {}                       # facts one call leaves for the next in this reply (e.g. the place a lookup found)
        self.executed_n = 0
        self.bad_streak = 0
        self.locked = False
        self.seen: dict = {}                    # (qualified, canonical args) -> status of the earlier call
        self.protocol = None
        self.version = 0                        # increases whenever what the model is shown changes (the orchestrator rebuilds the prompt on a change)
        self.refresh(first=True)

    # ------------------------------------------------------------ what the model is shown
    def refresh(self, *, first: bool = False):
        self.version += 1
        budget = int(self.cfg.mcp_tool_budget_chars)
        sel = self.catalog.select(self.query, budget, self.expanded)
        prefer = frozenset(render._words(self.query))
        if self.mode == "native":
            # a native `tools` array is bigger than the same tools as text (full JSON for each function), so fit the real JSON to the budget:
            # first fewer look-alike variants, then fewer tools; whatever is dropped stays reachable by name and through find_tools
            sel = sel.trimmed(NATIVE_MAX_SIBLINGS)
            while True:
                proto = NativeProtocol(sel, prefer)
                if len(json.dumps(proto.request_options()["tools"])) <= budget: break
                # order of giving things up: low-ranked tail cards, then look-alike variants, and only then the top two (the best match and the
                # tool the server's guidance says it depends on)
                nxt = sel.without_last(self.expanded, floor=2)
                if nxt is None and any(c.siblings for c in sel.cards): nxt = sel.trimmed(0)
                if nxt is None: nxt = sel.without_last(self.expanded, floor=1)
                if nxt is None: break
                sel = nxt
            self.protocol = proto
        else:
            self.protocol = TextProtocol(sel)
        self.selection = sel
        self.trace.log("offered", self.turn, mode=self.mode, query=self.query[:300], refreshed=not first, tools_total=sel.total,
                       with_cards=[c.spec.qualified for c in sel.cards], grouped=[m.qualified for c in sel.cards for m in c.siblings], names_only=[s.qualified for s in sel.index],
                       chars=sel.chars, prompt_block=self.protocol.system_block()[:4000] if self.mode == "text" else self.protocol.system_block()[:1500],
                       native_functions=[t["function"]["name"] for t in self.protocol.request_options().get("tools", [])],
                       native_schema_chars=len(json.dumps(self.protocol.request_options().get("tools", []))))

    @property
    def available(self) -> bool: return self.selection.total > 0

    def system_block(self) -> str: return self.protocol.system_block()

    def request_options(self) -> dict: return self.protocol.request_options() if self.may_continue() else {}

    def offered_names(self) -> set: return self.protocol.offered()

    def downgrade_to_text(self, reason: str):
        self.trace.log("mode_fallback", self.turn, from_mode=self.mode, to_mode="text", reason=reason[:300])
        self.mode = "text"; self.refresh()

    # ------------------------------------------------------------ limits
    @property
    def max_rounds(self) -> int: return int(self.cfg.mcp_max_calls) + 2 * int(self.cfg.mcp_max_retries) + 2

    def may_continue(self) -> bool: return not self.locked and self.executed_n < int(self.cfg.mcp_max_calls)

    # ------------------------------------------------------------ a model's request
    def log_output(self, text: str, *, native_calls: int = 0):
        """What the model actually said this round, before any reading of it."""
        self.trace.log("model_output", self.turn, raw=text[:4000], chars=len(text), native_calls=native_calls)

    def read_text(self, text: str) -> ToolRequest | None:
        """A whole text reply as a tool request, or None for ordinary text."""
        from .protocol import parse_text
        return parse_text(text, self.protocol.qualified_offered()) if self.mode == "text" else None

    def log_request(self, req: ToolRequest):
        self.trace.log("model_requested", self.turn, executed=False, format=req.format, name=req.name, arguments=req.arguments, raw=req.raw, problem=req.problem or None)

    async def handle(self, req: ToolRequest, emit) -> Outcome:
        self.log_request(req)
        if req.problem or not isinstance(req.arguments, dict):
            return self._reject(req, None, f"I could not read your tool call: {req.problem or 'the arguments are missing'}.", emit)
        name = self.protocol.names.get(req.name) if self.mode == "native" else req.name
        if name == FIND_TOOLS or req.name == FIND_TOOLS: return self._find(req)
        spec, how, near = self.catalog.resolve(name or req.name, self.protocol.qualified_offered() - {FIND_TOOLS})
        if spec is None:
            hint = f" Did you mean: {', '.join(near)}?" if near else ""
            what = "that name matches more than one tool; write the full name server.tool" if how == "ambiguous" else f"there is no tool named {req.name!r}"
            return self._reject(req, None, f"{what}.{hint}\nTools you can call: {', '.join(sorted(n for n in self.offered_names() if n != FIND_TOOLS)[:30])}", emit)
        if how == "unprefixed": self.trace.log("name_resolved", self.turn, written=req.name, resolved=spec.qualified)
        if spec.qualified not in self.protocol.shown and spec.qualified not in self.expanded:      # listed by name only: show how to call it first
            self.expanded.add(spec.qualified); self.refresh()
            self.trace.log("rejected", self.turn, executed=False, name=spec.qualified, reason="needs_card", detail="the tool was only listed by name, so its arguments were shown instead of running it")
            emit({"tool": {"name": spec.qualified, "args": redact(req.arguments), "status": "error", "error": "not run: the assistant needed the tool's arguments first"}})
            return Outcome(f"{spec.qualified} was only listed by name. This is how to call it:\n{render.card(spec, desc_chars=300)}\nCall it again with correct arguments.", False, False, "needs_card", spec)
        args_in = req.arguments
        if hasattr(self.mcp, "prepare_args"): args_in = self.mcp.prepare_args(spec.server, spec.name, args_in, self.memo)     # built-in fixes for known servers
        v = validate_args(spec.input_schema, args_in)
        self.trace.log("validated", self.turn, executed=False, name=spec.qualified, ok=v.ok, errors=v.errors or None, repairs=v.repairs or None, skipped=v.skipped or None,
                       args_as_sent=v.args if v.ok else None)
        if not v.ok:
            return self._reject(req, spec, "the arguments are not valid: " + v.explain() + f"\nHow to call it: {render.card(spec, desc_chars=200)}", emit)
        key = (spec.qualified, json.dumps(v.args, sort_keys=True, default=str))
        if key in self.seen:
            return self._reject(req, spec, f"you already called {spec.qualified} with exactly these arguments ({self.seen[key]}). Do not repeat it; use the earlier result, or change the arguments.", emit)
        return await self._execute(req, spec, v.args, emit)

    # ------------------------------------------------------------ running it
    async def _execute(self, req: ToolRequest, spec: ToolSpec, args: dict, emit) -> Outcome:
        if self.executed_n >= int(self.cfg.mcp_max_calls):                 # also enforced here, so no caller can run past the limit
            self.locked = True
            self.trace.log("loop_guard", self.turn, reason="the limit of real tool calls for one reply was reached", limit=int(self.cfg.mcp_max_calls))
            emit({"tool": {"name": spec.qualified, "args": redact(args), "status": "error", "error": "not run: call limit reached"}})
            return Outcome(f"{spec.qualified} was NOT run: the limit of {int(self.cfg.mcp_max_calls)} tool calls for one reply was reached. Answer the user with what you have, and say what is missing.",
                           False, False, "stopped", spec)
        self.trace.log("executing", self.turn, executed=False, name=spec.qualified, args=args)
        t0 = time.monotonic()
        call_ex = getattr(self.mcp, "call_ex", None)
        if call_ex is not None:
            r = await call_ex(spec.qualified, args, emit)
            text, executed, ok, status = r.text, r.executed, r.ok, r.status
            if executed and ok and hasattr(self.mcp, "shape_result"): text = self.mcp.shape_result(spec.server, spec.name, args, text, self.memo)
        else:                                                           # a plain runner: it only returns text, so what really happened cannot be told apart
            text = await self.mcp.call(spec.qualified, args, emit); executed, ok, status = True, True, "done"
        ms = int((time.monotonic() - t0) * 1000)
        self.trace.log("executed", self.turn, executed=executed, name=spec.qualified, status=status, ok=ok, ms=ms, chars=len(text), result=text)
        self.seen[(spec.qualified, json.dumps(args, sort_keys=True, default=str))] = "it ran" if executed and ok else "it did not succeed"
        if executed: self.executed_n += 1
        if executed and ok: self.bad_streak = 0
        limit = int(self.cfg.mcp_result_chars)
        cut = max(0, len(text) - limit)
        shown = text[:limit] if cut else text
        good = executed and ok
        return Outcome(result_text(spec.qualified, shown or status, ok=good, truncated=cut if good else 0), executed, good, "executed", spec, args)

    # ------------------------------------------------------------ not running it
    def _reject(self, req: ToolRequest, spec: ToolSpec | None, reason: str, emit) -> Outcome:
        self.bad_streak += 1
        name = spec.qualified if spec else (req.name or "?")
        self.trace.log("rejected", self.turn, executed=False, name=name, reason=reason[:600], streak=self.bad_streak, limit=int(self.cfg.mcp_max_retries))
        emit({"tool": {"name": name, "args": redact(req.arguments if isinstance(req.arguments, dict) else {}), "status": "error", "error": ("not run: " + reason.splitlines()[0])[:300]}})
        if self.bad_streak > int(self.cfg.mcp_max_retries):
            self.locked = True
            self.trace.log("loop_guard", self.turn, reason="too many invalid tool calls in a row", streak=self.bad_streak)
            return Outcome(f"{name} was NOT run: {reason}\nYou have now made too many invalid tool calls. Stop calling tools. Tell the user briefly what you were trying to do and that it did not work.", False, False, "stopped", spec)
        self.trace.log("retry", self.turn, attempt=self.bad_streak, of=int(self.cfg.mcp_max_retries))
        return Outcome(f"{name} was NOT run: {reason}\nYou may fix this and call the tool again.", False, False, "rejected", spec)

    def _find(self, req: ToolRequest) -> Outcome:
        q = str((req.arguments or {}).get("query") or (req.arguments or {}).get("tool") or "").strip()
        hits = self.catalog.search(q, 4) if q else []
        self.trace.log("find_tools", self.turn, executed=False, query=q, found=[s.qualified for s in hits])
        if not hits:
            return Outcome(f"No tool matches {q!r}. Tools that exist: {', '.join(s.qualified for s in self.catalog.specs()[:30])}", False, False, "find_tools")
        self.expanded |= {s.qualified for s in hits}
        self.refresh()
        body = "\n".join("- " + render.card(s, desc_chars=240) for s in hits)
        return Outcome(f"These tools match. You can call them now:\n{body}", False, True, "find_tools")

    # ------------------------------------------------------------ conversation history
    def messages(self, req: ToolRequest, out: Outcome) -> list:
        return self.protocol.history(req, out.text, ok=out.ok or out.status in ("find_tools", "needs_card"), final_hint=out.executed and out.ok)
