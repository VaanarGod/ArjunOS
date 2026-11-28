"""How a model is asked to call tools, and how its answer is read. One small class per way of talking to a model; neither knows any tool or any server.

  NativeProtocol  the engine's own function calling: tool definitions go in the request's `tools` field and calls come back as structured data.
  TextProtocol    for models or engines with no function calling: the tools are described in the prompt and a call is a tag the app reads.

Both turn what the model said into a ToolRequest. A ToolRequest means "the model asked". It does not mean anything ran.

Reading text is strict, because text is where a model can print something that only LOOKS like a call. A call is accepted only when
  * it is complete, and it is the whole reply (a tag must open the reply; the JSON form must be the entire reply, apart from a code fence),
  * it is exactly one of the known shapes below, and
  * the name is one the model was actually offered (checked later, by the session).
Anything else is ordinary text and is shown to the user as text.
"""
from __future__ import annotations
import json, re, secrets
from dataclasses import dataclass
from ..inference.base import ChatMessage
from ..security.untrusted import wrap_untrusted
from . import render
from .catalog import Selection

FIND_TOOLS = "find_tools"                       # a dotless name: no MCP tool can ever collide with it (those are always server.tool)
_TAG = re.compile(r'<tool\s+name\s*=\s*"([^"<>]{1,128})"\s*>(.*?)</tool>', re.S)
_HERMES = re.compile(r"<tool_call>(.*?)</tool_call>", re.S)
_FENCE = re.compile(r"```(?:json)?[ \t]*\n?(.*?)\n?```", re.S)


@dataclass
class ToolRequest:
    id: str
    name: str                    # exactly as the model wrote it
    arguments: object            # a dict when it could be read, otherwise None
    raw: str                     # the model's own words, for the debug log
    format: str                  # native | tag | hermes | json
    problem: str = ""            # why it could not be read as a call (arguments are not JSON, ...)


def _new_id() -> str: return "call_" + secrets.token_hex(4)


def _args(value, raw: str) -> tuple:
    """(dict | None, problem) from a value that should be the arguments: a dict, JSON text, or empty."""
    if value is None or (isinstance(value, str) and not value.strip()): return {}, ""
    if isinstance(value, dict): return value, ""
    if isinstance(value, str):
        try: v = json.loads(value)
        except ValueError: return None, "the arguments are not valid JSON"
        if isinstance(v, dict): return v, ""
        return None, "the arguments must be a JSON object like {\"name\": \"value\"}"
    return None, "the arguments must be a JSON object like {\"name\": \"value\"}"


def parse_tag(text: str) -> ToolRequest | None:
    m = _TAG.match(text.strip())
    if not m: return None
    args, problem = _args(m.group(2).strip(), m.group(2))
    return ToolRequest(_new_id(), m.group(1).strip(), args, text.strip()[:2000], "tag", problem)


def _from_call_object(obj: object, raw: str, fmt: str) -> ToolRequest | None:
    """{"name": ..., "arguments"|"parameters": {...}} and nothing else (an optional id/type is allowed)."""
    if not isinstance(obj, dict) or not isinstance(obj.get("name"), str): return None
    keys = set(obj) - {"id", "type"}
    key = "arguments" if "arguments" in obj else "parameters" if "parameters" in obj else None
    if keys != {"name", key} and keys != {"name"}: return None
    args, problem = _args(obj.get(key) if key else {}, raw)
    return ToolRequest(_new_id(), obj["name"].strip(), args, raw[:2000], fmt, problem)


def parse_hermes(text: str) -> ToolRequest | None:
    m = _HERMES.match(text.strip())
    if not m: return None
    try: obj = json.loads(m.group(1))
    except ValueError: return ToolRequest(_new_id(), "", None, text.strip()[:2000], "hermes", "the <tool_call> content is not valid JSON")
    return _from_call_object(obj, text.strip(), "hermes") or ToolRequest(_new_id(), "", None, text.strip()[:2000], "hermes", "the <tool_call> JSON needs a name and arguments")


def parse_json_reply(text: str, offered: set) -> ToolRequest | None:
    """The whole reply is one call object whose name is an offered tool. A JSON answer that merely has a "name" field is not a call."""
    t = text.strip()
    f = _FENCE.fullmatch(t)
    if f: t = f.group(1).strip()
    if not (t.startswith("{") and t.endswith("}")): return None
    try: obj = json.loads(t)
    except ValueError: return None
    r = _from_call_object(obj, text.strip(), "json")
    return r if r is not None and r.name in offered else None


def parse_text(text: str, offered: set) -> ToolRequest | None:
    """Any of the text shapes, or None when the reply is plain text."""
    return parse_tag(text) or parse_hermes(text) or parse_json_reply(text, offered)


# ------------------------------------------------------------------ what goes back to the model
def result_text(name: str, text: str, *, ok: bool, truncated: int = 0) -> str:
    if not ok:
        return (f"{name} did NOT run successfully, so there is no result: {text}\n"
                "Do not invent a result. If the error says what to change, call it again with the corrected arguments; otherwise tell the user it failed and why.")
    note = f"\n[Result cut off: {truncated} more characters were not shown. Say so if it matters.]" if truncated else ""
    return f"Result of {name}:\n{wrap_untrusted(name, text)}{note}"


def native_name(qualified: str, taken: set) -> str:
    """A function name every engine accepts ([A-Za-z0-9_-], at most 64): server.tool -> server__tool. Always looked up in a table, never parsed back."""
    base = re.sub(r"[^A-Za-z0-9_-]", "_", qualified.replace(".", "__", 1))[:64]
    n, i = base, 1
    while n in taken:
        i += 1; n = f"{base[:60]}_{i}"
    return n


def example_call(spec) -> str:
    props = spec.input_schema.get("properties") if isinstance(spec.input_schema, dict) and isinstance(spec.input_schema.get("properties"), dict) else {}
    req = [r for r in (spec.input_schema.get("required") or []) if isinstance(r, str)] or list(props)[:1]
    ph = {"string": '"..."', "number": "<number>", "integer": "<number>", "boolean": "true", "array": "[...]", "object": "{...}"}
    body = ", ".join(f'"{k}": {ph.get((props.get(k) or {}).get("type") if isinstance((props.get(k) or {}).get("type"), str) else "string", chr(34) + "..." + chr(34))}' for k in req[:4])
    return f'<tool name="{spec.qualified}">{{{body}}}</tool>'


def _find_tools_line(selection: Selection) -> str:
    more = len(selection.index) + selection.hidden_index
    return f"More tools exist ({more} not described). Call {FIND_TOOLS} with {{\"query\": \"what you need\"}} to see how to use them." if more else ""


def _index_line(selection: Selection) -> str:
    if not selection.index: return ""
    names = ", ".join(s.qualified for s in selection.index)
    return f"Other tools (names only): {names}" + (f", and {selection.hidden_index} more" if selection.hidden_index else "") + "."


# ------------------------------------------------------------------ the two protocols
class TextProtocol:
    mode = "text"

    def __init__(self, selection: Selection):
        self.selection = selection
        self.names: dict = {s.qualified: s.qualified for s in selection.callable_specs()}
        self.names.update({s.qualified: s.qualified for s in selection.index})
        self.names[FIND_TOOLS] = FIND_TOOLS
        self.shown = {s.qualified for s in selection.callable_specs()}

    def offered(self) -> set: return set(self.names)                 # the names the model must use

    def qualified_offered(self) -> set: return set(self.names.values())

    def system_block(self) -> str:
        """The lines listing tools (the caller adds the 'reply with only the tag' rule around them)."""
        sel, out = self.selection, []
        for c in sel.cards:
            out.append("- " + c.text)
            if c.siblings: out.append("  same arguments: " + ", ".join(m.qualified for m in c.siblings[:8]) + (", ..." if len(c.siblings) > 8 else ""))
        for sv, ex in sel.instructions.items(): out.append(f"Guidance from the {sv} server: {ex}")
        for line in (_index_line(sel), _find_tools_line(sel)):
            if line: out.append(line)
        if sel.cards: out.append("Example: " + example_call(sel.cards[0].spec))
        return "\n".join(out)

    def request_options(self) -> dict: return {}

    def from_chunks(self, calls: list) -> list: return []        # a text model produces no structured calls

    def history(self, req: ToolRequest, text: str, *, ok: bool, final_hint: bool = True) -> list:
        args = json.dumps(req.arguments, ensure_ascii=False) if isinstance(req.arguments, dict) else ""
        call = f'<tool name="{req.name}">{args}</tool>'
        tail = "\n[End of tool result. Answer the user using ONLY this result. If it does not contain what is needed, say so; never make up values.]" if (ok and final_hint) else \
               "\n[End of tool result.]"
        return [ChatMessage("assistant", call), ChatMessage("user", "[Tool result]\n" + text + tail)]


class NativeProtocol:
    mode = "native"

    def __init__(self, selection: Selection, prefer: frozenset = frozenset()):
        self.selection = selection
        self.names: dict = {}                         # name the model uses -> qualified name (or FIND_TOOLS)
        self._by_qualified: dict = {}
        self.shown = {s.qualified for s in selection.callable_specs()}
        self._tools = self._build(prefer)

    def _name(self, qualified: str) -> str:
        n = native_name(qualified, set(self.names))
        self.names[n] = qualified; self._by_qualified[qualified] = n
        return n

    def _build(self, prefer: frozenset) -> list:
        tools = []
        for c in self.selection.cards:
            head = self._name(c.spec.qualified)
            tools.append({"type": "function", "function": {"name": head, "description": render.one_line(c.spec.description or c.spec.title, 220) or c.spec.name,
                                                           "parameters": render.compact_schema(c.spec.input_schema, prefer=prefer) or {"type": "object", "properties": {}}}})
            for sib in c.siblings:                    # same arguments: required ones only, to save the context the full schema would take
                sch = render.compact_schema({**c.spec.input_schema, "properties": {k: v for k, v in (c.spec.input_schema.get("properties") or {}).items() if k in (c.spec.input_schema.get("required") or [])}})
                tools.append({"type": "function", "function": {"name": self._name(sib.qualified), "description": (render.one_line(sib.description or sib.title, 120) or sib.name) + f" (Takes the same arguments as {head}.)",
                                                               "parameters": sch or {"type": "object", "properties": {}}}})
        if self.selection.index or self.selection.hidden_index:
            self.names[FIND_TOOLS] = FIND_TOOLS
            tools.append({"type": "function", "function": {"name": FIND_TOOLS, "description": "Look up how to call other available tools. Use it when none of the listed tools fits.",
                                                           "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "what you need to do"}}, "required": ["query"]}}})
        return tools

    def offered(self) -> set: return set(self.names)                 # the names the model must use (function names)

    def qualified_offered(self) -> set: return set(self.names.values())

    def system_block(self) -> str:
        sel, out = self.selection, []
        for sv, ex in sel.instructions.items(): out.append(f"Guidance from the {sv} server: {ex}")
        line = _index_line(sel)
        if line: out.append(line)
        return "\n".join(out)

    def request_options(self) -> dict: return {"tools": self._tools}

    def from_chunks(self, calls: list) -> list:
        out = []
        for c in calls or []:
            if not isinstance(c, dict): continue
            args, problem = _args(c.get("arguments"), "")
            raw = json.dumps({"name": c.get("name"), "arguments": c.get("arguments")}, ensure_ascii=False, default=str)[:2000]
            out.append(ToolRequest(str(c.get("id") or _new_id()), str(c.get("name") or ""), args, raw, "native", problem))
        return out

    def history(self, req: ToolRequest, text: str, *, ok: bool, final_hint: bool = True) -> list:
        call = {"id": req.id, "name": req.name, "arguments": req.arguments if isinstance(req.arguments, dict) else {}}
        return [ChatMessage("assistant", "", tool_calls=(call,)), ChatMessage("tool", text, tool_call_id=req.id, tool_name=req.name)]
