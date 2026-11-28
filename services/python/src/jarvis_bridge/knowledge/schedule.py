# SPDX-License-Identifier: AGPL-3.0-only
# Behaviour follows Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only): `Ingestion/ProcessingCoordinator.swift` and `PipelineActivity.swift`.
"""Background scheduling for the knowledge pipeline.

What is carried over from Sentient's coordinator (as behaviour, written here for an asyncio bridge instead of SwiftData):
  * an explicit PAUSE is durable (it survives a restart) and the scheduler never overrides it
  * the scheduler never starts the FIRST analysis: the user starts that one themselves (consent, source choice and a first look at progress); only
    later runs are scheduled
  * one run at a time; the scheduled run uses the same service entry point as a manual one (same pointers, same checkpoints, same audit)
  * a run that fails, finds no model, or finds the disk full is not retried in a loop: it backs off
Added for ArjunOS: runs are bounded batches, so a nightly schedule keeps continuing a large backlog inside its window; a scheduled run is skipped (never
queued) when the Mac is on battery (if that is required) or short of free memory, so it never competes with the user's own models.
Nothing here reads a source by itself: `tick()` only decides, and starts `KnowledgeService.run`, which enforces enabled + consented + chosen sources.
"""
from __future__ import annotations
import asyncio, json, time
from datetime import datetime, timedelta

MB = 1024 * 1024
TICK_SECONDS = 60.0
FIRST_TICK_DELAY = 45.0                   # let the app finish starting before anything heavy
NIGHT_WINDOW_HOURS = 6                    # a nightly run may start (or continue a backlog) this long after the chosen hour
CONTINUE_AFTER = 300.0                    # a capped nightly run continues after this many seconds, inside the window
BACKOFF_MODEL = 30 * 60.0                 # no model / model outage
BACKOFF_DISK = 6 * 3600.0
BACKOFF_ERROR = 30 * 60.0
STATE_KEY = "sched"


class KnowledgeScheduler:
    def __init__(self, kn, get_generate, *, clock=time.time, read_system=None):
        self.kn, self._get_generate, self._clock = kn, get_generate, clock
        if read_system is None:
            from ..orchestration.resources import read_system as read_system
        self._read_system = read_system
        self._task: asyncio.Task | None = None
        self.last_decision = "idle"

    # ------------------------------------------------------------ durable state
    def state(self) -> dict:
        try: s = json.loads(self.kn.store.get_meta(STATE_KEY) or "{}")
        except ValueError: s = {}
        return {"paused": bool(s.get("paused")), "paused_at": s.get("paused_at"), "last_attempt": float(s.get("last_attempt") or 0),
                "last_outcome": s.get("last_outcome") or "", "backoff_until": float(s.get("backoff_until") or 0), "more": bool(s.get("more")),
                "retry": bool(s.get("retry"))}

    def _save(self, **changes) -> dict:
        s = {**self.state(), **changes}
        self.kn.store.set_meta(STATE_KEY, json.dumps(s))
        return s

    def pause(self) -> dict:
        """An explicit pause: durable, never overridden by the scheduler. A run in progress is stopped between items (its progress is saved)."""
        self.kn.cancel()
        return self._save(paused=True, paused_at=self._clock(), more=False, retry=False)

    def resume(self) -> dict:
        return self._save(paused=False, paused_at=None, backoff_until=0.0)

    # ------------------------------------------------------------ the decision
    def _window_start(self, now: float, hour: int) -> float:
        d = datetime.fromtimestamp(now)
        start = d.replace(hour=hour, minute=0, second=0, microsecond=0)
        if start.timestamp() > now: start -= timedelta(days=1)
        return start.timestamp()

    def due(self, now: float | None = None) -> tuple[bool, str]:
        """Pure: is a run due right now, ignoring resources? Returns (due, reason)."""
        c, st, now = self.kn.cfg, self.state(), (self._clock() if now is None else now)
        mode = c.knowledge_schedule
        if mode == "off": return False, "off"
        if not self.kn.active: return False, "inactive"
        if st["paused"]: return False, "paused"
        if self.kn.running: return False, "busy"
        if not self.kn.has_run_before(): return False, "needs_first_run"
        if now < st["backoff_until"]: return False, "backoff"
        if not self.kn.connectors(): return False, "no_sources"
        if mode == "interval":
            if st["retry"]: return True, "retry"                                  # a failed run is retried after its back-off, not a whole interval later
            return (now - st["last_attempt"] >= c.knowledge_schedule_interval_hours * 3600, "interval")
        start = self._window_start(now, c.knowledge_schedule_hour)             # nightly
        if now - start > NIGHT_WINDOW_HOURS * 3600: return False, "outside_window"
        if st["last_attempt"] < start: return True, "nightly"
        if (st["more"] or st["retry"]) and now - st["last_attempt"] >= CONTINUE_AFTER: return True, "retry" if st["retry"] else "continue"
        return False, "done_for_tonight"

    def next_run(self, now: float | None = None) -> float | None:
        """When the next scheduled run could start (an estimate for the UI), or None when nothing is scheduled."""
        c, st, now = self.kn.cfg, self.state(), (self._clock() if now is None else now)
        if c.knowledge_schedule == "off" or st["paused"] or not self.kn.active: return None
        if c.knowledge_schedule == "interval": return max(now, st["last_attempt"] + c.knowledge_schedule_interval_hours * 3600, st["backoff_until"])
        start = self._window_start(now, c.knowledge_schedule_hour)
        nxt = start if (now - start <= NIGHT_WINDOW_HOURS * 3600 and st["last_attempt"] < start) else start + 86_400
        return max(nxt, st["backoff_until"])

    def describe(self) -> dict:
        st = self.state()
        return {"mode": self.kn.cfg.knowledge_schedule, "paused": st["paused"], "paused_at": st["paused_at"], "last_attempt": st["last_attempt"] or None,
                "last_outcome": st["last_outcome"], "next_run": self.next_run(), "decision": self.last_decision}

    # ------------------------------------------------------------ one tick
    async def tick(self) -> str:
        """Decide, then (maybe) run once. Returns a short outcome code (also kept in `last_decision`)."""
        out = await self._tick()
        self.last_decision = out
        return out

    async def _tick(self) -> str:
        due, why = self.due()
        if not due: return why
        c, now = self.kn.cfg, self._clock()
        try: sysmem = await asyncio.to_thread(self._read_system)
        except Exception: sysmem = None
        if sysmem is not None:                                                  # skipped, not queued: the next tick looks again
            if c.knowledge_schedule_ac_only and sysmem.on_battery is True: return "on_battery"
            if sysmem.available < c.knowledge_schedule_min_free_mb * MB: return "low_memory"
        prev = self.state()["last_attempt"]
        self._save(last_attempt=now)
        try:
            gen = await self._get_generate()
        except Exception:
            self._save(last_outcome="no_model", backoff_until=now + BACKOFF_MODEL, more=False, retry=True)
            return "no_model"
        try:
            res = await self.kn.run(gen, mode="auto")
        except Exception as e:                                                  # KnowledgeError (e.g. someone started a manual run first) or anything unexpected
            if getattr(e, "status", None) == 409:                               # a manual run got there first: not a failure, and tonight is not used up
                self._save(last_attempt=prev); return "busy"
            self._save(last_outcome="error", backoff_until=now + BACKOFF_ERROR, more=False, retry=True)
            return "error"
        if res.get("disk_full"): self._save(last_outcome="disk_full", backoff_until=self._clock() + BACKOFF_DISK, more=False, retry=False); return "disk_full"
        if res.get("model_unavailable"): self._save(last_outcome="model_unavailable", backoff_until=self._clock() + BACKOFF_MODEL, more=False, retry=True); return "model_unavailable"
        if res.get("cancelled"): self._save(last_outcome="cancelled", more=False, retry=False); return "cancelled"
        self._save(last_outcome="ran", more=bool(res.get("capped")), retry=False)
        self.kn._log("knowledge_scheduled_run", reason=why, done=res.get("done", 0), kept=res.get("kept", 0), capped=bool(res.get("capped")))       # counts only
        return "ran"

    # ------------------------------------------------------------ the loop
    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        t, self._task = self._task, None
        if t is not None:
            t.cancel()
            try: await t
            except (asyncio.CancelledError, Exception): pass

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_TICK_DELAY)
        while True:
            try: await self.tick()
            except asyncio.CancelledError: raise
            except Exception: self.last_decision = "error"                       # the scheduler must never take the bridge down
            await asyncio.sleep(TICK_SECONDS)
