# SPDX-License-Identifier: Apache-2.0
# Adapted from Dodaios dodaios/self_build/miner.py (thresholds and clustering: requests grouped by content-word stems,
# "three times on three different days" before anything is proposed, daily habits within a two-hour spread, a domain of
# several needs as the only route to a new agent) and dodaios/self_build/undo.py (one undo for every kind of artefact).
# Copyright Dodaios contributors, Apache-2.0 (see LICENSES/Apache-2.0.txt and NOTICE). Rewritten for ArjunOS: it reads the
# person's own messages from the local conversation index, needs no model, and only PROPOSES; nothing is built until the
# user accepts, and every accepted change can be viewed and reverted.
"""“Built for you”: notice repeated requests and propose a skill, a routine or a specialist agent."""
from __future__ import annotations
import re, time
from collections import Counter
from datetime import datetime
from pathlib import Path
from .jsonstore import JsonFile, new_id

STEM_CHARS = 6
MIN_CHARS = 8
MATCH_SHARED = 2
MATCH_JACCARD = 0.5
WINDOW_DAYS = 28
REPEAT_TIMES, REPEAT_DAYS = 3, 3
DAILY_DAYS, DAILY_WINDOW_DAYS, DAILY_SPREAD_MIN = 4, 14, 120
DOMAIN_NEEDS, DOMAIN_NEED_TIMES, DOMAIN_TURNS = 3, 2, 10
SCHEDULE_LEAD_MIN = 15
DAY = 86400

_STOP = set("""a an the and or but if then so to of in on at by for with from about into over under is are was were be been being am do does did
have has had i you he she it we they me my your our their this that these those what which who whom how when where why can could
would should will shall may might must please pls thanks thank just also again some any more most very really make give tell show
let get got want need like help hi hello hey ok okay yes no not""".split())


def stems(text: str) -> frozenset:
    return frozenset(w[:STEM_CHARS] for w in re.findall(r"[^\W\d_]{3,}", (text or "").lower()) if w not in _STOP)


def same_need(a: frozenset, b: frozenset) -> bool:
    if not a or not b: return False
    shared = len(a & b)
    if min(len(a), len(b)) <= 2: return a == b
    return shared >= MATCH_SHARED and shared / len(a | b) >= MATCH_JACCARD


def cluster(rows: list) -> list:
    """rows: [(text, ts, conv)] -> clusters [{"stems", "rows"}] (greedy, newest last)."""
    out: list = []
    for text, ts, conv in rows:
        if len(text.strip()) < MIN_CHARS: continue
        s = stems(text)
        if not s: continue
        hit = next((c for c in out if same_need(c["stems"], s)), None)
        if hit is None: out.append({"stems": s, "rows": [(text, ts, conv)]})
        else: hit["rows"].append((text, ts, conv)); hit["stems"] = hit["stems"] | s if len(hit["stems"]) < 12 else hit["stems"]
    return out


def _days(rows) -> set: return {datetime.fromtimestamp(ts).date() for _, ts, _ in rows}


def _minutes(ts: float) -> int:
    d = datetime.fromtimestamp(ts); return d.hour * 60 + d.minute


def _spread(mins: list) -> int:
    return max(mins) - min(mins) if mins else 0


def find_needs(rows: list, now: float | None = None) -> list:
    """Deterministic proposals from the person's own messages. Each: kind (skill|routine|agent), signature, reason, examples, extra."""
    now = now or time.time()
    rows = [r for r in rows if r[1] and now - r[1] <= WINDOW_DAYS * DAY]
    needs: list = []
    clusters = cluster(sorted(rows, key=lambda r: r[1]))
    for c in clusters:
        sig = " ".join(sorted(c["stems"]))[:200]
        days = _days(c["rows"])
        ex = [t for t, _, _ in c["rows"][-3:]]
        recent = [r for r in c["rows"] if now - r[1] <= DAILY_WINDOW_DAYS * DAY]
        rdays = _days(recent)
        mins = sorted(_minutes(ts) for _, ts, _ in recent)
        if len(rdays) >= DAILY_DAYS and _spread(mins) <= DAILY_SPREAD_MIN:
            at = max(0, sorted(mins)[len(mins) // 2] - SCHEDULE_LEAD_MIN)
            needs.append({"kind": "routine", "signature": sig, "reason": f"You asked this on {len(rdays)} different days, around the same time.",
                          "examples": ex, "extra": {"at": f"{at // 60:02d}:{at % 60:02d}"}})
        elif len(c["rows"]) >= REPEAT_TIMES and len(days) >= REPEAT_DAYS:
            needs.append({"kind": "skill", "signature": sig, "reason": f"You asked for this {len(c['rows'])} times on {len(days)} different days.",
                          "examples": ex, "extra": {}})
    # domain: several repeated needs that share one theme word -> a specialist agent
    repeated = [c for c in clusters if len(c["rows"]) >= DOMAIN_NEED_TIMES]
    theme = Counter(s for c in repeated for s in c["stems"])
    for word, n in theme.most_common(3):
        group = [c for c in repeated if word in c["stems"]]
        turns = sum(len(c["rows"]) for c in group)
        if n >= DOMAIN_NEEDS and turns >= DOMAIN_TURNS:
            needs.append({"kind": "agent", "signature": f"domain:{word}", "reason": f"{len(group)} related kinds of request ({turns} messages) about “{word}”.",
                          "examples": [c["rows"][-1][0] for c in group[:3]], "extra": {"theme": word}})
            break
    return needs


class BuiltForYou:
    def __init__(self, root: Path, *, history, skills, routines, routine_planner, specialists, audit=None):
        self.ledger = JsonFile(Path(root) / "built_for_you.json", {"proposals": [], "settings": {"enabled": True}})
        self.history, self.skills, self.routines, self.plan, self.specialists = history, skills, routines, routine_planner, specialists
        self.audit = audit or (lambda **kw: None)

    def settings(self) -> dict:
        return {"enabled": bool(self.ledger.read().get("settings", {}).get("enabled", True))}

    def configure(self, enabled: bool) -> dict:
        self.ledger.update(lambda d: d.setdefault("settings", {}).__setitem__("enabled", bool(enabled))); return self.settings()

    def list(self) -> list:
        return list(reversed(self.ledger.read().get("proposals", [])))

    def scan(self, now: float | None = None) -> dict:
        if not self.settings()["enabled"]: return {"new": 0, "disabled": True}
        rows = self.history.user_rows(days=WINDOW_DAYS)
        found = find_needs(rows, now)
        def f(d):
            props = d.setdefault("proposals", [])
            known = {(p["kind"], p["signature"]) for p in props}
            new = 0
            for n in found:
                if (n["kind"], n["signature"]) in known: continue      # never proposed twice, even after a decline
                props.append({"id": new_id("bfy"), "state": "proposed", "created": time.time(), **n, "title": _title(n)}); new += 1
            d["proposals"] = props[-300:]
            return new
        new = self.ledger.update(f)
        return {"new": new, "scanned": len(rows)}

    def _get(self, pid: str) -> dict:
        p = next((x for x in self.ledger.read().get("proposals", []) if x["id"] == pid), None)
        if p is None: raise KeyError(pid)
        return p

    def _set(self, pid: str, **fields) -> dict:
        def f(d):
            for p in d.get("proposals", []):
                if p["id"] == pid: p.update(fields); return dict(p)
            raise KeyError(pid)
        return self.ledger.update(f)

    def decline(self, pid: str) -> dict:
        return self._set(pid, state="declined", decided=time.time())

    def accept(self, pid: str) -> dict:
        p = self._get(pid)
        if p["state"] != "proposed": raise ValueError("This proposal was already decided.")
        ex = p["examples"][-1] if p["examples"] else p["title"]
        if p["kind"] == "skill":
            sk = self.skills.add(title=p["title"], problem=f"The user asks things like: “{ex[:200]}”",
                                 steps=["Check what the user needs this time (it is a request they make often).",
                                        "Do it the same way as last time unless they ask for a change; reuse their earlier preferences.",
                                        "Give the result in the format they used before, and offer to save it."],
                                 tags=["built-for-you"], source="user", status="published", category="built-for-you")
            artefact = {"kind": "skill", "ref": sk["name"]}
        elif p["kind"] == "routine":
            r = self.routines.create(kind="agent" if self.specialists.all() else "brief", title=p["title"][:120],
                                     message=f"Do this for the user, as they usually ask: {ex[:1500]}",
                                     schedule={"type": "daily", "at": p["extra"].get("at", "08:00")},
                                     agent_id=(self.specialists.all()[0]["id"] if self.specialists.all() else ""))
            self.routines.save(self.plan(r))
            artefact = {"kind": "routine", "ref": r.id}
        else:
            theme = p["extra"].get("theme", "topic")
            a = self.specialists.create({"name": f"{theme.capitalize()} helper", "description": f"Built for your requests about {theme}.",
                                         "system_prompt": f"You specialise in the user's recurring requests about {theme}. Examples of what they ask:\n"
                                                          + "\n".join(f"- {e[:200]}" for e in p["examples"])})
            artefact = {"kind": "agent", "ref": a["id"]}
        self.audit(actor="user", decision="built_for_you_accepted", detail={"proposal": pid, "kind": p["kind"]})
        return self._set(pid, state="built", decided=time.time(), artefact=artefact)

    def revert(self, pid: str) -> dict:
        p = self._get(pid)
        a = p.get("artefact")
        if p["state"] != "built" or not a: raise ValueError("Nothing was built for this proposal.")
        if a["kind"] == "skill": self.skills.delete(a["ref"])
        elif a["kind"] == "routine": self.routines.delete(a["ref"])
        elif a["kind"] == "agent": self.specialists.delete(a["ref"])
        self.audit(actor="user", decision="built_for_you_reverted", detail={"proposal": pid, "kind": a["kind"]})
        return self._set(pid, state="reverted", reverted=time.time())


def _title(n: dict) -> str:
    ex = (n["examples"][-1] if n["examples"] else "").strip().rstrip("?.!")
    short = ex if len(ex) <= 60 else ex[:57].rsplit(" ", 1)[0] + "…"
    return {"skill": "Skill: ", "routine": "Daily: ", "agent": "Agent: "}[n["kind"]] + (short or n["signature"][:40])
