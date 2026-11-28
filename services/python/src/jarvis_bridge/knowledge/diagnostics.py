# SPDX-License-Identifier: AGPL-3.0-only
"""A plain-language health report for the knowledge system (GET /v1/knowledge/diagnostics).

Every row is {id, title, status, message, fix}: status is ok | info | warn | fail, `message` says what is true right now, and `fix` says exactly what to do.
Nothing here reads message, note or file CONTENT: it looks at settings, readiness, free memory and disk, and the outcome of the last run (counts and codes only).
"""
from __future__ import annotations
import os, shutil
from pathlib import Path

ORDER = {"ok": 0, "info": 1, "warn": 2, "fail": 3}
MB = 1024 * 1024

FDA_FIX = "Open System Settings → Privacy & Security → Full Disk Access, switch ArjunOS on (add it with + if it is missing), then quit and reopen ArjunOS."
ISSUE_FIX = {
    "fda": ("macOS is blocking access to this source.", FDA_FIX),
    "missing": ("The source's database was not found on this Mac.", "If you do not use this app on this Mac, turn the source off in Knowledge → Personal → Setup. Otherwise open the app once so it creates its data, then try again."),
    "schema": ("The app that owns this data has changed how it stores it, so ArjunOS cannot read it safely.", "Nothing is wrong with your data. Turn this source off for now and send me the diagnostics so the reader can be updated."),
    "selection": ("A chat you chose no longer exists.", "Open Knowledge → Personal → Setup → the source, review the selected chats, and save again."),
    "io": ("The data could not be read just now.", "Close the app that owns this data and try again. If it keeps happening, send me the diagnostics."),
}
OUTCOME_FIX = {
    "no_model": ("The last scheduled run found no usable local model, so it waited.", "Start Ollama or LM Studio on this Mac and choose a local model in Knowledge → Personal → Setup. It retries by itself."),
    "model_unavailable": ("The model stopped answering during the last scheduled run. Nothing was lost.", "Check that Ollama or LM Studio is running and the model is loaded. It retries by itself."),
    "disk_full": ("The disk was full during the last scheduled run. Nothing was lost.", "Free some disk space. It tries again tomorrow night."),
    "error": ("The last scheduled run stopped unexpectedly. Nothing was lost.", "Run it manually once from the Knowledge screen; if it fails again, send me the diagnostics."),
    "cancelled": ("The last scheduled run was stopped by you.", ""),
}


def _row(cid: str, title: str, status: str, message: str, fix: str = "") -> dict:
    return {"id": cid, "title": title, "status": status, "message": message, "fix": fix}


def classify(message: str) -> str:
    """Map a source's readiness message to an issue code (the message text is written for the user, so match on its stable phrases)."""
    m = (message or "").lower()
    if "full disk access" in m or "blocked access" in m: return "fda"
    if "not found" in m: return "missing"
    if "layout is not what" in m or "changed how" in m: return "schema"
    if "no longer available" in m: return "selection"
    return "io"


def build(kn, *, sources: list, model_ok: bool, model_message: str, sysmem, schedule: dict) -> list:
    """`sources` is KnowledgeService.check_sources(); `sysmem` is orchestration.resources.read_system() (or None); `schedule` is KnowledgeScheduler.describe()."""
    c, rows = kn.cfg, []
    # ---- is it on
    if not c.knowledge_enabled: rows.append(_row("feature", "Knowledge base", "info", "It is turned off, so nothing is being read.", "Turn it on in Knowledge → Personal → Setup when you want it."))
    elif not c.knowledge_consented: rows.append(_row("feature", "Knowledge base", "warn", "It is on, but you have not given consent yet, so nothing is read.", "Open Knowledge → Personal → Setup and read the consent note."))
    else: rows.append(_row("feature", "Knowledge base", "ok", "On, with your consent. Only the sources you chose are read, and only by a model on this Mac."))
    # ---- sources
    chosen = bool(kn.connectors())
    if c.knowledge_enabled and not chosen:
        rows.append(_row("sources", "Sources", "warn", "No source is chosen yet.", "Choose some chats, Apple Notes or a folder in Knowledge → Personal → Setup."))
    for s in sources:
        name = {"imessage": "iMessage", "whatsapp": "WhatsApp", "notes": "Apple Notes", "files": f"Folder {s.get('label', '')}".strip()}.get(s.get("source"), str(s.get("source")))
        if s.get("ready"):
            extra = "" if s.get("selected", True) else " No chats are chosen yet, so nothing will be read."
            rows.append(_row(f"source_{s['source']}", name, "ok" if s.get("selected", True) else "warn", f"Readable. {s.get('message', '')}.{extra}".replace("..", "."),
                             "" if s.get("selected", True) else "Choose which chats to include in Knowledge → Personal → Setup."))
        else:
            why, fix = ISSUE_FIX[classify(s.get("message", ""))]
            rows.append(_row(f"source_{s['source']}", name, "fail", f"{why} ({s.get('message', '')})", fix))
    # ---- model
    if c.knowledge_enabled:
        rows.append(_row("model", "Local model", "ok" if model_ok else "fail", "A local model is ready for summaries." if model_ok else model_message,
                         "" if model_ok else "Start Ollama or LM Studio on this Mac and choose a local model in Knowledge → Personal → Setup."))
    # ---- where the notes go
    root = kn.kb_root()
    try:
        probe = root if root.exists() else next((p for p in root.parents if p.exists()), Path("/"))
        writable = os.access(probe, os.W_OK)
        free = shutil.disk_usage(probe).free
        if not writable: rows.append(_row("folder", "Knowledge folder", "fail", f"ArjunOS cannot write to {root}.", "Choose another folder in Knowledge → Personal → Setup, or fix that folder's permissions."))
        elif free < 1024 * MB: rows.append(_row("folder", "Knowledge folder", "warn", f"Only {free // MB:,} MB of disk space is free.", "Free some disk space so notes can be saved."))
        else: rows.append(_row("folder", "Knowledge folder", "ok", f"{root} is writable ({free // (1024 * MB):,} GB free)."))
    except Exception:
        rows.append(_row("folder", "Knowledge folder", "warn", "The folder's state could not be checked.", ""))
    # ---- memory
    if sysmem is not None:
        need = c.knowledge_schedule_min_free_mb * MB
        low = sysmem.available < need
        rows.append(_row("memory", "Free memory", "warn" if (low and c.knowledge_schedule != "off") else "ok",
                         f"{sysmem.available // MB:,} MB free right now (scheduled runs wait for {c.knowledge_schedule_min_free_mb:,} MB).",
                         "Close other apps or unload a model; scheduled runs will wait until there is room." if low and c.knowledge_schedule != "off" else ""))
    # ---- schedule
    mode = schedule.get("mode", "off")
    if mode == "off": rows.append(_row("schedule", "Schedule", "info", "Scheduled runs are off. Analyses run only when you press Run.", "Turn on nightly or interval runs in Knowledge → Personal → Setup."))
    elif schedule.get("paused"): rows.append(_row("schedule", "Schedule", "warn", "Paused by you. Nothing runs on its own until you resume.", "Press Resume on the Knowledge screen."))
    elif not kn.has_run_before(): rows.append(_row("schedule", "Schedule", "info", f"{mode.capitalize()} runs are set, but they wait until you start the first analysis yourself.", "Press Run now once on the Knowledge screen."))
    else: rows.append(_row("schedule", "Schedule", "ok", f"{mode.capitalize()} runs are on" + (f"; next around {_when(schedule.get('next_run'))}." if schedule.get("next_run") else ".")))
    out = schedule.get("last_outcome") or ""
    if out in OUTCOME_FIX:
        why, fix = OUTCOME_FIX[out]
        rows.append(_row("schedule_last", "Last scheduled run", "info" if out == "cancelled" else "warn", why, fix))
    # ---- the last run
    lr = kn.last_run or {}
    if lr.get("error"): rows.append(_row("last_run", "Last run", "fail", str(lr["error"]), "Run it again; progress is saved. If it fails again, send me the diagnostics."))
    elif lr:
        for i in lr.get("issues") or []:
            why, fix = ISSUE_FIX.get(i.get("code"), ISSUE_FIX["io"])
            rows.append(_row("last_run_issue", f"Last run: {i.get('source', 'source')}", "fail", f"{why} ({i.get('message', '')})", fix))
        for w in lr.get("warnings") or []: rows.append(_row("last_run_warning", "Last run", "warn", w, "Nothing was lost; send me the diagnostics so the reader can be updated."))
        if lr.get("model_unavailable"): rows.append(_row("last_run_model", "Last run", "warn", "The model stopped answering, so the run stopped early. Nothing was lost.", "Check Ollama or LM Studio, then press Run again."))
        if lr.get("disk_full"): rows.append(_row("last_run_disk", "Last run", "fail", "The disk filled up, so the run stopped. Nothing was lost.", "Free some disk space, then press Run again."))
        if lr.get("capped"): rows.append(_row("last_run_more", "Last run", "info", "More items are waiting. Each run reads a limited batch and the next run continues.", "Press Run again, or let the schedule continue."))
        if not (lr.get("issues") or lr.get("warnings") or lr.get("model_unavailable") or lr.get("disk_full") or lr.get("capped")):
            rows.append(_row("last_run", "Last run", "ok", f"Finished: read {lr.get('done', 0)}, kept {lr.get('kept', 0)}."))
    return rows


def _when(ts) -> str:
    from datetime import datetime
    try: return datetime.fromtimestamp(float(ts)).strftime("%a %b %d, %H:%M")
    except Exception: return "later"


def summary(rows: list) -> dict:
    worst = max((r["status"] for r in rows), key=lambda s: ORDER[s], default="ok")
    counts = {k: sum(1 for r in rows if r["status"] == k) for k in ORDER}
    headline = {"ok": "Everything looks healthy.", "info": "Healthy. A few notes below.", "warn": "Working, but something needs attention.", "fail": "Something is broken and needs fixing."}[worst]
    return {"status": worst, "headline": headline, "counts": counts}
