# SPDX-License-Identifier: AGPL-3.0-only
"""The Photos reader: one knowledge item per DAY of photos, from what the Mac app exported with PhotoKit.

The bridge cannot use PhotoKit, so the app (Knowledge/PhotosExport.swift, after the user allows Photos) writes
`<state>/knowledge/photos/index.json` plus small 512 px JPEG thumbnails. Each photo row carries Apple's on-device recognition (Vision labels and any
text in the picture). When the knowledge model can see pictures, the runner asks it to describe a few photos of the day (`describe`), and Apple's
labels are the fallback when it can't or fails. Screenshots are left out. Nothing here touches the network.
"""
from __future__ import annotations
import base64, json, time
from datetime import datetime
from pathlib import Path
from .models import Artifact, Bucket, Candidate, Connector

PER_DAY = 6                         # photos of one day the vision model looks at (spread across the day)
DESCRIBE_PROMPT = ("Describe this photo in one plain sentence: what is happening, the place or kind of place, how many people, and any readable text. "
                   "Do not guess names.")


def photos_dir(state_dir: str | Path) -> Path: return Path(state_dir) / "knowledge" / "photos"


def _spread(rows: list, k: int) -> list:
    if len(rows) <= k: return rows
    step = (len(rows) - 1) / (k - 1)
    return [rows[round(i * step)] for i in range(k)]


class PhotosSource(Connector):
    kind = "photo"
    max_tokens = 4096

    def __init__(self, folder: str | Path, *, days: int = 730, now=time.time):
        self.folder, self.days, self._now = Path(folder), int(days), now
        self.health: dict = {}

    def _rows(self) -> list:
        try: data = json.loads((self.folder / "index.json").read_text())
        except (OSError, ValueError): return []
        cutoff = self._now() - self.days * 86400
        return [r for r in data.get("photos", []) if isinstance(r, dict) and float(r.get("date") or 0) >= cutoff and not r.get("screenshot")]

    def check(self) -> tuple[bool, str]:
        if not (self.folder / "index.json").is_file():
            return False, "No photos have been read yet. Allow Photos for ArjunOS, then press Run in Knowledge."
        return True, f"{len(self._rows()):,} photos from the last {self.days} days"

    def buckets(self, since: dict | None = None) -> list:
        days: dict = {}
        for r in self._rows(): days.setdefault(datetime.fromtimestamp(float(r["date"])).strftime("%Y-%m-%d"), []).append(r)
        items = []
        for day, rows in days.items():
            rows.sort(key=lambda r: float(r["date"]))
            last = float(rows[-1]["date"])
            items.append(((last, day), Candidate(f"photo:{day}", "photo", last, {"day": day, "count": len(rows), "photos": rows})))
        items.sort(key=lambda t: t[0], reverse=True)
        return [Bucket("photos:library", items)] if items else []

    def load(self, cand: Candidate) -> Artifact:
        rows, images, lines = cand.metadata.get("photos", []), [], []
        for i, r in enumerate(_spread(rows, PER_DAY), 1):
            when = datetime.fromtimestamp(float(r["date"])).strftime("%I:%M %p").lstrip("0")
            labels = ", ".join(str(x) for x in (r.get("labels") or [])[:8])
            text = " ".join(str(r.get("text") or "").split())[:200]
            lines.append(f"Photo {i} ({when}): " + (f"Apple sees: {labels}." if labels else "No labels.") + (f' Text in it: "{text}".' if text else ""))
            thumb = self.folder / str(r.get("thumb") or "")
            try:
                if thumb.is_file() and thumb.resolve().parent.parent == self.folder.resolve(): images.append((i, base64.b64encode(thumb.read_bytes()).decode()))
            except OSError: pass
        head = f"{cand.metadata.get('count', len(rows))} photos taken on {datetime.fromtimestamp(cand.item_date).strftime('%A, %b %d, %Y')}."
        return Artifact(cand, head + "\n" + "\n".join(lines), images)


async def describe_day(art: Artifact, ask) -> str:
    """Ask the vision model about each picked photo; a photo it fails on keeps Apple's line. Returns the new text, or "" if nothing was described."""
    lines = art.text.splitlines()
    head, rows, got = lines[0], lines[1:], 0
    for i, b64 in art.images:
        try: d = " ".join((await ask(DESCRIBE_PROMPT, b64) or "").split())[:300]
        except Exception: d = ""
        if d and 0 < i <= len(rows):
            label, _, rest = rows[i - 1].partition("): ")
            rows[i - 1] = f"{label}): {d} {rest}".strip(); got += 1
    return (head + "\n" + "\n".join(rows)) if got else ""


def photo_prompt(a: Artifact, today: float, *, contract: str, privacy: str, data_rule: str, wrap) -> str:
    return ("You curate a person's private knowledge base: only what genuinely matters in their life, for their AI to draw on. You see ONE DAY of the user's "
            "photos, described in words. Write a short summary of what the day was (an outing, a trip, an event, time with family or friends, school work), "
            "then decide if it belongs. Junk: days of only memes, random objects, documents photographed for a moment, or nothing meaningful. Never guess "
            f"who people are.\nToday is {datetime.fromtimestamp(today).strftime('%b %d, %Y')}.\n{data_rule}\n{wrap('photos', a.text)}\n\n"
            f'Write the summary in the third person ("the user").\n{privacy}\n{contract}')
