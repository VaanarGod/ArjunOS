# SPDX-License-Identifier: AGPL-3.0-only
# Port of Odysseus services/research/research_handler.py (background jobs, progress, cancel, saved results,
# sources from findings, report formatting) and routes/research/research_routes.py (library, follow-up research).
"""Deep research jobs: run the ported DeepResearcher in the background and keep finished reports on disk."""
from __future__ import annotations
import asyncio, json, os, re, secrets, time
from pathlib import Path
from typing import Callable, Optional
from .utils import is_low_quality

MAX_RUNNING = 2
_ID = re.compile(r"^[a-f0-9]{16}$")


def extract_sources(findings: list) -> list:
    """Odysseus ResearchHandler._extract_sources: deduplicated [{url, title}], low-quality extractions dropped."""
    seen, out = set(), []
    for f in findings or []:
        if not isinstance(f, dict): continue
        url = f.get("url", ""); title = f.get("title", "") or url
        summary = f.get("summary", "") or f.get("evidence", "")
        if url and url not in seen and not is_low_quality(summary):
            seen.add(url); out.append({"url": url, "title": title})
    return out


def format_report(query: str, full_report: str, stats: dict, elapsed: float, findings: list, analyzed_urls: list | None) -> str:
    """Odysseus ResearchHandler._format_research_report, without the HTML <details> block (the app shows findings
    in their own list) and without the chat follow-up line."""
    summary_text = " | ".join([f"**Duration:** {elapsed:.1f}s", f"**Rounds:** {stats.get('Rounds', '?')}",
                               f"**Queries:** {stats.get('Queries', '?')}", f"**URLs Analyzed:** {stats.get('URLs', '?')}"])
    src = [f"- [{s['title']}]({s['url']})" for s in extract_sources(findings)]
    seen, analyzed = set(), []
    for item in (analyzed_urls if analyzed_urls is not None else findings) or []:
        url = item.get("url", "")
        if url and url not in seen:
            seen.add(url); analyzed.append(f"{len(analyzed) + 1}. [{item.get('title') or url}]({url})")
    out = f"## Research Summary\n\n{summary_text}\n\n---\n\n{full_report}\n"
    if src: out += "\n### Sources\n\n" + "\n".join(src) + "\n"
    if analyzed: out += "\n### Analyzed URLs\n\n" + "\n".join(analyzed) + "\n"
    return out


class ResearchJobs:
    def __init__(self, state_dir: Path, *, offline: bool = False, search=None, fetcher=None):
        self.dir = Path(state_dir) / "research"; self.dir.mkdir(parents=True, exist_ok=True)
        self.offline, self.search, self.fetcher = offline, search, fetcher
        self.active: dict[str, dict] = {}

    # ---- storage ----
    def _path(self, rid: str) -> Path:
        if not _ID.match(rid or ""): raise KeyError(rid)
        return self.dir / f"{rid}.json"

    def _save(self, rid: str, data: dict):
        p = self._path(rid); tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8"); os.replace(tmp, p)

    def load(self, rid: str) -> dict | None:
        if rid in self.active:
            e = self.active[rid]
            return {k: v for k, v in e.items() if k not in ("task", "researcher")} | {"sources": e.get("sources") or extract_sources(getattr(e.get("researcher"), "findings", []))}
        p = self._path(rid)
        if not p.exists(): return None
        try: return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError): return None

    def library(self) -> list[dict]:
        rows = {}
        for p in self.dir.glob("*.json"):
            try: d = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError): continue
            rows[d["id"]] = d
        for rid in self.active: rows[rid] = self.load(rid)
        keep = ("id", "query", "status", "model", "started_at", "completed_at", "parent")
        out = [{k: d.get(k) for k in keep} | {"sources": len(d.get("sources") or [])} for d in rows.values() if d]
        return sorted(out, key=lambda r: -(r.get("started_at") or 0))

    def delete(self, rid: str) -> bool:
        self.cancel(rid); self.active.pop(rid, None)
        p = self._path(rid)
        if p.exists(): p.unlink(); return True
        return False

    # ---- running ----
    def running(self) -> int:
        return sum(1 for e in self.active.values() if e["status"] == "running")

    def start(self, query: str, model_ref: str, llm: Callable, *, max_time: int = 300, max_rounds: int = 0,
              category: str | None = None, continue_from: str | None = None) -> dict:
        if self.running() >= MAX_RUNNING: raise RuntimeError(f"{MAX_RUNNING} research jobs are already running.")
        prior = self.load(continue_from) if continue_from else None
        if continue_from and not prior: raise KeyError(continue_from)
        rid = secrets.token_hex(8)
        entry = {"id": rid, "query": query, "model": model_ref, "status": "running", "progress": {}, "report": None,
                 "error": None, "started_at": time.time(), "completed_at": None, "parent": continue_from,
                 "stats": {}, "findings": [], "navigation": [], "task": None, "researcher": None}
        self.active[rid] = entry
        # max_rounds=0 means "Auto" in Odysseus: the model decides when to stop, capped at 20
        from .engine import DeepResearcher                      # loaded on the first research job, not at bridge start
        r = DeepResearcher(llm_endpoint="", llm_model=model_ref.partition("|")[2] or model_ref,
                           max_rounds=max_rounds or 20, max_time=max_time,
                           progress_callback=lambda ev: entry.__setitem__("progress", ev), category=category,
                           session_id=rid, llm=llm, offline=self.offline, search=self.search, fetcher=self.fetcher)
        entry["researcher"] = r

        async def run():
            t0 = time.time()
            try:
                report = await r.research(query, prior_report=(prior or {}).get("raw_report") or "",
                                          prior_findings=(prior or {}).get("findings") or None,
                                          prior_urls=set(u.get("url") for u in (prior or {}).get("findings") or [] if u.get("url")) or None)
                stats = r.get_stats()
                entry.update(status="done", raw_report=report, stats=stats,
                             report=format_report(query, report, stats, time.time() - t0, r.findings, r.analyzed_urls))
            except asyncio.CancelledError:
                entry["status"] = "cancelled"
            except Exception as e:                                       # surfaced to the user, never swallowed
                entry.update(status="error", error=f"{type(e).__name__}: {e}"[:500])
            finally:
                entry.update(completed_at=time.time(), sources=extract_sources(r.findings),
                             findings=[{k: f.get(k) for k in ("url", "title", "summary", "evidence") if k in f} for f in r.findings if isinstance(f, dict)],
                             navigation=list(r.navigation_trace)[-60:])
                if entry["status"] == "running": entry["status"] = "cancelled"
                self._save(rid, {k: v for k, v in entry.items() if k not in ("task", "researcher")})
                self.active.pop(rid, None)

        entry["task"] = asyncio.get_running_loop().create_task(run())
        return {"id": rid, "status": "running", "query": query}

    def cancel(self, rid: str) -> bool:
        e = self.active.get(rid)
        if not e or e["status"] != "running": return False
        if e.get("researcher"): e["researcher"].cancel()
        if e.get("task") and not e["task"].done(): e["task"].cancel()
        return True

    async def close(self):
        for rid in list(self.active): self.cancel(rid)
        tasks = [e["task"] for e in self.active.values() if e.get("task")]
        if tasks: await asyncio.gather(*tasks, return_exceptions=True)
