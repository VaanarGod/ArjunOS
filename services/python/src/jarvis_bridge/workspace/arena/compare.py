# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus routes/compare/compare_routes.py (blind slot mapping, vote -> reveal, history, record) and
# static/js/compare (2-4 panes, parallel or sequential streaming, scoreboard, synthesis prompt).
"""Side-by-side model comparison: blind A/B(/C/D) answers, a vote that reveals who was who, a scoreboard, and a synthesis."""
from __future__ import annotations
import asyncio, json, random, threading, time, uuid
from pathlib import Path
from typing import AsyncIterator
from ...inference.base import ChatMessage

SYNTH_PROMPT = ("You are given several answers to the same request from different AI models. Write the single best answer for the "
                "user: keep what is correct and useful from each, fix mistakes, resolve contradictions (say which answer was right), "
                "and don't mention the models unless the answers genuinely disagree.")


class CompareStore:
    """state/compare.json: recent comparisons (prompt, models, blind mapping, winner)."""
    def __init__(self, path: Path):
        self.path = Path(path); self._lock = threading.Lock()

    def _load(self) -> list:
        try: d = json.loads(self.path.read_text())
        except (OSError, ValueError): return []
        return d if isinstance(d, list) else []

    def _save(self, items: list):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp"); tmp.write_text(json.dumps(items[-500:], indent=1)); tmp.replace(self.path)

    def start(self, prompt: str, models: list[str], blind: bool) -> dict:
        order = list(range(len(models)))
        if blind: random.shuffle(order)                                  # slot i shows models[order[i]]
        rec = {"id": uuid.uuid4().hex[:12], "prompt": prompt[:500], "models": models, "order": order, "blind": blind,
               "winner": None, "created": time.time(), "voted": None}
        with self._lock: items = self._load(); items.append(rec); self._save(items)
        return rec

    def get(self, cid: str) -> dict | None: return next((c for c in self._load() if c["id"] == cid), None)

    def vote(self, cid: str, slot: int | None) -> dict:
        """slot = winning pane index, or None for a tie. Returns the reveal."""
        with self._lock:
            items = self._load(); rec = next((c for c in items if c["id"] == cid), None)
            if rec is None: raise KeyError(cid)
            if rec["winner"] is not None: raise ValueError("Already voted.")
            if slot is not None and not 0 <= slot < len(rec["models"]): raise ValueError("No such pane.")
            rec["winner"] = "tie" if slot is None else rec["models"][rec["order"][slot]]; rec["voted"] = time.time()
            self._save(items)
        return {"winner": rec["winner"], "revealed": [rec["models"][i] for i in rec["order"]]}

    def history(self, limit: int = 50) -> list: return list(reversed(self._load()))[:limit]

    def delete(self, cid: str) -> bool:
        with self._lock:
            items = self._load(); keep = [c for c in items if c["id"] != cid]; self._save(keep); return len(keep) < len(items)

    def scoreboard(self) -> list[dict]:
        rows: dict = {}
        for c in self._load():
            if not c.get("winner"): continue
            for m in c["models"]:
                r = rows.setdefault(m, {"model": m, "wins": 0, "losses": 0, "ties": 0, "battles": 0})
                r["battles"] += 1
                if c["winner"] == "tie": r["ties"] += 1
                elif c["winner"] == m: r["wins"] += 1
                else: r["losses"] += 1
        out = sorted(rows.values(), key=lambda r: (-(r["wins"] + 0.5 * r["ties"]) / max(1, r["battles"]), -r["battles"]))
        for r in out: r["win_rate"] = round((r["wins"] + 0.5 * r["ties"]) / max(1, r["battles"]), 3)
        return out


async def run_compare(open_stream, rec: dict, messages: list[ChatMessage], *, parallel: bool = True) -> AsyncIterator[dict]:
    """open_stream(model_ref, messages) -> chunk stream. Events carry the pane index (slot), never the model while blind."""
    q: asyncio.Queue = asyncio.Queue()
    slots = [rec["models"][i] for i in rec["order"]]

    async def one(slot: int, ref: str):
        t0 = time.monotonic(); first = None; n = 0
        await q.put({"slot": slot, "start": True, **({} if rec["blind"] else {"model": ref})})
        try:
            async for c in open_stream(ref, messages):
                if c.delta:
                    if first is None: first = time.monotonic() - t0
                    n += len(c.delta); await q.put({"slot": slot, "delta": c.delta})
                elif c.thinking: await q.put({"slot": slot, "thinking": True})
        except Exception as e:
            await q.put({"slot": slot, "error": {"message": str(e)[:300]}})
        await q.put({"slot": slot, "done": True, "seconds": round(time.monotonic() - t0, 2),
                     "first_token_s": round(first, 2) if first is not None else None, "chars": n})

    async def drive():
        try:
            if parallel: await asyncio.gather(*(one(i, r) for i, r in enumerate(slots)))
            else:
                for i, r in enumerate(slots): await one(i, r)
        finally: await q.put(None)

    task = asyncio.create_task(drive())
    try:
        while (ev := await q.get()) is not None: yield ev
        yield {"done": True, "id": rec["id"]}
    finally: task.cancel()


def synthesis_messages(prompt: str, answers: list[str]) -> list[ChatMessage]:
    body = "\n\n".join(f"=== Answer {chr(65 + i)} ===\n{a}" for i, a in enumerate(answers) if a.strip())
    return [ChatMessage("system", SYNTH_PROMPT), ChatMessage("user", f"Request:\n{prompt}\n\n{body}")]
