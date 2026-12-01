# SPDX-License-Identifier: AGPL-3.0-only
"""The few hooks the bridge server calls into the workspace features (kept here so api/server.py changes stay tiny)."""
from __future__ import annotations
from dataclasses import replace
from pathlib import Path
from fastapi import FastAPI, HTTPException
from ..inference.base import ProviderError
from .cloud.presets import is_cloud_key
from .cloud.secrets import default_store
from .cloud.service import CloudService
from .cloud import routes as cloud_routes
from .learning.service import Learning
from .learning import routes as learning_routes
from .arena.personas import PersonaStore          # built-in voices for group chat only; the Personas screen was removed
from .arena.compare import CompareStore
from .arena import routes as arena_routes
from .research.service import ResearchJobs
from .research import routes as research_routes
from .cookbook import routes as cookbook_routes
from .notes.store import NoteStore, RoutineReminders
from .notes import routes as notes_routes
from .documents.store import DocStore
from .documents import routes as documents_routes
from .mail.mailbox import Mailbox
from .mail.service import MailAI
from .mail import routes as mail_routes
from .cloud.secrets import KeychainSecrets, FileSecrets
import asyncio, os, sys
from .companion.service import Companion
from .companion import routes as companion_routes
from .calendar import routes as calendar_routes
from ..inference.base import ChatMessage


class _PrivateMemory:
    """What a hosted model sees of memory when personal context is not shared: nothing is recalled, new memories still save locally."""
    def __init__(self, real): self._real = real
    def search(self, *a, **k): return []
    def count(self, *a, **k): return 0
    def __getattr__(self, name): return getattr(self._real, name)


class Workspace:
    def __init__(self, svc, state_dir: Path, *, offline: bool, secrets=None, transport=None, mail_secrets=None, mail_factories=None):
        self.svc = svc
        audit = (lambda **kw: svc.audit.record(**kw)) if getattr(svc, "audit", None) else None
        self.cloud = CloudService(state_dir, secrets or default_store(state_dir), offline=offline, transport=transport, audit=audit)
        self.learning = Learning(state_dir, svc.memory, audit=audit)
        self.personas = PersonaStore(Path(state_dir) / "personas.json")
        self.compares = CompareStore(Path(state_dir) / "compare.json")
        self.offline = offline
        self.research = ResearchJobs(Path(state_dir), offline=offline)
        # note due dates become reminders in the shared routines scheduler (created after us, so looked up lazily)
        self.documents = DocStore(Path(state_dir) / "documents")
        self.notes = NoteStore(Path(state_dir) / "notes.json",
                               reminders=RoutineReminders(lambda: getattr(svc, "routine_store", None),
                                                          lambda r: svc.routines.plan(r) if getattr(svc, "routines", None) else r))
        if mail_secrets is None:                                  # the mail password lives in its own Keychain item
            mail_secrets = KeychainSecrets(service="ArjunOS Mail Password") if sys.platform == "darwin" and Path("/usr/bin/security").exists() \
                else FileSecrets(Path(state_dir) / "mail_secret.json")
        self.mail = Mailbox(Path(state_dir), mail_secrets, offline=offline, **(mail_factories or {}))
        self.mail_ai = MailAI(Path(state_dir))
        self.companion = Companion(self, Path(state_dir))                 # remote access from paired phones; off by default
        from .tailscale import Tailscale
        self.tailscale = Tailscale(Path(state_dir), getattr(svc, "policy", None), audit=audit)   # fixed commands only; system-changing ones need approval
        self._ts_task = None
        from ..meetings.service import Meetings, make_llm_for                 # Work → Meetings: local transcripts and notes of calls
        self.meetings = Meetings(state_dir, engines=lambda: getattr(svc, "voice", None), llm_for=make_llm_for(svc), audit=audit,
                                 default_model=lambda: getattr(getattr(getattr(svc, "settings", None), "value", None), "knowledge_model", "") or "")

    # provider lookup for "cloud:<id>" endpoint keys
    def provider(self, key: str):
        try: return self.cloud.provider(key)
        except ProviderError as e: raise HTTPException(409 if e.kind.value in ("rejected", "auth") else 404, str(e))

    def is_cloud(self, key: str) -> bool: return is_cloud_key(key)

    def chat_services_for(self, key: str, chat):
        """Hosted models never get computer control, the knowledge base or the Obsidian vault; memory and profile only when the user shares them."""
        if not is_cloud_key(key): return chat
        chat = replace(chat, computer=None, knowledge=None, obsidian=None)
        if not self.cloud.share_personal_context:
            chat = replace(chat, profile=None, memory=_PrivateMemory(chat.memory), apple=None)      # notes and calendar are personal
        return chat

    async def model_rows(self) -> list:
        out = []
        for key in self.cloud.usable_keys():
            try: ms = await self.cloud.list_models(key)
            except ProviderError as e: out.append({"endpoint": key, "error": e.as_dict()}); continue
            out += [{"endpoint": key, "id": m.id, "size_bytes": m.size_bytes, "family": m.family, "quantization": m.quantization,
                     "context_length": m.context_length, "capabilities": m.capabilities.__dict__, "local": False} for m in ms]
        return out

    # ---- automatic memory and skills around one chat turn ----
    def turn(self, endpoint: str, stream, model: str, messages: list) -> "Turn":
        private = is_cloud_key(endpoint) and not self.cloud.share_personal_context
        msgs, used = self.learning.prepare(messages, allow_skills=not private)
        return Turn(self, stream, model, msgs, used)

    def install(self, app: FastAPI):
        app.include_router(cloud_routes.router(self.cloud))
        app.include_router(learning_routes.router(self.learning))
        app.include_router(arena_routes.router(self))
        app.include_router(research_routes.router(self))
        app.include_router(cookbook_routes.router(self))
        app.include_router(notes_routes.router(self.notes))
        app.include_router(documents_routes.router(self, self.documents))
        app.include_router(mail_routes.router(self))
        app.include_router(companion_routes.router(self.companion))
        from . import tailscale as tailscale_mod
        app.include_router(tailscale_mod.router(self.tailscale))
        app.include_router(calendar_routes.router(self))
        from ..meetings import routes as meetings_routes
        app.include_router(meetings_routes.router(self.meetings))

    def audit(self, *, decision: str, target: str | None = None, detail: dict | None = None):
        a = getattr(self.svc, "audit", None)
        if a:
            try: a.record(actor="user", decision=decision, target=target, detail=detail)
            except Exception: pass

    async def startup(self):
        try: await self.companion.startup()
        except Exception: pass
        if os.environ.get("JARVIS_NO_TAILSCALE_AUTOSTART") != "1":        # opens the installed Tailscale app once, in the background
            self._ts_task = asyncio.create_task(self._tailscale_autostart())

    async def _tailscale_autostart(self):
        try: await self.tailscale.autostart_now()
        except Exception: pass

    async def close(self):
        if self._ts_task and not self._ts_task.done(): self._ts_task.cancel()
        await self.companion.close()
        await self.research.close()
        await self.learning.close()
        await self.cloud.close()


class Turn:
    """Watches one streamed reply, then hands it to background learning."""
    def __init__(self, ws: Workspace, stream, model: str, messages: list, used: list):
        self.ws, self.stream, self.model, self.messages, self.used = ws, stream, model, messages, used
        self.reply: list = []; self.tools: set = set(); self.failed = False

    def see(self, ev: dict):
        if "delta" in ev: self.reply.append(ev.get("delta") or "")
        elif "tool" in ev and isinstance(ev["tool"], dict):
            self.tools.add(ev["tool"].get("id"))
            if ev["tool"].get("name") == "computer": self.failed = True          # never learn from runs that controlled the Mac
        elif "error" in ev: self.failed = True

    def finish(self):
        if self.failed: return
        try: self.ws.learning.after_chat(self.stream, self.model, self.messages, "".join(self.reply), tool_count=len(self.tools), used=self.used)
        except Exception: pass                                   # learning must never break a chat
