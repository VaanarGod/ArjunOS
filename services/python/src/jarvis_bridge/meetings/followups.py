# SPDX-License-Identifier: AGPL-3.0-only
"""Meeting follow-ups: the '## Action items' of a meeting's notes as draft to-dos.

Nothing is written to Reminders here. The app shows the drafts, the user edits and ticks the ones they want, and only after they press
"Add to Reminders" does the app save them (EventKit) and tell us which ones, so the meeting remembers what was already added.
The drafts are re-read from summary.md each time, so they follow the notes; followups.json only records what was saved.
"""
from __future__ import annotations
import json, re
from datetime import date, datetime, timedelta
from pathlib import Path

MAX_ITEMS = 40
MINE = {"you", "me", "i", "myself"}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
NOTHING = re.compile(r"^(none|n/?a|no action items?.*|nothing.*)\.?$", re.I)
HEADING = re.compile(r"^\s*#{1,6}\s*(.+?)\s*#*\s*$")
BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(?:\[[ xX]?\]\s*)?(.+?)\s*$")
DUE_TAIL = re.compile(r"(?:,|;|\s[-–—]|\()?\s*\b(?:by|before|due|on|until)\s+([^,;()]+?)\)?\s*\.?$", re.I)
PAREN_TAIL = re.compile(r"\s*\(\s*([^()]+?)\s*\)\s*\.?$")


def action_items(summary: str, started: float | None = None) -> list:
    """The bullets under an 'Action items' heading, as {id, title, owner, mine, due (YYYY-MM-DD or None), due_text}."""
    base = datetime.fromtimestamp(started).date() if started else date.today()
    out, inside = [], False
    for line in (summary or "").splitlines():
        h = HEADING.match(line)
        if h:
            inside = re.sub(r"[*_`:]", "", h.group(1)).strip().lower() in ("action items", "action item", "to-dos", "todos", "to do", "follow-ups", "next steps")
            continue
        if not inside: continue
        b = BULLET.match(line)
        if not b: continue
        text = re.sub(r"[*_`]", "", b.group(1)).strip()
        if not text or NOTHING.match(text): continue
        owner, what = _owner(text)
        due, due_text, what = _due_clause(what, base)
        if not what: continue
        out.append({"id": f"a{len(out) + 1}", "title": what[:240], "owner": owner, "mine": owner.lower() in MINE if owner else True,
                    "due": due.isoformat() if due else None, "due_text": due_text})
        if len(out) >= MAX_ITEMS: break
    return out


def _owner(text: str) -> tuple:
    m = re.match(r"^([^:]{1,40}):\s*(.+)$", text)
    if not m or len(m.group(1).split()) > 5: return "", text
    return m.group(1).strip(), m.group(2).strip()


def _due_clause(text: str, base: date) -> tuple:
    m = DUE_TAIL.search(text) or PAREN_TAIL.search(text)
    if not m: return None, None, text
    when = m.group(1).strip()
    d = parse_due(when, base)
    if not d: return None, None, text
    return d, when, text[:m.start()].rstrip(" ,;-–—").strip()


def parse_due(s: str, base: date) -> date | None:
    """Plain phrases a model writes for 'by when': today, tomorrow, Friday, next Monday, end of week, next week, 2026-12-05, Dec 5, 5 December."""
    s = re.sub(r"\s+", " ", (s or "").strip().lower().rstrip("."))
    s = re.sub(r"^(the|this) ", "", s)
    if s in ("today", "tonight", "end of day", "eod", "end of today"): return base
    if s == "tomorrow": return base + timedelta(days=1)
    if s in ("end of week", "end of the week", "eow", "week's end"): return base + timedelta(days=(4 - base.weekday()) % 7)
    if s == "next week": return base + timedelta(days=7 - base.weekday())
    if s in ("end of month", "end of the month", "eom"):
        nxt = (base.replace(day=28) + timedelta(days=4)).replace(day=1)
        return nxt - timedelta(days=1)
    m = re.fullmatch(r"(next )?(mon|tue|wed|thu|fri|sat|sun)[a-z]*", s)
    if m:
        wd = [w[:3] for w in WEEKDAYS].index(m.group(2))
        ahead = (wd - base.weekday()) % 7 or 7
        if m.group(1) and ahead < 7 - base.weekday(): ahead += 7          # "next Friday" said on a Monday is the Friday after this one
        return base + timedelta(days=ahead)
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m: return _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"([a-z]{3})[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?", s) or None
    day_first = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)? (?:of )?([a-z]{3})[a-z]*\.?(?:,? (\d{4}))?", s)
    if m or day_first:
        mon, day, year = (m.group(1), m.group(2), m.group(3)) if m else (day_first.group(2), day_first.group(1), day_first.group(3))
        if mon not in MONTHS: return None
        d = _date(int(year) if year else base.year, MONTHS.index(mon) + 1, int(day))
        if d and not year and d < base - timedelta(days=30): d = _date(base.year + 1, d.month, d.day)
        return d
    return None


def _date(y: int, m: int, d: int) -> date | None:
    try: return date(y, m, d)
    except ValueError: return None


class FollowUps:
    """Reads drafts from a meeting folder and records which were added to Reminders."""
    def __init__(self, folder_for, clock):
        self.folder_for, self.clock = folder_for, clock

    def _saved(self, d: Path) -> dict:
        try: return json.loads((d / "followups.json").read_text()).get("saved", {})
        except (OSError, ValueError, AttributeError): return {}

    def get(self, mid: str) -> dict:
        d = self.folder_for(mid)
        meta = json.loads((d / "meta.json").read_text())
        s = d / "summary.md"
        items = action_items(s.read_text() if s.is_file() else "", meta.get("started"))
        saved = self._saved(d)
        for i in items: i["saved"] = i["id"] in saved and saved[i["id"]].get("source") == i["title"]
        return {"id": mid, "title": meta.get("title", ""), "items": items, "saved_count": len(saved)}

    def mark_saved(self, mid: str, items: list) -> dict:
        d = self.folder_for(mid)
        current = {i["id"]: i for i in self.get(mid)["items"]}
        saved = self._saved(d)
        for it in items:
            src = current.get(it.get("id"))
            if not src: continue
            saved[src["id"]] = {"source": src["title"], "title": str(it.get("title") or src["title"])[:240], "due": it.get("due"), "at": self.clock()}
        p = d / "followups.json"; p.write_text(json.dumps({"saved": saved})); p.chmod(0o600)
        return self.get(mid)
