# SPDX-License-Identifier: AGPL-3.0-only
# Plays the role of Odysseus's post-response hooks (chat_routes -> memory_extractor.extract_and_store,
# skill_extractor.maybe_extract_skill) and its skill audit loop, run one job at a time in the background.
"""After each chat turn: learn durable facts and reusable procedures; judge and improve the skills that were used."""
from __future__ import annotations
import asyncio, json, logging
from pathlib import Path
from ...inference.base import ChatMessage, collect
from .memory import extract_and_store
from .skills import SkillStore, maybe_extract_skill, review_and_improve, skill_context, flatten

log = logging.getLogger(__name__)
DEFAULTS = {"auto_memory": True, "auto_skills": True, "skill_review": True, "use_skills": True}


class Learning:
    def __init__(self, state_dir: Path, memory, audit=None):
        self.path = Path(state_dir) / "learning.json"
        self.memory = memory
        self.skills = SkillStore(Path(state_dir) / "skills")
        self.audit = audit or (lambda **kw: None)
        self._queue: asyncio.Queue | None = None
        self._worker: asyncio.Task | None = None
        self.last: dict = {}                                   # what the last background run did (for the Skills screen)

    # ---- settings ----
    @property
    def config(self) -> dict:
        try: d = json.loads(self.path.read_text())
        except (OSError, ValueError): d = {}
        return {k: bool(d.get(k, v)) for k, v in DEFAULTS.items()}

    def configure(self, **changes) -> dict:
        cfg = self.config | {k: bool(v) for k, v in changes.items() if k in DEFAULTS and v is not None}
        self.path.parent.mkdir(parents=True, exist_ok=True); self.path.write_text(json.dumps(cfg, indent=1))
        return cfg

    # ---- before the model answers ----
    def prepare(self, messages: list, *, allow_skills: bool = True) -> tuple[list, list[str]]:
        """Adds the skills that match the latest request as a system note. Returns (messages, names of skills used)."""
        if not (allow_skills and self.config["use_skills"]): return messages, []
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        found = self.skills.relevant(last_user)
        if not found: return messages, []
        note = skill_context(found)
        msgs = list(messages)
        if msgs and msgs[0].role == "system": msgs[0] = ChatMessage("system", msgs[0].content + "\n\n" + note)
        else: msgs.insert(0, ChatMessage("system", note))
        for s in found: self.skills.record_use(s["name"])
        return msgs, [s["name"] for s in found]

    # ---- after the model answered ----
    def after_chat(self, stream_fn, model: str, messages: list, reply: str, *, tool_count: int, used: list[str], project=None, extra=None):
        """Queue background learning for this turn. stream_fn(model, msgs) -> chat stream (the same model that answered)."""
        cfg = self.config
        if not (cfg["auto_memory"] or cfg["auto_skills"] or (cfg["skill_review"] and used) or extra): return
        if not reply.strip(): return
        plain = [{"role": m.role, "content": m.content} for m in messages if m.role in ("user", "assistant") and m.content]   # system notes (skills, persona) are not transcript
        plain.append({"role": "assistant", "content": reply})
        async def llm(msgs: list[dict]) -> str:
            text, _ = await asyncio.wait_for(collect(stream_fn(model, [ChatMessage(m["role"], m["content"]) for m in msgs])), 180)
            return text
        job = (llm, plain, tool_count, list(used), project, cfg, extra)
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=20)
            self._worker = asyncio.get_running_loop().create_task(self._run())
        try: self._queue.put_nowait(job)
        except asyncio.QueueFull: log.info("learning queue full; skipping this turn")

    async def _run(self):
        while True:
            job = await self._queue.get()
            try: await self.learn(*job)
            except Exception as e: log.warning("background learning failed: %s", e)
            finally: self._queue.task_done()

    async def learn(self, llm, plain: list[dict], tool_count: int, used: list[str], project, cfg: dict, extra=None) -> dict:
        out: dict = {"memories": [], "skill": None, "reviews": {}}
        if cfg["auto_memory"]:
            added = await extract_and_store(self.memory, llm, plain, project=project)
            out["memories"] = [m.content for m in added]
            for m in added: self.audit(actor="agent", decision="memory_auto_saved", target=m.id)
        if cfg["skill_review"]:
            task = next((m["content"] for m in reversed(plain) if m["role"] == "user"), "")
            for name in used:
                v = await review_and_improve(self.skills, llm, name, task, flatten(plain, 2000))
                if v: out["reviews"][name] = v.get("verdict")
        if cfg["auto_skills"] and not used:
            sk = await maybe_extract_skill(self.skills, llm, plain, rounds=1 + (tool_count > 0), tool_count=tool_count)
            if sk and not sk.get("_deduped"):
                out["skill"] = sk["name"]; self.audit(actor="agent", decision="skill_learned", target=sk["name"])
        if extra is not None:
            try: await extra(llm, plain)                                    # e.g. the active persona's continuity notes
            except Exception as e: log.warning("persona notes update failed: %s", e)
        self.last = out
        return out

    async def drain(self):
        if self._queue is not None: await self._queue.join()

    async def close(self):
        if self._worker: self._worker.cancel()
