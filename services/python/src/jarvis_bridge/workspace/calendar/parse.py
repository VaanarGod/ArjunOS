# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus src/tools/calendar.py (_normalize_local_event_times, _explicit_calendar_time; copied) and the
# manage_calendar tool schema in src/tool_schemas.py (used as the extraction prompt). Events themselves are saved
# by the Mac app into Calendar.app through EventKit, so there is no calendar database here.
"""Turn "lunch with Asha next Friday at 1" into a structured event the app can save to Calendar."""
from __future__ import annotations
import json, re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _normalize_local_event_times(args: dict) -> dict:
    args = dict(args)
    for field, target in (('local_start', 'dtstart'), ('local_end', 'dtend')):
        if field not in args:
            continue
        value = args[field]
        if not isinstance(value, dict):
            raise ValueError(f'{field} must contain date and time fields')
        day, clock = value.get('date'), value.get('time')
        if not isinstance(day, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
            raise ValueError(f'{field}.date must be YYYY-MM-DD')
        if args.get('all_day') is True:
            if clock:
                raise ValueError(f'Omit {field}.time for an all-day event')
            normalized = day
        else:
            if not isinstance(clock, str) or not re.fullmatch(r'\d{2}:\d{2}(?::\d{2})?', clock):
                raise ValueError(f'{field}.time must be HH:MM or HH:MM:SS; put its zone in timezone')
            normalized = day + 'T' + clock
        parsed = datetime.fromisoformat(normalized)
        if target in args and datetime.fromisoformat(str(args[target])) != parsed:
            raise ValueError(f'Conflicting {field} and {target}; use only one representation')
        args[target] = normalized
    return args


def _explicit_calendar_time(raw: str, zone_name: str) -> tuple[datetime, bool]:
    """Convert a stated wall time without relying on the browser timezone."""
    zone_name = str(zone_name).strip()
    offset = re.fullmatch(r'(?:UTC|GMT)?([+-])(\d{2}):(\d{2})', zone_name, re.I)
    if zone_name.upper() in {'UTC', 'GMT', 'Z'}:
        zone = timezone.utc
    elif offset:
        hours, minutes = int(offset[2]), int(offset[3])
        if hours > 23 or minutes > 59:
            raise ValueError('Invalid timezone offset')
        zone = timezone(timedelta(minutes=(hours * 60 + minutes) * (1 if offset[1] == '+' else -1)))
    else:
        try:
            zone = ZoneInfo(zone_name)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError('timezone must be UTC, a signed HH:MM offset, or an IANA zone') from exc
    value = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
    if value.tzinfo is not None:
        if value.utcoffset() != value.astimezone(zone).utcoffset():
            raise ValueError('Timestamp offset conflicts with timezone; preserve the stated wall time and zone')
        return value.astimezone(timezone.utc).replace(tzinfo=None), True
    candidates = set()
    for fold in (0, 1):
        instant = value.replace(tzinfo=zone, fold=fold).astimezone(timezone.utc)
        if instant.astimezone(zone).replace(tzinfo=None) == value:
            candidates.add(instant)
    if len(candidates) != 1:
        raise ValueError('Local time is ambiguous or nonexistent due to daylight saving; specify a valid time with explicit offset')
    return candidates.pop().replace(tzinfo=None), True


# Odysseus manage_calendar create_event guidance, trimmed to what a single extraction needs.
EXTRACT_SYSTEM = (
    "You turn ONE calendar request into the arguments of a create_event call. Return ONLY JSON with these keys: "
    "{\"summary\": str, \"local_start\": {\"date\": \"YYYY-MM-DD\", \"time\": \"HH:MM\"}, "
    "\"local_end\": {\"date\": \"YYYY-MM-DD\", \"time\": \"HH:MM\"} or null, \"all_day\": bool, \"timezone\": str or null, "
    "\"location\": str or null, \"description\": str or null, \"reminder_minutes\": int or null, \"rrule\": str or null, "
    "\"missing\": str or null}.\n"
    "Resolve relative dates like today/tomorrow against the 'Current date and time' below, then pass the user's local wall time. "
    "For all-day events set all_day=true and omit the time fields. Only set timezone when the user states one "
    "(e.g. UTC, +05:30, Europe/Paris); keep the stated clock time in local_start and the backend converts. "
    "If no end is given, leave local_end null (it defaults to +1h, or +1 day for all_day). "
    "For event reminders/alarms, pass reminder_minutes. Do not set rrule for single-occurrence requests such as "
    "'next Wednesday only'; use rrule only when the user explicitly wants recurrence, in iCalendar RRULE format, e.g. "
    "'FREQ=WEEKLY;BYDAY=MO'. If the request lacks a required date or time, set missing to a short question instead of guessing."
)


def _json_obj(raw: str) -> dict:
    t = (raw or "").strip()
    t = re.sub(r"(?s)<think>.*?</think>", "", t).strip()
    if t.startswith("```"):
        t = t.strip("`"); nl = t.find("\n"); t = t[nl + 1:] if nl >= 0 else t
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s: raise ValueError("The model didn't return an event.")
    obj = json.loads(t[s:e + 1])
    if not isinstance(obj, dict): raise ValueError("The model didn't return an event.")
    return obj


_RRULE = re.compile(r"^(?:[A-Z]+=[A-Z0-9,+-]+;?)+$")


def to_event(obj: dict, local_zone: str) -> dict:
    """Validate and normalize the model's arguments into local wall-clock times for EventKit."""
    if obj.get("missing"): return {"missing": str(obj["missing"])[:300]}
    args = {k: v for k, v in obj.items() if v is not None}
    args["all_day"] = bool(args.get("all_day"))
    if args["all_day"]:
        for f in ("local_start", "local_end"):
            if isinstance(args.get(f), dict): args[f] = {"date": args[f].get("date")}
    args = _normalize_local_event_times(args)
    if "dtstart" not in args: return {"missing": "When should it be?"}
    summary = str(args.get("summary") or "").strip()[:300]
    if not summary: return {"missing": "What should the event be called?"}
    start = datetime.fromisoformat(str(args["dtstart"]))
    end = datetime.fromisoformat(str(args["dtend"])) if args.get("dtend") else None
    stated = args.get("timezone")
    if stated and not args["all_day"]:
        zone = ZoneInfo(local_zone)
        su, _ = _explicit_calendar_time(start.isoformat(), stated)
        start = su.replace(tzinfo=timezone.utc).astimezone(zone).replace(tzinfo=None)
        if end:
            eu, _ = _explicit_calendar_time(end.isoformat(), stated)
            end = eu.replace(tzinfo=timezone.utc).astimezone(zone).replace(tzinfo=None)
    if end is None: end = start + (timedelta(days=1) if args["all_day"] else timedelta(hours=1))
    if end <= start: raise ValueError("The event ends before it starts.")
    fmt = (lambda d: d.date().isoformat()) if args["all_day"] else (lambda d: d.isoformat(timespec="minutes"))
    rrule = str(args.get("rrule") or "").upper().removeprefix("RRULE:") or None
    if rrule and not _RRULE.fullmatch(rrule): rrule = None
    rm = args.get("reminder_minutes")
    try: rm = int(rm) if rm is not None else None
    except (TypeError, ValueError): rm = None
    if rm is not None and not 0 <= rm <= 40320: rm = None
    return {"summary": summary, "start": fmt(start), "end": fmt(end), "all_day": args["all_day"],
            "location": (str(args["location"])[:300] if args.get("location") else None),
            "notes": (str(args["description"])[:4000] if args.get("description") else None),
            "reminder_minutes": rm, "rrule": rrule, "stated_timezone": stated if stated and not args["all_day"] else None}


async def parse_event(text: str, llm, *, now: str, local_zone: str) -> dict:
    msgs = [{"role": "system", "content": EXTRACT_SYSTEM + f"\n\nCurrent date and time: {now} ({local_zone})"},
            {"role": "user", "content": text}]
    raw = await llm(msgs, temperature=0.1, max_tokens=400, timeout=60)
    return to_event(_json_obj(raw), local_zone)
