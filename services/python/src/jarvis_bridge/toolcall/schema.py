"""Checking a model's tool arguments against the tool's ORIGINAL JSON schema, before anything is executed.

Small models make small, predictable mistakes: a number written as a string, a single value where a list is wanted, `null` for an option they do not
use, a JSON object passed as a string. Those are repaired, but only when the schema itself says what the right type is, and every repair is
reported so it shows in the trace. Anything else is an error, and the error text says what is wrong in plain words so the model can fix it.

The schema comes from an untrusted server: it is never executed, remote `$ref`s are never fetched (jsonschema >= 4.18 does no retrieval by default),
and a schema that cannot be evaluated downgrades to a basic check instead of blocking the tool or crashing.
"""
from __future__ import annotations
import copy, json, re
from dataclasses import dataclass, field
from jsonschema import Draft202012Validator, validators
from jsonschema.exceptions import SchemaError, ValidationError

MAX_ERRORS = 4
_INT = re.compile(r"[+-]?\d+")
_NUM = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")


@dataclass
class Validation:
    ok: bool
    args: dict = field(default_factory=dict)          # what should be executed (after repairs); only meaningful when ok
    errors: list = field(default_factory=list)        # plain-language problems
    repairs: list = field(default_factory=list)       # what was changed to make it valid
    skipped: str = ""                                 # set when the schema could not be fully evaluated (a basic check was used instead)

    def explain(self) -> str: return "; ".join(self.errors)


def _validator(schema: dict):
    cls = validators.validator_for(schema, default=Draft202012Validator)
    cls.check_schema(schema)
    return cls(schema)


def _short(v) -> str:
    try: s = json.dumps(v, ensure_ascii=False)
    except (TypeError, ValueError): s = repr(v)
    return s if len(s) <= 40 else s[:37] + "..."


def _type_name(sch: dict) -> str:
    t = sch.get("type")
    if isinstance(t, list): return " or ".join(map(str, t))
    if isinstance(t, str): return {"integer": "a whole number", "number": "a number", "string": "text", "boolean": "true or false", "array": "a list", "object": "an object"}.get(t, t)
    return "a valid value"


def _enum_from(sch: dict) -> list:
    if isinstance(sch.get("enum"), list): return sch["enum"]
    for k in ("anyOf", "oneOf"):
        for sub in sch.get(k) or []:
            if isinstance(sub, dict) and isinstance(sub.get("enum"), list): return sub["enum"]
    return []


def _sub(schema: dict, path) -> dict:
    """The (sub)schema at a path of property names / indexes, or {} when it cannot be followed without resolving a reference."""
    cur = schema
    for p in path:
        if not isinstance(cur, dict): return {}
        if isinstance(p, int): cur = cur.get("items") if isinstance(cur.get("items"), dict) else {}
        else: cur = (cur.get("properties") or {}).get(p) or {}
    return cur if isinstance(cur, dict) else {}


def _explain(e: ValidationError, schema: dict, args: object) -> str:
    where = ".".join(str(p) for p in e.absolute_path)
    q = f'"{where}"' if where else "the arguments"
    v, sub = e.validator, _sub(schema, e.absolute_path)
    if v == "required":
        missing = [k for k in e.validator_value if isinstance(e.instance, dict) and k not in e.instance]
        props = (_sub(schema, e.absolute_path).get("properties") or {}) if e.absolute_path else (schema.get("properties") or {})
        return "; ".join(f'missing required argument "{k}"' + (f" ({_type_name(props[k])})" if isinstance(props.get(k), dict) and props[k].get("type") else "") for k in missing) or e.message[:120]
    if v == "type":
        return f"{q} must be {_type_name(sub) if sub.get('type') else _type_name({'type': e.validator_value})}, but you gave {_short(e.instance)}"
    if v == "enum":
        vals = e.validator_value
        return f"{q} must be one of: {', '.join(map(str, vals[:12]))}{', ...' if len(vals) > 12 else ''} (you gave {_short(e.instance)})"
    if v in ("anyOf", "oneOf"):
        vals = _enum_from(sub)
        if vals: return f"{q} must be one of the allowed values, for example: {', '.join(map(str, vals[:8]))}{', ...' if len(vals) > 8 else ''} (you gave {_short(e.instance)})"
        return f"{q} does not match any allowed form (you gave {_short(e.instance)})"
    if v == "additionalProperties":
        props = (sub.get("properties") if e.absolute_path else schema.get("properties")) or {}
        extra = [k for k in (e.instance or {}) if k not in props] if isinstance(e.instance, dict) else []
        return f"unknown argument{'s' if len(extra) != 1 else ''} {', '.join(repr(k) for k in extra[:5])}; allowed: {', '.join(list(props)[:12])}"
    if v in ("minimum", "exclusiveMinimum"): return f"{q} must be at least {e.validator_value} (you gave {_short(e.instance)})"
    if v in ("maximum", "exclusiveMaximum"): return f"{q} must be at most {e.validator_value} (you gave {_short(e.instance)})"
    if v == "minLength": return f"{q} must be at least {e.validator_value} characters"
    if v == "maxLength": return f"{q} must be at most {e.validator_value} characters"
    if v == "minItems": return f"{q} must have at least {e.validator_value} item(s)"
    if v == "maxItems": return f"{q} must have at most {e.validator_value} item(s)"
    if v == "pattern": return f"{q} has the wrong format (it must match {e.validator_value}; you gave {_short(e.instance)})"
    if v == "const": return f"{q} must be exactly {_short(e.validator_value)}"
    return f"{q}: {e.message[:140]}"


# ------------------------------------------------------------------ repairs
def _is(t: str, value) -> bool: return Draft202012Validator.TYPE_CHECKER.is_type(value, t)


def _types(sch: dict) -> list:
    t = sch.get("type")
    return [t] if isinstance(t, str) else [x for x in (t or []) if isinstance(x, str)]


def _allows_null(sch: dict) -> bool:
    if "null" in _types(sch): return True
    return any(isinstance(s, dict) and "null" in _types(s) for k in ("anyOf", "oneOf") for s in (sch.get(k) or []))


def _fix(value, sch: dict, path: str, notes: list):
    """The value, repaired when the schema clearly names the type it should have. Never guesses beyond that."""
    if not isinstance(sch, dict): return value
    types = _types(sch)
    if types and not any(_is(t, value) for t in types):
        if isinstance(value, str):
            s = value.strip()
            if "integer" in types and _INT.fullmatch(s): notes.append(f'{path or "value"}: text "{s}" read as a whole number'); return int(s)
            if "number" in types and _NUM.fullmatch(s): notes.append(f'{path or "value"}: text "{s}" read as a number'); return float(s)
            if "boolean" in types and s.lower() in ("true", "false"): notes.append(f'{path or "value"}: text "{s}" read as true/false'); return s.lower() == "true"
            if ("array" in types or "object" in types) and s[:1] in "[{":
                try: parsed = json.loads(s)
                except ValueError: parsed = None
                if parsed is not None and any(_is(t, parsed) for t in types): notes.append(f'{path or "value"}: JSON text parsed'); return _fix(parsed, sch, path, notes)
            if "array" in types and "string" not in types and s:
                notes.append(f'{path or "value"}: single value wrapped in a list'); return _fix([value], sch, path, notes)
        elif "array" in types and value is not None and not isinstance(value, (list, dict)):
            notes.append(f'{path or "value"}: single value wrapped in a list'); return _fix([value], sch, path, notes)
        elif "string" in types and isinstance(value, (int, float)) and not isinstance(value, bool):
            notes.append(f'{path or "value"}: number written as text'); return str(value)
        elif "integer" in types and "number" not in types and isinstance(value, float) and value.is_integer():
            notes.append(f'{path or "value"}: {value} read as a whole number'); return int(value)
        return value
    if isinstance(value, dict):
        props = sch.get("properties") if isinstance(sch.get("properties"), dict) else {}
        req = set(sch.get("required") or [])
        out = {}
        for k, v in value.items():
            ps = props.get(k) if isinstance(props.get(k), dict) else {}
            if v is None and k not in req and ps and not _allows_null(ps): notes.append(f'{path + "." if path else ""}{k}: empty (null) optional argument left out'); continue
            out[k] = _fix(v, ps, f'{path + "." if path else ""}{k}', notes)
        return out
    if isinstance(value, list) and isinstance(sch.get("items"), dict):
        return [_fix(v, sch["items"], f"{path}[{i}]", notes) for i, v in enumerate(value)]
    return value


def _drop_blank_optionals(value: dict, sch: dict, notes: list) -> dict:
    req = set(sch.get("required") or [])
    out = {k: v for k, v in value.items() if not (k not in req and v in ("", [], {}))}
    for k in value.keys() - out.keys(): notes.append(f"{k}: blank optional argument left out")
    return out


# ------------------------------------------------------------------ entry point
def _errors(schema: dict, args) -> list:
    return sorted(_validator(schema).iter_errors(args), key=lambda e: (len(list(e.absolute_path)), str(list(e.absolute_path))))


def validate_args(schema: dict, args: object) -> Validation:
    """Validates `args` against the tool's own schema. ok=True means it is safe to send as `Validation.args`."""
    if not isinstance(args, dict): return Validation(False, errors=["the arguments must be a JSON object like {\"name\": \"value\"}"])
    schema = schema if isinstance(schema, dict) else {}
    try:
        errs = _errors(schema, args)
    except SchemaError as e:                                     # the server's schema is itself invalid: do the basic check only
        return _basic(schema, args, f"the tool's schema is not valid JSON Schema ({str(e.message)[:80]})")
    except Exception as e:                                       # e.g. an unresolvable $ref: never fetched, never fatal
        return _basic(schema, args, f"the tool's schema could not be fully evaluated ({type(e).__name__})")
    if not errs: return Validation(True, copy.deepcopy(args))
    notes: list = []
    fixed = _fix(copy.deepcopy(args), schema, "", notes)
    try: errs2 = _errors(schema, fixed)
    except Exception: errs2 = errs
    if errs2 and isinstance(fixed, dict):
        fixed2 = _drop_blank_optionals(fixed, schema, notes)
        if fixed2 != fixed:
            try: e3 = _errors(schema, fixed2)
            except Exception: e3 = errs2
            if len(e3) < len(errs2): fixed, errs2 = fixed2, e3
    if not errs2: return Validation(True, fixed, repairs=notes)
    return Validation(False, errors=[_explain(e, schema, fixed) for e in errs2[:MAX_ERRORS]] + ([f"(and {len(errs2) - MAX_ERRORS} more)"] if len(errs2) > MAX_ERRORS else []))


def _basic(schema: dict, args: dict, why: str) -> Validation:
    req = [k for k in (schema.get("required") or []) if isinstance(k, str)]
    miss = [k for k in req if k not in args]
    if miss: return Validation(False, errors=[f'missing required argument "{k}"' for k in miss], skipped=why)
    return Validation(True, copy.deepcopy(args), skipped=why)
