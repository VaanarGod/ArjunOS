"""Apple Notes and Calendar from the chat, built so that even a 0.8B local model gets it right.

How it works (small models are bad at choosing tools and at dates, good at filling a short form):
  1. `apple_intent` reads the user's message with plain rules: create / list events, create / add to / read notes.
     A model can also ask by itself with <calendar>request in plain words</calendar> or <applenotes>…</applenotes>.
  2. Dates and times the rules can read ("tomorrow at 3pm", "Friday 2-4pm", "Dec 5") are worked out in code.
  3. The model only fills a small flat JSON form (title, date, start_time, …). On Ollama the form is enforced with a JSON
     schema, so even models without tool calling return valid JSON; elsewhere the reply is parsed leniently.
  4. The note or event is written through AppleScript (osascript), with the values passed as arguments, never pasted into code.

Creating is additive (nothing is overwritten or deleted), so it is registered as SAFE with the PolicyEngine, like files.
"""
from __future__ import annotations
import asyncio, html, json, re
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from typing import Awaitable, Callable
from ..inference.base import ChatMessage, task_opts
from ..security.policy import ActionRequest, PolicyEngine, Risk

NOTE_TOOL = "apple:notes"
EVENT_TOOL = "apple:calendar"
ASK_MARK = "Tell me the day and time and I'll add it to your calendar."

Runner = Callable[[str, list], Awaitable[str]]


class AppleError(Exception):
    pass


# ------------------------------------------------------------------ intent (rules, no model)
_META = re.compile(r"\bhow (?:do|can|to|would|should)\b|\bwhy (?:does|is|can't|cant)\b", re.I)
_NOT_APPLE = re.compile(r"\b(?:obsidian|vault|markdown|\.md|\.txt|\.docx|file|files|memory|remember)\b", re.I)
_EV_NOUN = r"(?:calendar|cal|event|meeting|appointment|appt)"
_EV_CREATE = re.compile(
    r"\b(?:add|put|create|schedule|book|set ?up|make|block(?: out| off)?|plan|save|pencil(?: in)?|new)\b[^.?!\n]{0,90}\b" + _EV_NOUN + r"s?\b"
    r"|^\s*(?:please\s+|can you\s+|could you\s+)?(?:schedule|book)\b"
    r"|\b(?:to|in|on|into|onto) my calendar\b", re.I)
_EV_LIST = re.compile(
    r"\bwhat(?:'s|s| is| do i have)?\b[^.?!\n]{0,30}\b(?:on|in)\s+(?:my\s+)?(?:calendar|schedule|agenda)\b"
    r"|\b(?:what|which|any)\b[^.?!\n]{0,30}\b(?:events?|meetings?|appointments?|plans)\b[^.?!\n]{0,40}\b(?:today|tonight|tomorrow|this week|next week|monday|tuesday|wednesday|thursday|friday|saturday|sunday|on \w+ \d)"
    r"|\b(?:do i have|am i (?:free|busy))\b"
    r"|\b(?:show|list|check|read|open)\b[^.?!\n]{0,20}\b(?:my\s+)?(?:calendar|schedule|agenda|events|meetings)\b"
    r"|\bmy (?:calendar|schedule|agenda) (?:for|today|tomorrow|this|next|on)\b", re.I)
_NOTE = r"(?:apple notes|notes app|note|notes)"
_NOTE_CREATE = re.compile(
    r"\b(?:create|make|write|add|save|jot(?: down)?|take|start|new|put)\b[^.?!\n]{0,70}\b" + _NOTE + r"\b"
    r"|\bnote (?:this|that|it) down\b", re.I)
_NOTE_APPEND = re.compile(r"\b(?:add|append|put|include|write)\b\s+(?!(?:a|an|new|the following)\s+(?:\w+\s+)?notes?\b)[^.?!\n]{1,120}?\b(?:to|in|into|onto|at the end of)\s+(?:my|the)\s+([^.?!\n]{1,50}?)\s*\bnote\b", re.I)
_NOTE_READ = re.compile(
    r"\b(?:read|show|open|find|search|look up|look for|get|what(?:'s|s| is| does| did i (?:write|put))?|summari[sz]e|check)\b[^.?!\n]{0,60}\b(?:my|the|in)\b[^.?!\n]{0,50}\b" + _NOTE + r"\b", re.I)
_JOT = re.compile(r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:jot(?: that| this| it)? down|note(?: that| this| it)? down|make a note|take a note|write(?: that| this| it)? down)\b", re.I)
_TRACK = re.compile(r"\b(?:keep track of|track|don'?t let me forget|remind me (?:about|of)|log)\b", re.I)
_CREATE_VERB = re.compile(r"\b(?:create|make|write|add|save|jot|take|start|new|put|append)\b", re.I)


def apple_intent(text: str, previous_reply: str = "") -> str | None:
    """'event_create' | 'event_list' | 'note_create' | 'note_append' | 'note_read' | None."""
    t = (text or "").strip()
    if not t or len(t) > 4000: return None
    if previous_reply.rstrip().endswith(ASK_MARK): return "event_create"          # the answer to "when should it be?"
    if _META.search(t): return None
    if _EV_LIST.search(t) and not _CREATE_VERB.search(t): return "event_list"
    if _EV_CREATE.search(t) and not re.search(r"\bnotes?\b", t, re.I): return "event_create"
    if re.search(r"\bnotes?\b", t, re.I) and not _NOT_APPLE.search(t):
        if _NOTE_APPEND.search(t): return "note_append"
        if _NOTE_CREATE.search(t): return "note_create"
        if _NOTE_READ.search(t): return "note_read"
    if _EV_CREATE.search(t): return "event_create"
    if _JOT.search(t) and not _NOT_APPLE.search(t): return "note_create"
    if _TRACK.search(t):                                                   # "I have a haircut Wednesday 11am, keep track of it"
        w = parse_when(t, datetime.now())
        if w.day and (w.start or w.all_day): return "event_create"
    return None


# ------------------------------------------------------------------ dates and times (rules, no model)
_WD = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MON = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_NUMW = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "half an": 0.5, "half a": 0.5}
_AMPM = r"(a\.?m\.?|p\.?m\.?)"


@dataclass
class When:
    day: date | None = None
    start: dtime | None = None
    end: dtime | None = None
    minutes: int | None = None
    all_day: bool = False
    until: date | None = None                     # for "this week" style listings


def _year_for(m: int, d: int, today: date) -> date | None:
    try: x = date(today.year, m, d)
    except ValueError: return None
    if x < today - timedelta(days=1):
        try: x = date(today.year + 1, m, d)
        except ValueError: return None
    return x


def _h(h: int, mi: int, mer: str | None, hint_pm: bool) -> dtime | None:
    if mer:
        pm = mer.lower().startswith("p")
        if h == 12: h = 0 if not pm else 12
        elif pm: h += 12
    elif h <= 12 and (hint_pm or 1 <= h <= 6):
        if h != 12: h += 12
    if not (0 <= h <= 23 and 0 <= mi <= 59): return None
    return dtime(h, mi)


def parse_when(text: str, now: datetime) -> When:
    t = " " + (text or "").lower().replace("’", "'") + " "
    today = now.date(); w = When()
    # ---- the day ----
    if re.search(r"\bday after tomorrow\b", t): w.day = today + timedelta(days=2)
    elif re.search(r"\b(?:tomorrow|tmrw|tmr)\b", t): w.day = today + timedelta(days=1)
    elif re.search(r"\b(?:today|tonight|this (?:morning|afternoon|evening))\b", t): w.day = today
    if w.day is None and (m := re.search(r"\bin (\d+|a|one|two|three|four|five|six|seven) (day|days|week|weeks)\b", t)):
        n = int(m.group(1)) if m.group(1).isdigit() else _NUMW.get(m.group(1), 1)
        w.day = today + timedelta(days=n * (7 if m.group(2).startswith("week") else 1))
    if w.day is None and (m := re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)):
        try: w.day = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError: pass
    if w.day is None:
        mon = "(" + "|".join(_MON) + r")[a-z]*\.?"
        m = re.search(r"\b" + mon + r"\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*(\d{4}))?", t) or None
        if m: mm, dd, yy = _MON.index(m.group(1)[:3]) + 1, int(m.group(2)), m.group(3)
        elif (m := re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + mon + r"(?:,?\s*(\d{4}))?", t)):
            mm, dd, yy = _MON.index(m.group(2)[:3]) + 1, int(m.group(1)), m.group(3)
        if m:
            try: w.day = date(int(yy), mm, dd) if yy else _year_for(mm, dd, today)
            except ValueError: w.day = None
    if w.day is None and (m := re.search(r"\b(next|this|coming|on)?\s*(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(?:day|nesday|sday|urday|rsday)?\b", t)):
        key = m.group(2)[:3]
        wd = next(i for i, d in enumerate(_WD) if d.startswith(key))
        ahead = (wd - today.weekday()) % 7
        if ahead == 0 and m.group(1) == "next": ahead = 7
        w.day = today + timedelta(days=ahead)
    if re.search(r"\b(?:this|the) week\b", t) and not w.day:
        w.day, w.until = today, today + timedelta(days=6 - today.weekday())
    elif re.search(r"\bnext week\b", t) and not w.day:
        start = today + timedelta(days=7 - today.weekday()); w.day, w.until = start, start + timedelta(days=6)
    # ---- the time ----
    hint_pm = bool(re.search(r"\b(?:tonight|evening|night|afternoon|dinner|pm)\b", t))
    rng = re.search(r"\b(?:from\s+)?(\d{1,2})(?::(\d{2}))?\s*" + _AMPM + r"?\s*(?:-|–|to|until|till)\s*(\d{1,2})(?::(\d{2}))?\s*" + _AMPM + r"?(?![\d-])", t)
    if rng and (rng.group(3) or rng.group(6) or rng.group(2) or rng.group(5)) and not re.match(r"\d{4}", t[rng.start():].strip()):
        h1, m1, a1, h2, m2, a2 = int(rng.group(1)), int(rng.group(2) or 0), rng.group(3), int(rng.group(4)), int(rng.group(5) or 0), rng.group(6)
        end = _h(h2, m2, a2, hint_pm)
        start = _h(h1, m1, a1 or a2, hint_pm)
        if start and end and start >= end and not a1: start = _h(h1, m1, None, False) if h1 < 12 else start
        if start and end and start < end: w.start, w.end = start, end
    if w.start is None:
        m = (re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*" + _AMPM + r"(?![a-z])", t)
             or re.search(r"\b(?:at|@|by|around)\s*(\d{1,2}):(\d{2})()\b", t)
             or re.search(r"(?<![\d-])\b(\d{1,2}):(\d{2})()\b", t)
             or re.search(r"\b(?:at|@|around)\s+(\d{1,2})()()(?!\s*(?:st|nd|rd|th|%|days?|weeks?|people|min|minutes|hours?))\b", t))
        if m:
            h, mi, mer = int(m.group(1)), int(m.group(2) or 0), m.group(3) or None
            w.start = dtime(h, mi) if (mer is None and m.group(2) and h >= 13) else _h(h, mi, mer, hint_pm)
        elif re.search(r"\bnoon\b|\bmidday\b", t): w.start = dtime(12, 0)
        elif re.search(r"\bmidnight\b", t): w.start = dtime(0, 0)
    if (m := re.search(r"\bfor (\d+(?:\.\d+)?|an?|one|two|three|four|half an?) (hours?|hrs?|minutes?|mins?)\b", t)):
        n = float(m.group(1)) if m.group(1)[0].isdigit() else _NUMW.get(m.group(1), 1)
        w.minutes = int(n * (60 if m.group(2).startswith("h") else 1))
        if re.search(r"\band a half\b", t[m.end():m.end() + 14]): w.minutes += 30
    if re.search(r"\ball[- ]day\b", t) or (w.start is None and re.search(r"\b(?:birthday|holiday|vacation|anniversary|day off|trip)\b", t)):
        w.all_day = True
    return w


def date_table(now: datetime) -> str:
    today = now.date()
    rows = [f"today = {today:%A} {today.isoformat()}", f"tomorrow = {(today + timedelta(days=1)):%A} {(today + timedelta(days=1)).isoformat()}"]
    for i in range(2, 8):
        d = today + timedelta(days=i); rows.append(f"{d:%A} = {d.isoformat()}")
    return "; ".join(rows)


# ------------------------------------------------------------------ the small JSON forms the model fills
EVENT_SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string"}, "date": {"type": "string"}, "start_time": {"type": "string"}, "end_time": {"type": "string"},
    "all_day": {"type": "boolean"}, "location": {"type": "string"}, "notes": {"type": "string"}, "calendar": {"type": "string"}},
    "required": ["title", "date", "start_time", "end_time", "all_day", "location", "notes", "calendar"]}
NOTE_SCHEMA = {"type": "object", "properties": {"title": {"type": "string"}, "body": {"type": "string"}, "folder": {"type": "string"}},
               "required": ["title", "body", "folder"]}
APPEND_SCHEMA = {"type": "object", "properties": {"note": {"type": "string"}, "text": {"type": "string"}}, "required": ["note", "text"]}
FIND_SCHEMA = {"type": "object", "properties": {"search": {"type": "string"}}, "required": ["search"]}

_EVENT_SYS = ("Fill in a calendar event from the user's request. Reply with JSON only:\n"
              '{"title": "short name of the event", "date": "YYYY-MM-DD", "start_time": "HH:MM (24 hour) or empty", '
              '"end_time": "HH:MM or empty", "all_day": true/false, "location": "place or empty", "notes": "extra details or empty", '
              '"calendar": "one of the calendar names or empty"}\n'
              "Use the dates below; never invent a date or time the user did not give (leave it empty). "
              "The title is what the event is (\"Dentist\", \"Lunch with Asha\"), not the date or time.")
_NOTE_SYS = ("Write an Apple Notes note for the user. Reply with JSON only:\n"
             '{"title": "short title", "body": "the note text; one item per line, start list items with - ", "folder": "one of the folder names or empty"}\n'
             "Write the content the user asked for. Plain text, no Markdown headings.")
_APPEND_SYS = ('The user wants to add text to one of their existing Apple Notes. Reply with JSON only: {"note": "name of the note to add to", '
               '"text": "the exact text to add; one item per line, list items start with - "}')
_FIND_SYS = 'The user wants to look at their Apple Notes. Reply with JSON only: {"search": "one to three words to find the note by its title or content"}'


def json_obj(raw: str) -> dict:
    t = re.sub(r"(?s)<think>.*?</think>", "", raw or "").strip()
    if t.startswith("```"):
        t = t.strip("`"); nl = t.find("\n"); t = t[nl + 1:] if nl >= 0 else t
    s, e = t.find("{"), t.rfind("}")
    if s < 0 or e <= s: return {}
    try: obj = json.loads(t[s:e + 1])
    except json.JSONDecodeError:
        try: obj = json.loads(re.sub(r",\s*}", "}", t[s:e + 1]).replace("\n", "\\n"))
        except json.JSONDecodeError: return {}
    return obj if isinstance(obj, dict) else {}


async def fill_form(stream, model: str, system: str, user: str, schema: dict, max_tokens: int = 500, timeout: float = 150) -> dict:
    msgs = [ChatMessage("system", system), ChatMessage("user", user)]

    async def once(opts):
        out = []
        async for c in stream(model, msgs, **opts):
            if c.delta: out.append(c.delta)
        return "".join(out)
    raw = ""
    try: raw = await asyncio.wait_for(once(task_opts(max_tokens, temperature=0.1, format=schema)), timeout)
    except asyncio.TimeoutError: raise
    except Exception:
        raw = ""
    obj = json_obj(raw)
    if not obj:                                                   # engines without JSON schemas: ask once more, plainly
        raw = await asyncio.wait_for(once(task_opts(max_tokens, temperature=0.1)), timeout)
        obj = json_obj(raw)
    return obj


def _s(v, n: int = 300) -> str:
    return str(v).strip()[:n] if isinstance(v, (str, int, float)) and str(v).strip().lower() not in ("none", "null", "n/a", "empty") else ""


def _pick(name: str, choices: list, text: str) -> str:
    """A calendar/folder the user named, else the model's choice if it exists, else ''."""
    low = (text or "").lower()
    for c in sorted(choices, key=len, reverse=True):
        if re.search(r"(?:\b|^)" + re.escape(c.lower()) + r"\s+(?:calendar|cal|folder)\b|\b(?:calendar|folder)\s+(?:called\s+|named\s+)?[\"']?" + re.escape(c.lower()) + r"\b", low):
            return c
    n = (name or "").strip().lower()                  # a small model's own pick counts only if the user said that name somewhere
    return next((c for c in choices if c.lower() == n and re.search(r"\b" + re.escape(n) + r"\b", low)), "")


_CALLED = re.compile(r"\b(?:called|titled|named|title)\s*:?\s*[\"“']([^\"”'\n]{1,80})[\"”']|\b(?:called|titled|named)\s+([^\"”'\n,.!?]{1,60}?)(?=\s+(?:with|that|about|in|on|at|for|saying|to|and)\b|[,.!?]|$)", re.I)


def _title_from_text(text: str) -> str:
    m = _CALLED.search(text or "")
    return (m.group(1) or m.group(2)).strip() if m else ""


@dataclass
class EventPlan:
    title: str = ""
    start: datetime | None = None
    end: datetime | None = None
    all_day: bool = False
    location: str = ""
    notes: str = ""
    calendar: str = ""
    missing: str = ""

    def as_args(self) -> dict:
        fmt = (lambda d: d.date().isoformat()) if self.all_day else (lambda d: d.isoformat(timespec="minutes"))
        return {"title": self.title, "start": fmt(self.start) if self.start else None, "end": fmt(self.end) if self.end else None,
                "all_day": self.all_day, "location": self.location or None, "notes": self.notes or None, "calendar": self.calendar or None}


def default_calendar(calendars: list) -> str:
    for want in ("home", "personal", "calendar"):
        hit = next((c for c in calendars if c.lower() == want), None)
        if hit: return hit
    return calendars[0] if calendars else ""


def _clock(v: str) -> dtime | None:
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?\s*", v or "", re.I)
    if not m: return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if m.group(3):
        pm = m.group(3).lower().startswith("p"); h = (0 if h == 12 else h) + (12 if pm else 0)
    return dtime(h, mi) if 0 <= h <= 23 and 0 <= mi <= 59 else None


def plan_event(form: dict, text: str, now: datetime, calendars: list) -> EventPlan:
    """Rules win over the model for the day and the time; the model fills what rules can't (title, place, notes)."""
    w = parse_when(text, now)
    p = EventPlan()
    p.title = _title_from_text(text) or _s(form.get("title"), 200)
    p.location, p.notes = _s(form.get("location"), 300), _s(form.get("notes"), 2000)
    p.calendar = _pick(_s(form.get("calendar")), calendars, text) or default_calendar(calendars)
    if p.location and (p.location.lower() in (c.lower() for c in calendars) or p.location.lower() in ("calendar", "my calendar", "home")) \
            and not re.search(r"\b(?:at|in)\s+(?:the\s+)?" + re.escape(p.location) + r"\b(?!\s+calendar)", text, re.I):
        p.location = ""                                                         # "in my Work calendar" is not a place
    day = w.day
    if day is None:
        try: day = date.fromisoformat(_s(form.get("date"))[:10])
        except ValueError: day = None
        if day and day < now.date() - timedelta(days=1): day = None           # a small model's made-up past date
    p.all_day = w.all_day or (bool(form.get("all_day") is True) and w.start is None)
    start = w.start or (None if p.all_day else _clock(_s(form.get("start_time"))))
    if not p.title: p.missing = "What should the event be called?"
    elif day is None and start is not None: day = now.date() if datetime.combine(now.date(), start) > now else now.date() + timedelta(days=1)
    if not p.missing and day is None: p.missing = f"When should **{p.title}** be?"
    elif not p.missing and start is None and not p.all_day: p.missing = f"What time should **{p.title}** be on {day:%A %-d %B}? (Or say \"all day\".)"
    if p.missing: return p
    if p.all_day:
        p.start = datetime.combine(day, dtime(0, 0)); p.end = p.start + timedelta(days=1); return p
    p.start = datetime.combine(day, start)
    said_end = bool(re.search(r"\b(?:until|till|to|through)\s+(?:about\s+)?\d|\bend(?:s|ing)?\s+(?:at|by)\b|\bfinish(?:es)?\s+(?:at|by)\b|\d\s*[-–]\s*\d", text, re.I))
    end = w.end or (_clock(_s(form.get("end_time"))) if said_end else None)        # small models like to invent an end time
    p.end = p.start + timedelta(minutes=w.minutes) if w.minutes else (datetime.combine(day, end) if end else None)
    if p.end is None or p.end <= p.start: p.end = p.start + timedelta(hours=1)
    return p


def note_html(title: str, body: str) -> str:
    out = [f"<div><h1>{html.escape(title)}</h1></div>"] if title else []
    items: list = []
    def flush():
        if items: out.append("<ul>" + "".join(f"<li>{html.escape(i)}</li>" for i in items) + "</ul>"); items.clear()
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        s = line.strip()
        if title and s.lstrip("# ").strip() == title.strip() and len(out) == 1 and not items: continue      # the model repeated the title
        m = re.match(r"^(?:[-*•]|\d+[.)])\s+(.*)", s)
        if m: items.append(m.group(1)); continue
        flush()
        out.append(f"<div>{html.escape(s.lstrip('# '))}</div>" if s else "<div><br></div>")
    flush()
    return "".join(out)


# ------------------------------------------------------------------ AppleScript (values always arrive as arguments)
_FMT = '''
on pad(n)
  if n < 10 then return "0" & (n as text)
  return n as text
end pad
on iso(d)
  return ((year of d) as text) & "-" & my pad((month of d) as integer) & "-" & my pad(day of d) & "T" & my pad(hours of d) & ":" & my pad(minutes of d)
end iso
on mk(y, mo, d, h, mi)
  set t to current date
  set day of t to 1
  set year of t to y
  set month of t to mo
  set day of t to d
  set hours of t to h
  set minutes of t to mi
  set seconds of t to 0
  return t
end mk
'''
LIST_CALENDARS = '''on run argv
  tell application "Calendar"
    set out to ""
    repeat with c in (every calendar whose writable is true)
      set out to out & (name of c) & linefeed
    end repeat
    return out
  end tell
end run'''
CREATE_EVENT = _FMT + '''on run argv
  set calName to item 1 of argv
  set sd to my mk((item 3 of argv) as integer, (item 4 of argv) as integer, (item 5 of argv) as integer, (item 6 of argv) as integer, (item 7 of argv) as integer)
  set ed to my mk((item 8 of argv) as integer, (item 9 of argv) as integer, (item 10 of argv) as integer, (item 11 of argv) as integer, (item 12 of argv) as integer)
  tell application "Calendar"
    if calName is "" then
      set cal to first calendar whose writable is true
    else
      set cal to first calendar whose name is calName
    end if
    set ev to make new event at end of events of cal with properties {summary:(item 2 of argv), start date:sd, end date:ed, allday event:((item 13 of argv) is "1")}
    if (item 14 of argv) is not "" then set location of ev to (item 14 of argv)
    if (item 15 of argv) is not "" then set description of ev to (item 15 of argv)
    return name of cal
  end tell
end run'''
LIST_EVENTS = _FMT + '''on run argv
  set sd to my mk((item 1 of argv) as integer, (item 2 of argv) as integer, (item 3 of argv) as integer, 0, 0)
  set ed to my mk((item 4 of argv) as integer, (item 5 of argv) as integer, (item 6 of argv) as integer, 0, 0)
  set out to ""
  tell application "Calendar"
    repeat with c in calendars
      set cn to name of c
      repeat with e in (every event of c whose start date < ed and end date > sd)
        set loc to ""
        try
          set loc to location of e
          if loc is missing value then set loc to ""
        end try
        set out to out & (summary of e) & tab & my iso(start date of e) & tab & my iso(end date of e) & tab & ((allday event of e) as text) & tab & loc & tab & cn & linefeed
      end repeat
    end repeat
  end tell
  return out
end run'''
LIST_FOLDERS = '''on run argv
  tell application "Notes"
    set out to ""
    repeat with f in folders of default account
      set out to out & (name of f) & linefeed
    end repeat
    return out
  end tell
end run'''
CREATE_NOTE = '''on run argv
  set fname to item 1 of argv
  tell application "Notes"
    if fname is "" then
      set f to default folder of default account
    else
      set f to first folder of default account whose name is fname
    end if
    set n to make new note at f with properties {body:(item 2 of argv)}
    return (name of n) & tab & (name of f)
  end tell
end run'''
FIND_NOTES = '''on run argv
  set q to item 1 of argv
  set out to ""
  tell application "Notes"
    set hits to (every note of default account whose name contains q)
    if (count of hits) is 0 then set hits to (every note of default account whose plaintext contains q)
    set k to 0
    repeat with n in hits
      set k to k + 1
      if k > 5 then exit repeat
      set out to out & "@@NOTE@@" & (name of n) & linefeed & (plaintext of n) & linefeed
    end repeat
  end tell
  return out
end run'''
RECENT_NOTES = '''on run argv
  set k to (item 1 of argv) as integer
  set out to ""
  tell application "Notes"
    set ns to every note of default account
    set c to count of ns
    if c < k then set k to c
    repeat with i from 1 to k
      set n to item i of ns
      set out to out & "@@NOTE@@" & (name of n) & linefeed & (plaintext of n) & linefeed
    end repeat
  end tell
  return out
end run'''
APPEND_NOTE = '''on run argv
  set q to item 1 of argv
  tell application "Notes"
    set hits to (every note of default account whose name is q)
    if (count of hits) is 0 then set hits to (every note of default account whose name contains q)
    if (count of hits) is 0 then return ""
    set n to item 1 of hits
    set body of n to (body of n) & (item 2 of argv)
    return name of n
  end tell
end run'''


def _friendly(err: str, app: str) -> str:
    e = err or ""
    if "-1743" in e or "Not authorized" in e or "not allowed" in e.lower():
        return (f"ArjunOS isn't allowed to use {app} yet. Allow it in System Settings → Privacy & Security → Automation "
                f"(ArjunOS → {app}), then ask again.")
    if "-1728" in e or "Can’t get" in e or "Can't get" in e: return f"{app} couldn't find that (the calendar or folder may have been renamed)."
    if "-1712" in e: return f"{app} took too long to answer."
    return f"{app} reported a problem: " + re.sub(r"\s+", " ", e)[:200]


async def osascript(script: str, args: list, timeout: float = 45.0) -> str:
    proc = await asyncio.create_subprocess_exec("/usr/bin/osascript", "-", *[str(a) for a in args],
                                                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try: out, err = await asyncio.wait_for(proc.communicate(script.encode()), timeout)
    except asyncio.TimeoutError:
        raise AppleError("-1712")
    finally:
        if proc.returncode is None:                     # timed out or cancelled: kill and reap, so no osascript is left behind
            try: proc.kill()
            except ProcessLookupError: pass
            await proc.wait()
    if proc.returncode: raise AppleError(err.decode(errors="replace").strip())
    return out.decode(errors="replace").rstrip("\n")


class AppleApps:
    """Notes and Calendar on this Mac. `runner` is replaceable for tests (it receives the script and its arguments)."""

    def __init__(self, policy: PolicyEngine | None = None, runner: Runner | None = None, clock=None):
        self.policy, self.run, self.clock = policy, runner or osascript, clock or (lambda: datetime.now().astimezone().replace(tzinfo=None))
        self._cals: tuple | None = None; self._folders: tuple | None = None
        if policy:
            policy.register_tool(NOTE_TOOL, Risk.SAFE); policy.register_tool(EVENT_TOOL, Risk.SAFE)

    def _allow(self, tool: str, target: str, args: dict):
        if not self.policy: return
        d = self.policy.authorize(ActionRequest(actor="agent", agent_id="jarvis", tool_id=tool, target=target[:200], args=args))
        if not d.allowed: raise AppleError(d.reason or "blocked by policy")

    async def _call(self, script: str, args: list, app: str) -> str:
        try: return await self.run(script, args)
        except AppleError as e: raise AppleError(_friendly(str(e), app)) from None
        except OSError as e: raise AppleError(f"{app} couldn't be reached: {e}") from None

    async def calendars(self) -> list:
        import time as _t
        if self._cals and _t.monotonic() - self._cals[0] < 600: return self._cals[1]
        names = [x for x in (await self._call(LIST_CALENDARS, [], "Calendar")).split("\n") if x.strip()]
        self._cals = (_t.monotonic(), names); return names

    async def folders(self) -> list:
        import time as _t
        if self._folders and _t.monotonic() - self._folders[0] < 600: return self._folders[1]
        names = list(dict.fromkeys(x for x in (await self._call(LIST_FOLDERS, [], "Notes")).split("\n") if x.strip()))
        self._folders = (_t.monotonic(), names); return names

    async def create_event(self, p: EventPlan) -> str:
        self._allow(EVENT_TOOL, p.title, p.as_args())
        s, e = p.start, p.end
        return await self._call(CREATE_EVENT, [p.calendar, p.title, s.year, s.month, s.day, s.hour, s.minute, e.year, e.month, e.day, e.hour, e.minute,
                                               "1" if p.all_day else "0", p.location, p.notes], "Calendar")

    async def events(self, start: date, end: date) -> list:
        raw = await self._call(LIST_EVENTS, [start.year, start.month, start.day, end.year, end.month, end.day], "Calendar")
        rows = []
        for line in raw.split("\n"):
            f = line.split("\t")
            if len(f) >= 6: rows.append({"title": f[0], "start": f[1], "end": f[2], "all_day": f[3] == "true", "location": f[4], "calendar": f[5]})
        return sorted(rows, key=lambda r: r["start"])

    async def create_note(self, title: str, body: str, folder: str = "") -> tuple:
        self._allow(NOTE_TOOL, title, {"chars": len(body), "folder": folder})
        out = await self._call(CREATE_NOTE, [folder, note_html(title, body)], "Notes")
        name, _, where = out.partition("\t")
        return name or title, where or folder

    async def append_note(self, note: str, text: str) -> str:
        self._allow(NOTE_TOOL, note, {"chars": len(text), "append": True})
        return await self._call(APPEND_NOTE, [note, note_html("", text)], "Notes")

    async def find_notes(self, query: str) -> list:
        raw = await self._call(FIND_NOTES, [query], "Notes")
        return [{"title": b.split("\n", 1)[0], "text": (b.split("\n", 1) + [""])[1].strip()} for b in raw.split("@@NOTE@@") if b.strip()]

    async def recent_notes(self, count: int = 5) -> list:
        """The newest notes first (Notes lists them by last change)."""
        raw = await self._call(RECENT_NOTES, [str(max(1, min(count, 10)))], "Notes")
        return [{"title": b.split("\n", 1)[0], "text": (b.split("\n", 1) + [""])[1].strip()} for b in raw.split("@@NOTE@@") if b.strip()]


# ------------------------------------------------------------------ one chat request, start to finish
@dataclass
class Result:
    say: str                                     # what the user reads (writes are confirmed in code, no second model round)
    tool: dict = field(default_factory=dict)     # the activity row for the app
    for_model: str | None = None                 # reads: data handed back to the model to answer with


async def handle(apps: AppleApps, stream, model: str, kind: str, text: str, previous_reply: str = "", earlier_request: str = "") -> Result:
    now = apps.clock()
    if kind == "event_create":
        req = (earlier_request + "\n" + text).strip() if earlier_request else text
        try: cals = await apps.calendars()
        except AppleError: cals = []
        user = f"Dates: {date_table(now)}. Now: {now:%H:%M}.\nCalendars: {', '.join(cals) or 'default'}\n\nRequest: {req}"
        if previous_reply: user += f"\n\nEarlier reply in this chat (for context only):\n{previous_reply[:1500]}"
        form = await fill_form(stream, model, _EVENT_SYS, user, EVENT_SCHEMA)
        p = plan_event(form, req, now, cals)
        if p.missing:
            return Result(f"{p.missing} {ASK_MARK}", {"name": "calendar", "args": {"title": p.title, "asked": True}, "status": "done"})
        where = await apps.create_event(p)
        when = f"{p.start:%A %-d %B}" + ("" if p.all_day else f", {p.start:%H:%M}–{p.end:%H:%M}")
        say = f"Added **{p.title}** to your {where} calendar: {when}" + (f" at {p.location}" if p.location else "") + "."
        return Result(say, {"name": "calendar", "args": {**p.as_args(), "calendar": where}, "status": "done"})
    if kind == "event_list":
        w = parse_when(text, now)
        start = w.day or now.date(); end = (w.until or start) + timedelta(days=1)
        rows = await apps.events(start, end)
        label = f"{start:%A %-d %B}" + (f" to {w.until:%A %-d %B}" if w.until else "")
        lines = [f"- {r['start'][11:16] if not r['all_day'] else 'all day'}"
                 + (f" ({r['start'][:10]})" if w.until else "") + f" {r['title']}" + (f" @ {r['location']}" if r['location'] else "") + f" [{r['calendar']}]" for r in rows[:40]]
        rel = {0: " (today)", 1: " (tomorrow)"}.get((start - now.date()).days, "") if not w.until else ""
        data = (f"Today is {now:%A %-d %B}. The user's calendar for {label}{rel} has {len(rows)} event(s):\n"
                + ("\n".join(lines) if lines else "(nothing scheduled)"))
        return Result("", {"name": "calendar", "args": {"read": label, "count": len(rows)}, "status": "done"}, data)
    if kind == "note_create":
        try: folders = await apps.folders()
        except AppleError: folders = []
        refers = bool(previous_reply) and re.search(r"\b(?:this|that|it|above|your (?:answer|reply|list|response))\b", text, re.I)
        user = f"Folders: {', '.join(folders) or 'Notes'}\n\nRequest: {text}"
        if previous_reply: user += f"\n\nEarlier reply in this chat:\n{previous_reply[:4000]}"
        form = await fill_form(stream, model, _NOTE_SYS, user, NOTE_SCHEMA, max_tokens=1500)
        title = _title_from_text(text) or _s(form.get("title"), 120) or "New note"
        body = previous_reply.strip() if refers else str(form.get("body") or "").strip()
        if not body and not refers: body = re.sub(r"^.*?\bnotes?\b\s*(?:that|saying|:|about)?\s*", "", text, flags=re.I | re.S).strip() or text
        folder = _pick(_s(form.get("folder")), folders, text)
        name, where = await apps.create_note(title, body, folder)
        return Result(f"Saved a note **{name}** in Apple Notes" + (f" ({where})" if where else "") + ".",
                      {"name": "apple_notes", "args": {"title": name, "folder": where}, "status": "done", "output": body[:600]})
    if kind == "note_append":
        m = _NOTE_APPEND.search(text)
        form = await fill_form(stream, model, _APPEND_SYS, f"Request: {text}", APPEND_SCHEMA)
        target = (m.group(1).strip() if m else "") or _s(form.get("note"), 120)
        add = str(form.get("text") or "").strip()
        if not add and m: add = re.sub(r"^\s*(?:add|append|put|include|write)\s+", "", text[:m.start(1)], flags=re.I)
        add = re.sub(r"\s+(?:to|in|into|onto)\s+(?:my|the)\s*$", "", add.strip(), flags=re.I)
        got = await apps.append_note(target, add) if target and add else ""
        if not got:
            return Result(f"I couldn't find a note called \"{target}\" in Apple Notes. Want me to create it instead?",
                          {"name": "apple_notes", "args": {"title": target}, "status": "error", "error": "note not found"})
        return Result(f"Added to your note **{got}**.", {"name": "apple_notes", "args": {"title": got, "appended": True}, "status": "done", "output": add[:600]})
    if kind == "note_read":
        form = await fill_form(stream, model, _FIND_SYS, f"Request: {text}", FIND_SCHEMA, max_tokens=60)
        q = _s(form.get("search"), 60)
        m = re.search(r"\b(?:my|the)\s+([^.?!\n]{1,40}?)\s+notes?\b", text, re.I)
        if m and m.group(1).lower() not in ("apple", "latest", "last", "recent", "all"): q = m.group(1).strip()
        if _RECENT_NOTES.search(text) and not [w for w in re.findall(r"[a-z]+", q.lower()) if w not in _GENERIC_NOTE_WORDS]:
            n = _count_in(text)                                   # "my three most recent notes": list the newest, don't search for those words
            hits = await apps.recent_notes(n)
            data = (f"The user's {len(hits)} most recent Apple Notes, newest first:\n\n" + "\n\n".join(f"## {h['title']}\n{h['text'][:1500]}" for h in hits)) if hits else "Apple Notes has no notes."
            return Result("", {"name": "apple_notes", "args": {"read": "recent", "count": len(hits)}, "status": "done"}, data)
        hits = await apps.find_notes(q) if q else []
        data = (f"Apple Notes matching \"{q}\":\n\n" + "\n\n".join(f"## {h['title']}\n{h['text'][:3000]}" for h in hits)) if hits else f"No Apple Notes match \"{q}\"."
        return Result("", {"name": "apple_notes", "args": {"read": q, "count": len(hits)}, "status": "done"}, data)
    raise AppleError("unknown request")



_RECENT_NOTES = re.compile(r"\b(?:recent|latest|last|newest|new)\b", re.I)
_GENERIC_NOTE_WORDS = {"apple", "notes", "note", "recent", "latest", "last", "newest", "new", "most", "my", "the", "all", "titles", "title", "of", "few",
                       "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "couple", "several", "some", "a"}
_NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "couple": 2}


def _count_in(text: str, default: int = 5) -> int:
    m = re.search(r"\b(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|couple)\b", text, re.I)
    if not m: return default
    w = m.group(1).lower()
    return max(1, min(10, int(w) if w.isdigit() else _NUMBER_WORDS[w]))


TAG_LINES = ("<calendar>what the user wants, in their words</calendar> — add an event to the user's Calendar, or read what is on it.\n"
             "<applenotes>what the user wants, in their words</applenotes> — create a note in Apple Notes, add to one, or read one.")


def tag_kind(tag: str, arg: str) -> str:
    """A model asked through a tag: decide what it wants from its own words."""
    k = apple_intent(arg)
    if tag == "calendar":
        return k if k in ("event_create", "event_list") else ("event_list" if re.search(r"^\s*(?:what|show|list|read|check)\b", arg, re.I) else "event_create")
    if k in ("note_create", "note_append", "note_read"): return k
    return "note_read" if re.search(r"^\s*(?:read|find|show|what|search|open)\b", arg, re.I) else "note_create"
