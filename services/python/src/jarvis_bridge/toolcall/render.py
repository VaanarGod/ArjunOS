"""Turning tools into something a small model can read within a budget.

This is for the MODEL only. The complete schema stays in ToolSpec and is what arguments are validated against, so shortening here can never make
a call invalid or unsafe: at worst the model does not see an optional argument and the validator still accepts it.

A real example: the Open-Meteo server publishes 17 tools and 112,000 characters of schema, 70 of them an enum of weather variables. Shown raw, that
would overflow a small model's context ten times over. Rendered here, one forecast tool is a single line.
"""
from __future__ import annotations
import re
from .spec import ToolSpec

MAX_OPTIONAL_SHOWN = 8


def one_line(text: str, n: int) -> str:
    """The first sentence(s) of a description, flattened to one line of at most n characters, cut at a word boundary."""
    t = re.sub(r"[`*_#>]+", "", text or "")
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= n: return t
    cut = t[:n]
    end = max(cut.rfind(". "), cut.rfind("; "))
    if end >= n * 0.5: return cut[:end + 1]
    sp = cut.rfind(" ")
    cut = (cut[:sp] if sp > n * 0.5 else cut)
    while cut.count("(") > cut.count(")") and "(" in cut: cut = cut[:cut.rfind("(")].rstrip()      # never leave an unclosed bracket
    return cut.rstrip(",;:") + "..."


def _enum_hint(vals: list, limit: int = 5) -> str:
    shown = [str(v) for v in vals[:limit]]
    return "|".join(shown) + (f"|... ({len(vals)} values)" if len(vals) > limit else "")


def _enum_values(sch: dict) -> list:
    """Every allowed value when the schema is (a union containing) an enum."""
    if isinstance(sch.get("enum"), list): return sch["enum"]
    return [v for k in ("anyOf", "oneOf") for s in (sch.get(k) or []) if isinstance(s, dict) and isinstance(s.get("enum"), list) for v in s["enum"]]


def type_hint(sch: object, depth: int = 0) -> str:
    """A short human-readable type: 'number -90..90', 'celsius|fahrenheit', 'list of text', 'text (e.g. temperature_2m|...)'."""
    if not isinstance(sch, dict): return "any"
    if "const" in sch: return str(sch["const"])
    if isinstance(sch.get("enum"), list) and sch["enum"]: return _enum_hint(sch["enum"], 5 if depth == 0 else 3)
    for k in ("anyOf", "oneOf"):
        subs = [s for s in (sch.get(k) or []) if isinstance(s, dict)]
        if subs:
            enums = _enum_values(sch)
            if enums: return "text (e.g. " + _enum_hint(enums, 3) + ")"
            hints = []
            for s in subs[:3]:
                h = type_hint(s, depth + 1)
                if h not in hints: hints.append(h)
            return " or ".join(hints)
    t = sch.get("type")
    if isinstance(t, list): t = "/".join(x for x in t if x != "null") or "any"
    name = {"integer": "whole number", "number": "number", "string": "text", "boolean": "true/false", "object": "object", "null": "null"}.get(t, t or "any")
    if t == "array":
        inner = type_hint(sch.get("items"), depth + 1) if isinstance(sch.get("items"), dict) and depth < 2 else "any"
        name = f"list of {inner}"
    lo, hi = sch.get("minimum", sch.get("exclusiveMinimum")), sch.get("maximum", sch.get("exclusiveMaximum"))
    if t in ("integer", "number") and (lo is not None or hi is not None): name += f" {lo if lo is not None else ''}..{hi if hi is not None else ''}"
    if t == "string" and isinstance(sch.get("pattern"), str) and len(sch["pattern"]) <= 24: name += f" /{sch['pattern']}/"
    if "default" in sch and isinstance(sch["default"], (str, int, float, bool)) and len(str(sch["default"])) <= 12: name += f" (default {sch['default']})"
    return name


def _props(spec: ToolSpec) -> tuple:
    sch = spec.input_schema if isinstance(spec.input_schema, dict) else {}
    props = sch.get("properties") if isinstance(sch.get("properties"), dict) else {}
    req = [r for r in (sch.get("required") or []) if isinstance(r, str)]
    return props, req


def _words(s: str) -> set:
    return {w for w in re.split(r"[^a-z0-9]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", s).lower()) if len(w) > 2}


def signature(spec: ToolSpec, *, name: str | None = None, max_optional: int = MAX_OPTIONAL_SHOWN, prefer: frozenset = frozenset()) -> str:
    """qualified.name(required*: type, optional: type, ...). Required first. Only some optional arguments are listed: the ones whose names match the
    user's request (`prefer`) come first, then schema order."""
    props, req = _props(spec)
    parts = [f"{k}*: {type_hint(props.get(k))}" for k in req]
    opt = [k for k in props if k not in req]
    opt.sort(key=lambda k: 0 if (_words(k) & prefer) else 1)                      # stable: schema order within each group
    parts += [f"{k}: {type_hint(props[k])}" for k in opt[:max_optional]]
    if len(opt) > max_optional: parts.append(f"+{len(opt) - max_optional} more optional")
    return f"{name or spec.qualified}({', '.join(parts)})"


def card(spec: ToolSpec, *, desc_chars: int = 150, name: str | None = None, max_optional: int = MAX_OPTIONAL_SHOWN, prefer: frozenset = frozenset()) -> str:
    d = one_line(spec.description or spec.title, desc_chars)
    return signature(spec, name=name, max_optional=max_optional, prefer=prefer) + (f" - {d}" if d else "")


def _base_type(sch: object) -> str:
    if not isinstance(sch, dict): return "any"
    t = sch.get("type")
    if isinstance(t, str): return t
    if isinstance(t, list): return "/".join(sorted(map(str, t)))
    kinds = sorted({s.get("type") for k in ("anyOf", "oneOf") for s in (sch.get(k) or []) if isinstance(s, dict) and isinstance(s.get("type"), str)})
    return "/".join(kinds) or ("string" if _enum_values(sch) else "any")


def group_key(spec: ToolSpec) -> tuple:
    """Tools that take the same arguments (e.g. eight forecast variants) share one card: same argument names, same basic types, same required set.
    Allowed VALUES may differ between them; the validator reports those precisely if a model gets one wrong."""
    props, req = _props(spec)
    return (tuple(sorted(req)), tuple(sorted((k, _base_type(v)) for k, v in props.items())))


# ------------------------------------------------------------------ native function-calling schemas
def compact_schema(sch: object, *, depth: int = 0, prop_desc: int = 110, max_props: int = MAX_OPTIONAL_SHOWN + 4, prefer: frozenset = frozenset()) -> dict:
    """A smaller but still valid JSON schema for a `tools` array: needed arguments first, long enums and unions collapsed to a description."""
    if not isinstance(sch, dict): return {}
    out: dict = {}
    t = sch.get("type")
    if isinstance(t, (str, list)): out["type"] = t
    desc = one_line(str(sch.get("description") or ""), prop_desc)
    if isinstance(sch.get("enum"), list):
        vals = sch["enum"]
        if len(vals) <= 12: out["enum"] = vals
        else: desc = (desc + " " if desc else "") + "e.g. " + ", ".join(map(str, vals[:6])) + ", ..."
    else:
        for k in ("anyOf", "oneOf"):
            subs = [s for s in (sch.get(k) or []) if isinstance(s, dict)]
            if subs and "type" not in out:
                enums = [v for s in subs if isinstance(s.get("enum"), list) for v in s["enum"]]
                if enums: out["type"] = "string"; desc = (desc + " " if desc else "") + "e.g. " + ", ".join(map(str, enums[:6])) + ", ..."
                else:
                    kinds = sorted({s.get("type") for s in subs if isinstance(s.get("type"), str)})
                    if len(kinds) == 1: out["type"] = kinds[0]
    for k in ("minimum", "maximum", "minLength", "maxLength", "minItems", "maxItems", "default", "const"):
        if k in sch and isinstance(sch[k], (str, int, float, bool)): out[k] = sch[k]
    if isinstance(sch.get("pattern"), str) and len(sch["pattern"]) <= 40: out["pattern"] = sch["pattern"]
    if desc: out["description"] = desc
    if isinstance(sch.get("items"), dict) and depth < 2: out["items"] = compact_schema(sch["items"], depth=depth + 1, prop_desc=prop_desc)
    if isinstance(sch.get("properties"), dict):
        req = [r for r in (sch.get("required") or []) if isinstance(r, str)]
        rest = [k for k in sch["properties"] if k not in req]
        rest.sort(key=lambda k: 0 if (_words(k) & prefer) else 1)
        keys = req + rest
        keep = keys[:max_props]
        out["properties"] = {k: compact_schema(sch["properties"][k], depth=depth + 1, prop_desc=prop_desc) if depth < 2 else {} for k in keep}
        out["type"] = out.get("type", "object")
        if req: out["required"] = [r for r in req if r in keep]
        hidden = len(keys) - len(keep)
        if hidden > 0: out["description"] = (out.get("description", "") + f" ({hidden} more optional arguments are accepted.)").strip()
    return out
