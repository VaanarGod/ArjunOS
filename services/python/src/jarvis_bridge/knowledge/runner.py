# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""The orchestrator: drives connectors through one local model, per bucket, in initial / iterative / auto mode.

Ported from Sentient OS `Ingestion/IterativeRun.swift`. All pointer logic lives HERE, never in a connector.
  * initial (top -> bottom): walk newest -> oldest, sinking the floor per item; a crash RESUMES strictly below the floor instead of restarting. An EXPLICIT initial
    first clears the bucket (a full reset); an auto-chosen initial keeps partial progress.
  * iterative (bottom -> top): items past the mark, oldest -> newest, advancing the mark per item. A bucket with no mark, or an unfinished first run, is skipped.
  * auto (the everyday mode): per bucket, initial if there is no pointer yet or a first run is mid-descent, else iterative. One run backfills a newly added source,
    resumes an interrupted first run, and catches up everything else.
  * per item: load the content (wall-clock extraction timeout, so one corrupt file cannot hang the run), build the prompt, generate, decide, then commit the optional
    survivor note AND the pointer in ONE transaction. A full disk stops the whole run (the item's mark was not saved, so it is simply first up next time).
  * each SOURCE gets a wall-clock budget across all its buckets; on overrun the run moves on (progress is per-item atomic, so it resumes next run).
  * a healthy source still produces knowledge when another selected source fails: its checkpointed work survives and the failure is reported as an issue.
Changed for ArjunOS: Sentient's GPU-wedge recovery (reload the in-process engine) has no equivalent for an Ollama / LM Studio server, so a MODEL failure (server down,
timeout) never advances the pointer: the same item is retried, and after `failure_limit` failures in a row the run stops with `model_unavailable` (the item is retried next run). (Sentient commits the mark after
a generate failure, which here would silently lose every item while the server is down.) An unparseable reply is retried once, then fails closed to junk, as Sentient does.
`max_items` bounds one run (Apple Silicon with limited RAM: a run is a small batch, the next one continues); the run can be cancelled between items.
"""
from __future__ import annotations
import asyncio, time
from dataclasses import dataclass, field
from enum import Enum
from typing import Awaitable, Callable
from .cyclestore import CommitOutcome, CycleStore, NoteDraft, scheme
from .sqlite_util import SourceError
from .triage import RETRY_NOTE, Reason, Verdict, decide, prompt_for
from .chatwindow import ChatLimits


class Mode(str, Enum):
    INITIAL = "initial"; ITERATIVE = "iterative"; AUTO = "auto"


@dataclass
class RunOptions:
    mode: Mode = Mode.AUTO
    max_items: int = 150
    source_seconds: float = 3600.0
    extraction_timeout: float = 30.0
    failure_limit: int = 3                  # consecutive model failures before the run stops (the same item is retried each time)
    retry_delay: float = 2.0
    limits: ChatLimits = field(default_factory=ChatLimits)
    ocr: Callable | None = None              # async (pages) -> text: reads a scanned PDF's page pictures with a local vision model (None = skip scans)
    describe: Callable | None = None         # async (prompt, image_b64) -> text: the knowledge model looking at photos (None = Apple's labels only)
    on_item: Callable | None = None          # (candidate, verdict, reason, title) -> None: one call per saved item, for the activity log (see activity.py)


@dataclass
class Progress:
    done: int = 0; survivors: int = 0; junk: int = 0; sensitive: int = 0
    failed: int = 0; extraction_failed: int = 0; parse_failed: int = 0; model_errors: int = 0
    source: str = ""; last_title: str = ""; last_verdict: str = ""
    queued: int = 0                                          # items found so far for this run (grows as each source is listed; capped by max_items)
    sources: dict = field(default_factory=dict)              # {kind: {"done": n, "kept": n}}: a per-source breakdown for the progress screen


@dataclass
class RunResult:
    progress: Progress = field(default_factory=Progress)
    issues: list = field(default_factory=list)          # [{"source": ..., "code": ..., "message": ...}]
    capped: bool = False                                # stopped by max_items or a source budget: the next run continues
    cancelled: bool = False
    disk_full: bool = False
    model_unavailable: bool = False
    warnings: list = field(default_factory=list)
    seconds: float = 0.0


Generate = Callable[[str], Awaitable[str]]


async def _judge(generate: Generate, prompt: str) -> tuple:
    """Returns (Outcome, 'ok') or raises on a model/transport failure. One retry on an unparseable reply, then fail closed."""
    text = await generate(prompt)
    out = decide(text)
    if out.reason == Reason.PARSE_FAILED:
        text = await generate(prompt + RETRY_NOTE)
        out = decide(text)
    return out


async def run(connectors: list, store: CycleStore, generate: Generate, opts: RunOptions = RunOptions(), *,
              on_progress: Callable[[Progress], None] | None = None, cancelled: Callable[[], bool] = lambda: False, today=time.time) -> RunResult:
    res = RunResult()
    p = res.progress
    started = time.monotonic()
    consecutive = 0
    marks = {} if opts.mode == Mode.INITIAL else store.connector_marks()
    emit = on_progress or (lambda _p: None)

    for n, conn in enumerate(connectors):
        if cancelled(): res.cancelled = True; break
        p.source = conn.kind
        src_started = time.monotonic()
        # ArjunOS: each source gets a fair share of the items left in this run (what one leaves unused goes to the next), so busy
        # message sources listed first can't use up the whole run and starve the folders listed after them.
        share_end = p.done + max(1, (opts.max_items - p.done) // (len(connectors) - n))
        try:
            buckets = await asyncio.to_thread(conn.buckets, marks)
        except SourceError as e:
            res.issues.append({"source": conn.kind, "code": e.code, "message": str(e)})
            continue
        except Exception as e:
            res.issues.append({"source": conn.kind, "code": "io", "message": f"{conn.kind} could not be read ({type(e).__name__})."})
            continue
        h = getattr(conn, "health", None) or {}
        if h.get("decode_degraded"):
            res.warnings.append(h.get("warning") or "Many iMessage bodies could not be decoded. Apple may have changed the Messages format; results from iMessage may be incomplete.")

        stop_source = False
        for bucket in buckets:
            if stop_source or res.disk_full or res.model_unavailable or res.cancelled: break
            if cancelled(): res.cancelled = True; break
            state = store.pointer_state(bucket.key)
            effective = {Mode.AUTO: Mode.INITIAL if (state is None or state.floor is not None) else Mode.ITERATIVE}.get(opts.mode, opts.mode)

            top = None
            if effective == Mode.INITIAL:
                if opts.mode == Mode.INITIAL:                           # explicit initial = full reset
                    store.clear_bucket(bucket.key); state = None
                resume_floor = state.floor if state else None
                if state is not None and resume_floor is not None: descent_top = state.mark           # resume: the top was saved
                elif bucket.items: descent_top = bucket.items[0][0]                                   # fresh: top = newest
                else: continue
                top = descent_top
                work = sorted([it for it in bucket.items if it[0] <= descent_top and (resume_floor is None or it[0] < resume_floor)], key=lambda t: t[0], reverse=True)
            else:
                if state is None or state.floor is not None: continue                                 # run initial first
                work = sorted([it for it in bucket.items if it[0] > state.mark], key=lambda t: t[0])  # oldest -> newest

            p.queued = min(opts.max_items, p.queued + len(work))
            finished = True
            for key, cand in work:
                if cancelled(): res.cancelled = True; finished = False; break
                if p.done >= opts.max_items or p.done >= share_end: res.capped = True; finished = False; stop_source = True; break
                if time.monotonic() - src_started > opts.source_seconds: res.capped = True; finished = False; stop_source = True; break

                draft: NoteDraft | None = None
                pending = None
                try:
                    art = await asyncio.wait_for(asyncio.to_thread(conn.load, cand), opts.extraction_timeout)
                except Exception:                                       # a corrupt file must not block the run: skip it, the pointer still advances
                    p.failed += 1; p.extraction_failed += 1; art = None
                if art is not None and not art.text.strip() and getattr(art, "images", None) and opts.ocr is not None:
                    try: art.text = (await opts.ocr(art.images) or "")[:8000]       # scanned PDF: read the pages with a vision model on this Mac
                    except asyncio.CancelledError: raise
                    except Exception: pass                                           # unreadable scan: judged on what there is (usually junk)
                if art is not None and cand.kind == "photo" and getattr(art, "images", None) and opts.describe is not None:
                    from .photos import describe_day
                    try: art.text = (await describe_day(art, opts.describe)) or art.text                # Apple's on-device labels stay the fallback
                    except asyncio.CancelledError: raise
                    except Exception: pass
                if art is not None:
                    out = None
                    while out is None:                                  # a model failure retries the SAME item; the pointer never advances past an unjudged item
                        try:
                            out = await _judge(generate, prompt_for(art, today(), opts.limits))
                            consecutive = 0
                        except asyncio.CancelledError:
                            raise
                        except Exception:
                            consecutive += 1; p.model_errors += 1
                            if consecutive >= opts.failure_limit: res.model_unavailable = True; break
                            if opts.retry_delay: await asyncio.sleep(opts.retry_delay)
                            if cancelled(): res.cancelled = True; break
                    if out is None: finished = False; break
                    pending = (out.verdict, out.reason, out.title or "", out.understood or out.summary or "")
                    if out.verdict == Verdict.SURVIVOR:
                        m = cand.metadata
                        draft = NoteDraft(cand.id, bucket.key, cand.kind, m.get("folder", ""), m.get("path") or m.get("chatGuid") or cand.id, out.title or "Untitled",
                                          out.summary, cand.item_date, m.get("isGroup") == "1", {"name": m.get("name", ""), "msgCount": m.get("msgCount", "")})
                else:
                    pending = None

                # A finished judgement is committed even if the user cancelled meanwhile (it is instant and saves redoing the model call); the loop then stops.
                outcome = store.advance(bucket.key, draft, key) if effective == Mode.ITERATIVE else store.sink_floor(bucket.key, draft, top, key)
                if outcome == CommitOutcome.DISK_FULL: res.disk_full = True; finished = False; break    # this item's mark was not saved: first up next time
                if outcome == CommitOutcome.FAILED: p.failed += 1; finished = False; break
                p.done += 1
                if opts.on_item is not None:
                    try: opts.on_item(cand, pending[0].value if pending else "unreadable", pending[1].value if pending else "unreadable", pending[2] if pending else "",
                                      understood=pending[3] if pending else "", bucket=bucket.key)
                    except Exception: pass                              # the log never stops a run
                ps = p.sources.setdefault(conn.kind, {"done": 0, "kept": 0}); ps["done"] += 1
                if pending and pending[0] == Verdict.SURVIVOR: ps["kept"] += 1
                if pending:                                             # verdict totals only ever count items whose result was saved, so they agree with `done`
                    verdict, reason, title, _ = pending
                    p.last_title, p.last_verdict = title, verdict.value
                    if verdict == Verdict.SURVIVOR: p.survivors += 1
                    elif verdict == Verdict.SENSITIVE: p.sensitive += 1
                    else:
                        p.junk += 1
                        if reason == Reason.PARSE_FAILED: p.parse_failed += 1
                emit(p)
            if effective == Mode.INITIAL and finished and top is not None:
                store.collapse_floor(bucket.key)                        # the first run reached the bottom
        if res.disk_full or res.model_unavailable or res.cancelled: break

    judged = p.survivors + p.junk + p.sensitive
    if judged >= 20 and p.parse_failed * 5 >= judged:
        res.warnings.append("A fifth or more of the items got an unreadable answer from the model. A larger or JSON-capable model may work better.")
    res.seconds = time.monotonic() - started
    return res
