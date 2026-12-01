# SPDX-License-Identifier: Apache-2.0
"""The hooks api/server.py calls into the agent studio (kept here so server.py changes stay small), and its HTTP routes."""
from __future__ import annotations
import asyncio, json, time, uuid
from dataclasses import replace
from functools import cached_property
from pathlib import Path
from typing import AsyncIterator
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from ..inference.base import ChatMessage, ProviderError, collect
from ..security.redact import redact, redact_text
from .jsonstore import JsonFile
from .prompt import PromptStore, PromptComposer, DEFAULT_SYSTEM_PROMPT
from .usermodel import UserModel
from .specialists import SpecialistStore, TEMPLATES
from . import cliproviders
# Everything else (history index, importers, marketplace, coding panes, scripts, Docker/SSH, WhatsApp, built-for-you, outputs)
# is imported and created on first use, so a bridge that never touches them never pays for them (Studio's cached properties).


class Studio:
    def __init__(self, svc, state_dir: Path, *, offline: bool, conversations_dir: Path | None = None, home: Path | None = None):
        self.svc, self.offline = svc, offline
        self.root = Path(state_dir) / "studio"; self.root.mkdir(parents=True, exist_ok=True)
        audit = lambda **kw: svc.audit.record(**kw)
        self.audit = audit
        self.cfg = JsonFile(self.root / "studio.json", {})
        self.specialists = SpecialistStore(self.root / "agents")
        self.user_model = UserModel(self.root, audit=audit)
        self.prompts = PromptStore(self.root)
        self.composer = PromptComposer(self.prompts, self.user_model, self.specialists, name=lambda: svc.settings.value.assistant_name)
        self._conv = Path(conversations_dir) if conversations_dir else Path(state_dir).parent / "conversations"
        self._home = home
        self._previews: dict = {}
        self.cli: dict = {}
        self._bg: asyncio.Task | None = None

    # ---- created on first use ----
    @cached_property
    def history(self):
        from .history import HistoryIndex
        return HistoryIndex(self.root / "history.db", {"chat": self._conv, "agent": self.specialists.root / "chats", "whatsapp": self.root / "whatsapp_chat"})

    @cached_property
    def outputs(self):
        from .outputs import OutputStore
        return OutputStore(self.root / "outputs")

    @cached_property
    def importer(self):
        from .importers import Importer
        ws = self.svc.workspace
        return Importer(self.root, memory=self.svc.memory, skills=ws.learning.skills, mcp=self.svc.mcp, personas=ws.personas, home=self._home, audit=self.audit)

    @cached_property
    def built(self):
        from .builtforyou import BuiltForYou
        svc = self.svc
        return BuiltForYou(self.root, history=self.history, skills=svc.workspace.learning.skills, routines=svc.routine_store,
                           routine_planner=lambda r: svc.routines.plan(r), specialists=self.specialists, audit=self.audit)

    @cached_property
    def market(self):
        from .marketplace import Marketplace
        svc = self.svc
        return Marketplace(self.root / "marketplace", skills=svc.workspace.learning.skills, specialists=self.specialists, mcp=svc.mcp, offline=self.offline, audit=self.audit)

    @cached_property
    def backend_settings(self):
        from .backends import BackendSettings
        return BackendSettings(self.root)

    @cached_property
    def backend_shell(self):
        from .backends import BackendShellRunner
        return BackendShellRunner(self.backend_settings, self.svc.sandbox.workspace, self.svc.policy, self.svc.audit, self.root)

    @cached_property
    def scripts(self):
        from .progtools import ScriptRunner
        return ScriptRunner(self.svc.sandbox.workspace, self.svc.policy, self.svc.audit, self._script_tools(), enabled=lambda: self.config()["scripts"])

    @cached_property
    def coding(self):
        from .coding import CodingPanes
        return CodingPanes(self.root / "coding", self.svc.policy, self.svc.audit, endpoints=self._endpoints, builtin=self._builtin_agent)

    @cached_property
    def whatsapp(self):
        from .whatsapp import WhatsAppGateway
        svc = self.svc
        return WhatsAppGateway(self.root / "whatsapp", respond=self._whatsapp_reply, transcribe=lambda wav: svc.voice.transcribe(wav), audit=self.audit, offline=self.offline)

    def _whatsapp_always(self) -> bool:
        try: return bool(json.loads((self.root / "whatsapp" / "whatsapp.json").read_text()).get("always_on"))
        except Exception: return False

    async def _scan_started(self):
        if self._whatsapp_wanted(): await self.whatsapp.begin_scan()

    async def _scan_ended(self):
        if "whatsapp" in self.__dict__: await self.whatsapp.end_scan()

    def _whatsapp_wanted(self) -> bool:
        """Reads the switch without loading the gateway: an unused WhatsApp costs nothing."""
        try: return bool(json.loads((self.root / "whatsapp" / "whatsapp.json").read_text()).get("enabled"))
        except (OSError, ValueError): return False

    # ---- small settings ----
    def config(self) -> dict:
        d = self.cfg.read()
        return {"scripts": bool(d.get("scripts", False)), "cli_claude": bool(d.get("cli_claude", False)), "cli_codex": bool(d.get("cli_codex", False)),
                "cli_share_personal": bool(d.get("cli_share_personal", False)), "default_model": str(d.get("default_model") or "")}

    def configure(self, **ch) -> dict:
        def f(d):
            for k in ("scripts", "cli_claude", "cli_codex", "cli_share_personal"):
                if ch.get(k) is not None: d[k] = bool(ch[k])
            if ch.get("default_model") is not None:
                m = str(ch["default_model"]).strip()
                if m and "|" not in m: raise ValueError("model must look like 'endpoint|model'")
                d["default_model"] = m
        self.cfg.update(f); return self.config()

    # ---- chat hooks ----
    def is_cli(self, key: str) -> bool:
        return cliproviders.is_cli_key(key) and self.config().get(f"cli_{key[4:]}", False)

    def provider(self, key: str):
        if not self.is_cli(key): raise HTTPException(404, "That subscription is not switched on (Settings → Subscriptions).")
        p = self.cli.get(key)
        if p is None: p = self.cli[key] = cliproviders.CliProvider(key[4:], self.root / "cli-scratch" / key[4:])
        return p

    async def model_rows(self) -> list:
        out = []
        for cli in cliproviders.CLIS:
            key = cliproviders.key_for(cli)
            if not self.is_cli(key): continue
            p = self.provider(key)
            if not p.binary: continue
            out += [{"endpoint": key, "id": m.id, "size_bytes": None, "family": cli, "quantization": None, "context_length": 200_000,
                     "capabilities": m.capabilities.__dict__, "local": False} for m in await p.list_models()]
        return out

    def chat_services(self, endpoint: str, specialist: str | None, chat, *, folder: str | None = None):
        """Per request: the system prompt / context files / learned model, the chosen terminal backend, scripts, subscription limits."""
        personal = chat.profile is not None
        if cliproviders.is_cli_key(endpoint):
            chat = replace(chat, computer=None, knowledge=None, obsidian=None)
            if not self.config()["cli_share_personal"]:
                from ..workspace.integration import _PrivateMemory
                chat = replace(chat, profile=None, memory=_PrivateMemory(chat.memory)); personal = False
        if specialist and self.specialists.get(specialist) is None: raise HTTPException(404, "unknown specialist agent")
        extra = {"prompt": self.composer.bind(specialist=specialist, personal=personal, folder=folder)}
        if chat.shell is not None and (self.root / "exec_backends.json").exists() and self.backend_settings.value()["backend"] != "local": extra["shell"] = self.backend_shell
        if self.config()["scripts"]:
            from .progtools import ScriptRunner
            if ScriptRunner.available(): extra["scripts"] = self.scripts
        return replace(chat, **extra)

    # ---- running one turn outside /v1/chat (specialists, WhatsApp, routines, the built-in coding agent) ----
    async def pick_model(self, preferred: str = "") -> str:
        for ref in (preferred, self.config()["default_model"], self.svc.settings.value.knowledge_model):
            if ref and "|" in ref:
                try:
                    if ref.split("|", 1)[0].startswith(("cli:", "cloud:")) or getattr(self.svc.provider_for(ref.split("|", 1)[0]), "local", False): return ref
                except HTTPException: continue
        from ..orchestration.resources import pick_worker
        w = pick_worker(list((await self.svc.model_rows()).values()))
        if not w: raise HTTPException(409, "No local chat model is available. Start Ollama or LM Studio, or choose a model.")
        return w.ref

    async def turn(self, ref: str, messages: list, chat) -> AsyncIterator[dict]:
        from ..chat.orchestrator import run_chat
        from ..chat.budget import effective_window
        from ..inference.ollama import OllamaProvider
        key, _, model = ref.partition("|")
        prov = self.svc.provider_for(key)
        if not prov.local and self.offline: raise HTTPException(409, "offline mode is on; remote providers are disabled")
        ctx = await self.svc.model_context(prov, key, model)
        window, num_ctx = effective_window(ctx, self.svc.settings.value.context_max_tokens, engine_sets_window=isinstance(prov, OllamaProvider))
        opts = {"num_ctx": num_ctx} if num_ctx else {}
        def stream(m, msgs, **extra): return prov.chat_stream(m, msgs, **{**opts, **extra})
        async for ev in run_chat(stream, model, messages, chat, context_window=window):
            yield redact(ev)

    async def complete(self, ref: str, messages: list, chat) -> str:
        out = []
        async for ev in self.turn(ref, messages, chat):
            if "delta" in ev: out.append(ev["delta"] or "")
            elif "error" in ev: raise RuntimeError((ev["error"] or {}).get("message", "the model failed"))
        return "".join(out).strip()

    def _base_chat(self, endpoint: str, specialist: str | None = None, folder: str | None = None):
        chat = self.svc.workspace.chat_services_for(endpoint, self.svc.chat)
        return self.chat_services(endpoint, specialist, replace(chat, computer=None), folder=folder)

    async def agent_chat(self, aid: str, text: str, ref: str | None) -> AsyncIterator[dict]:
        a = self.specialists.get(aid)
        if a is None: raise HTTPException(404, "unknown agent")
        ref = await self.pick_model(ref or a.get("model") or "")
        hist = self.specialists.chat(aid)["messages"][-40:]
        msgs = [ChatMessage(m["role"], m["content"]) for m in hist if m["role"] in ("user", "assistant")] + [ChatMessage("user", text)]
        self.specialists.append(aid, "user", text)
        chat = self._base_chat(ref.split("|", 1)[0], aid, a.get("project_folder") or None)
        out = []
        yield {"model": ref}
        try:
            async for ev in self.turn(ref, msgs, chat):
                if "delta" in ev: out.append(ev["delta"] or "")
                yield ev
        finally:
            reply = "".join(out).strip()
            if reply: self.specialists.append(aid, "assistant", reply, model=ref)

    async def _whatsapp_reply(self, fenced: str, raw: str, sender: str) -> str:
        """WhatsApp shares the app's memory and keeps its own running conversation (searchable as source "whatsapp")."""
        store = JsonFile(self.root / "whatsapp_chat" / "whatsapp.json", {})
        conv = store.read() or {"id": "whatsapp", "title": "WhatsApp", "createdAt": _iso(), "messages": []}
        ref = await self.pick_model()
        hist = [ChatMessage(m["role"], m["content"]) for m in conv["messages"][-20:] if m["role"] in ("user", "assistant")]
        reply = await self.complete(ref, hist + [ChatMessage("user", fenced)], self._base_chat(ref.split("|", 1)[0]))
        conv["messages"] += [{"role": "user", "content": raw, "createdAt": _iso()}, {"role": "assistant", "content": reply, "createdAt": _iso(), "model": ref}]
        conv["messages"] = conv["messages"][-400:]; conv["updatedAt"] = _iso(); conv["model"] = ref
        store.write(conv)
        pending = self.svc.policy.pending()
        if pending: reply += "\n\n(Waiting for your approval in the ArjunOS app on your Mac.)"
        return reply

    async def _builtin_agent(self, pane, prompt: str, emit):
        """The ArjunOS coding agent: a local model with the sandboxed terminal and file creation, working in the pane's worktree."""
        from ..tools.sandbox import ShellSandbox
        from ..tools.shell import ShellRunner
        from ..tools.files import FileCreator
        svc = self.svc
        ref = pane.model or await self.pick_model()
        if not getattr(svc.provider_for(ref.split("|", 1)[0]), "local", False): raise RuntimeError("The built-in agent only uses models on this Mac.")
        box = ShellSandbox(pane.worktree, backend=svc.sandbox.backend, node=svc.sandbox.node, timeout=svc.sandbox.timeout)
        chat = replace(svc.chat, shell=ShellRunner(box, svc.policy, svc.audit), files=FileCreator(box.workspace, svc.policy), computer=None, obsidian=None, knowledge=None)
        chat = self.chat_services(ref.split("|", 1)[0], None, chat, folder=pane.worktree)
        hist = [ChatMessage("user" if l["kind"] == "user" else "assistant", l["text"]) for l in pane.log[-60:] if l["kind"] in ("user", "text")]
        msgs = [ChatMessage("system", "You are a coding agent working in a git worktree of the user's project. Use the terminal to look around and "
                                      "node to edit files; every command needs the user's approval in the app. Finish with a short summary of what you changed.")]
        msgs += hist[:-1] + [ChatMessage("user", prompt)]
        buf = ""
        async for ev in self.turn(ref, msgs, chat):
            if "delta" in ev:
                buf += ev["delta"] or ""
                while "\n" in buf: a, buf = buf.split("\n", 1); emit("text", a)
            elif "tool" in ev and isinstance(ev["tool"], dict):
                t = ev["tool"]; emit("tool", f"▸ {t.get('name')} {json.dumps(t.get('args') or {})[:200]} [{t.get('status')}]")
            elif "approval" in ev: emit("info", "Waiting for your approval (Tasks screen or the approval card).")
            elif "error" in ev: emit("error", str((ev["error"] or {}).get("message")))
        if buf: emit("text", buf)

    def _endpoints(self) -> list:
        return [{"key": e.key, "kind": e.kind, "base_url": e.base_url} for e in self.svc.scanner.endpoints() if e.usable]

    def _script_tools(self) -> dict:
        svc = self.svc
        async def web_search(a, emit):
            if not svc.settings.value.web_search_active: return {"error": "Web search is not switched on."}
            rs = await svc.search.search(str(a.get("query", ""))[:200], max_results=5)
            return [{"title": r.title, "url": r.url, "snippet": r.snippet} for r in rs]
        async def recall(a, emit):
            return [h.memory.content for h in await asyncio.to_thread(svc.memory.search, str(a.get("query", "")), limit=5)]
        async def history_search(a, emit):
            return [{"title": h["title"], "role": h["role"], "snippet": h["snippet"]} for h in self.history.search(str(a.get("query", "")), limit=8)["hits"]]
        def _path(p):
            from ..security.paths import resolve_within
            return resolve_within(svc.sandbox.workspace, str(p or "."))
        async def read_file(a, emit):
            f = _path(a.get("path"))
            if not f.is_file() or f.stat().st_size > 2 * 2**20: return {"error": "not a readable file (max 2 MB)"}
            return f.read_text(encoding="utf-8", errors="replace")
        async def list_files(a, emit):
            d = _path(a.get("path"))
            return sorted(x.name + ("/" if x.is_dir() else "") for x in d.iterdir())[:500] if d.is_dir() else {"error": "not a folder"}
        async def shell(a, emit):
            if not svc.settings.value.shell_enabled: return {"error": "The terminal is turned off."}
            return await svc.shell.run(str(a.get("command", "")), emit)
        async def mcp(a, emit):
            return await svc.mcp.call(str(a.get("name", "")), a.get("args") or {}, emit)
        return {"web_search": web_search, "recall": recall, "history_search": history_search, "read_file": read_file, "list_files": list_files,
                "shell": shell, "mcp": mcp}

    # ---- routines: specialist runs and WhatsApp delivery ----
    async def run_agent_routine(self, routine) -> str:
        msgs = [ChatMessage("user", routine.message or routine.title)]
        if routine.agent_id and self.specialists.get(routine.agent_id) is None: raise RuntimeError("the routine's agent was deleted")
        a = self.specialists.get(routine.agent_id) if routine.agent_id else None
        ref = await self.pick_model(routine.model or (a or {}).get("model", ""))
        if not getattr(self.svc.provider_for(ref.split("|", 1)[0]), "local", False) and not cliproviders.is_cli_key(ref.split("|", 1)[0]):
            raise RuntimeError("routines only use models on this Mac or your own subscriptions")
        chat = self._base_chat(ref.split("|", 1)[0], routine.agent_id or None)
        chat = replace(chat, shell=None, scripts=None, mcp=None)               # nobody is watching a scheduled run: no tools that need approval
        text = await self.complete(ref, msgs, chat)
        self.outputs.add(kind="routine" if not a else "agent", title=routine.title, text=text, agent_id=routine.agent_id or "", source_ref=f"{routine.id}:{int(time.time())}")
        if a: self.specialists.append(a["id"], "assistant", f"**{routine.title}** (routine)\n\n{text}", model=ref)
        return text

    async def deliver(self, routine, title: str, body: str) -> None:
        if "whatsapp" in (getattr(routine, "deliver", None) or []):
            ok = await self.whatsapp.deliver(title, body)
            self.audit(actor="system", decision="routine_delivered", detail={"routine": routine.id, "channel": "whatsapp", "ok": ok})

    # ---- background: WhatsApp, the learned model, built-for-you ----
    async def startup(self):
        if self._whatsapp_wanted() and self._whatsapp_always():               # not even imported unless switched on; by default it only runs during knowledge scans
            try: await self.whatsapp.start(reason="always")
            except Exception: pass
        self.svc.knowledge.run_hooks.append((self._scan_started, self._scan_ended))
        self._bg = asyncio.get_running_loop().create_task(self._background())

    async def _background(self):
        await asyncio.sleep(3600)                                         # nothing optional runs (or loads) in the first hour after start
        while True:
            try:
                await asyncio.to_thread(self.built.scan)
                st = self.user_model.state()
                if st["settings"]["auto"] and (st["last_run"] or 0) < time.time() - 86400: await self.learn_user_model()
            except asyncio.CancelledError: raise
            except Exception: pass
            await asyncio.sleep(6 * 3600)

    async def learn_user_model(self, ref: str = "") -> dict:
        msgs = await asyncio.to_thread(self.history.recent_user_messages, 40)
        if len(msgs) < 3: return {"added": 0, "confirmed": 0, "note": "Not enough of your messages yet."}
        ref = await self.pick_model(ref)
        prov = self.svc.provider_for(ref.split("|", 1)[0])
        if not getattr(prov, "local", False): raise HTTPException(409, "The learned profile only uses a model on this Mac.")
        text, _ = await asyncio.wait_for(collect(prov.chat_stream(ref.split("|", 1)[1], [ChatMessage("user", self.user_model.prompt_for(msgs))],
                                                                  temperature=0, num_predict=700, max_tokens=700, think=False, keep_alive="1m")), 300)
        return self.user_model.merge(text)

    async def close(self):
        if self._bg: self._bg.cancel()
        if "whatsapp" in self.__dict__: await self.whatsapp.stop()
        if "coding" in self.__dict__:
            for p in list(self.coding.panes):
                try: self.coding.stop(p)
                except Exception: pass
        if "history" in self.__dict__: self.history.close()

    def install(self, app: FastAPI):
        app.include_router(router(self))


def _iso() -> str: return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ------------------------------------------------------------------ HTTP
class PromptText(BaseModel): text: str = Field(max_length=20_000)
class PromptCfg(BaseModel):
    enabled: bool | None = None; project_folder: str | None = Field(default=None, max_length=1000); context_files: bool | None = None
    context_max_chars: int | None = Field(default=None, ge=1500, le=40_000); user_model: bool | None = None
class TraitIn(BaseModel): text: str = Field(max_length=300); category: str = "other"
class TraitPatch(BaseModel): text: str | None = Field(default=None, max_length=300); category: str | None = None; pinned: bool | None = None
class UMCfg(BaseModel): auto: bool | None = None; include_in_chat: bool | None = None
class ModelIn(BaseModel): model: str = Field(default="", max_length=300)
class SummaryIn(BaseModel): query: str = Field(min_length=1, max_length=500); model: str = Field(default="", max_length=300)
class ExportIn(BaseModel): ids: list[str] = Field(default_factory=list, max_length=5000); include_system_prompt: bool = False
class IdsIn(BaseModel): ids: list[str] = Field(default_factory=list, max_length=2000)
class AgentIn(BaseModel):
    name: str | None = Field(default=None, max_length=60); description: str | None = Field(default=None, max_length=300)
    system_prompt: str | None = Field(default=None, max_length=12_000); prompt_mode: str | None = None; icon: str | None = Field(default=None, max_length=60)
    model: str | None = Field(default=None, max_length=300); project_folder: str | None = Field(default=None, max_length=1000); template: str | None = None
class AgentMsg(BaseModel): text: str = Field(min_length=1, max_length=50_000); model: str = Field(default="", max_length=300)
class OutputIn(BaseModel): title: str = Field(min_length=1, max_length=200); text: str = Field(min_length=1, max_length=400_000)
class OnOff(BaseModel): enabled: bool
class MarketCfg(BaseModel): catalog_allowed: bool | None = None; catalog_url: str | None = Field(default=None, max_length=500)
class MarketPreviewIn(BaseModel): key: str | None = Field(default=None, max_length=300); git: str | None = Field(default=None, max_length=500); folder: str | None = Field(default=None, max_length=1000)
class MarketInstallIn(BaseModel): preview_id: str = Field(max_length=40); keys: list[str] = Field(max_length=400); approved: bool = False
class StudioCfg(BaseModel):
    scripts: bool | None = None; cli_claude: bool | None = None; cli_codex: bool | None = None; cli_share_personal: bool | None = None
    default_model: str | None = Field(default=None, max_length=300)
class BackendIn(BaseModel):
    backend: str | None = None; docker_image: str | None = Field(default=None, max_length=300); docker_network: bool | None = None
    docker_memory_mb: int | None = None; ssh_target: str | None = Field(default=None, max_length=320); ssh_port: int | None = None; ssh_dir: str | None = Field(default=None, max_length=200)
class ScriptIn(BaseModel): code: str = Field(min_length=1, max_length=20_000)
class PaneIn(BaseModel): project: str = Field(max_length=1000); agent: str = Field(max_length=20); model: str = Field(default="", max_length=300)
class PromptIn(BaseModel): text: str = Field(min_length=1, max_length=50_000)
class FileIn(BaseModel): path: str = Field(max_length=1000); content: str = Field(max_length=4_000_000)
class CommitIn(BaseModel): message: str = Field(default="", max_length=2000)
class GateIn(BaseModel): approval_id: str | None = Field(default=None, max_length=40)
class PushIn(BaseModel):
    approval_id: str | None = Field(default=None, max_length=40); pull_request: bool = False
    title: str = Field(default="", max_length=200); body: str = Field(default="", max_length=20_000)
class FolderIn(BaseModel): folder: str = Field(max_length=1000)
class WACfg(BaseModel): enabled: bool | None = None; consented: bool | None = None; allowed: list[str] | None = Field(default=None, max_length=10); always_on: bool | None = None
class ConsentIn(BaseModel): consent: bool = False


def _bad(e: Exception) -> HTTPException:
    if isinstance(e, KeyError): return HTTPException(404, "not found")
    if isinstance(e, PermissionError): return HTTPException(403, str(e))
    return HTTPException(422, redact_text(str(e))[:500])


def _sse(gen) -> StreamingResponse:
    async def run():
        try:
            async for ev in gen: yield "data: " + json.dumps(ev) + "\n\n"
        except HTTPException as e: yield "data: " + json.dumps({"error": {"kind": "rejected", "message": e.detail}}) + "\n\n"
        except Exception as e: yield "data: " + json.dumps({"error": {"kind": "internal", "message": redact_text(f"{type(e).__name__}: {e}")}}) + "\n\n"
    return StreamingResponse(run(), media_type="text/event-stream")


def router(st: Studio) -> APIRouter:
    r = APIRouter(prefix="/v1/studio")
    svc = st.svc

    def guard(fn):
        import functools
        @functools.wraps(fn)
        async def w(*a, **k):
            try:
                res = fn(*a, **k)
                return await res if asyncio.iscoroutine(res) else res
            except HTTPException: raise
            except (ValueError, KeyError, PermissionError) as e: raise _bad(e)
            except RuntimeError as e:
                if type(e).__name__ == "GitError": raise _bad(e)
                raise
        return w

    # ---- settings shared by several pages ----
    @r.get("/settings")
    async def get_cfg(): return st.config()
    @r.put("/settings")
    @guard
    async def put_cfg(b: StudioCfg): return st.configure(**b.model_dump())

    # ---- system prompt + context files ----
    @r.get("/prompt")
    async def prompt_get(window: int | None = None):
        c = st.composer.compose(window=window)
        return {"text": st.prompts.text(), "default": DEFAULT_SYSTEM_PROMPT, "customised": st.prompts.customised, "config": st.prompts.config(),
                "preview": c.text, "parts": c.parts, "context_files": c.context_files, "path": str(st.prompts.file)}
    @r.put("/prompt")
    @guard
    async def prompt_put(b: PromptText):
        st.prompts.save(b.text); svc.audit.record(actor="user", decision="system_prompt_edited", detail={"chars": len(b.text)}); return await prompt_get()
    @r.post("/prompt/reset")
    async def prompt_reset(): st.prompts.reset(); return await prompt_get()
    @r.put("/prompt/config")
    @guard
    async def prompt_cfg(b: PromptCfg): st.prompts.configure(**b.model_dump()); return await prompt_get()

    # ---- learned user model ----
    @r.get("/user-model")
    async def um(): return st.user_model.state()
    @r.put("/user-model/settings")
    async def um_cfg(b: UMCfg): return st.user_model.configure(**b.model_dump())
    @r.post("/user-model/traits")
    @guard
    async def um_add(b: TraitIn): return st.user_model.add(b.text, b.category)
    @r.patch("/user-model/traits/{tid}")
    @guard
    async def um_edit(tid: str, b: TraitPatch): return st.user_model.edit(tid, **b.model_dump())
    @r.delete("/user-model/traits/{tid}")
    async def um_reject(tid: str):
        if not st.user_model.reject(tid): raise HTTPException(404, "not found")
        return {"rejected": tid}
    @r.post("/user-model/clear")
    async def um_clear(): return {"cleared": st.user_model.clear()}
    @r.post("/user-model/learn")
    @guard
    async def um_learn(b: ModelIn): return await st.learn_user_model(b.model)

    # ---- search past conversations + export ----
    @r.get("/history/search")
    async def h_search(q: str, role: str | None = None, source: str | None = None, sort: str = "relevance", limit: int = 30):
        return await asyncio.to_thread(st.history.search, q[:500], limit=limit, role=role, source=source, sort=sort)
    @r.get("/history/stats")
    async def h_stats(): return await asyncio.to_thread(st.history.stats)
    @r.post("/history/summary")
    @guard
    async def h_summary(b: SummaryIn):
        from .history import summary_prompt
        res = await asyncio.to_thread(st.history.search, b.query, limit=20)
        if not res["hits"]: return {"summary": "", "hits": 0}
        ref = await st.pick_model(b.model)
        prov = svc.provider_for(ref.split("|", 1)[0])
        if not getattr(prov, "local", False): raise HTTPException(409, "Summaries of your past chats are only written by a model on this Mac.")
        text, _ = await asyncio.wait_for(collect(prov.chat_stream(ref.split("|", 1)[1], [ChatMessage("user", summary_prompt(b.query, res["hits"]))],
                                                                  num_predict=500, max_tokens=500, think=False, keep_alive="1m")), 240)
        return {"summary": redact_text(text.strip()), "hits": len(res["hits"]), "model": ref}
    @r.post("/history/export")
    async def h_export(b: ExportIn):
        from .history import export_jsonl
        sp = st.prompts.text().replace("{today}", "") if b.include_system_prompt else None
        text, n = await asyncio.to_thread(export_jsonl, st.history, b.ids or None, system_prompt=sp)
        svc.audit.record(actor="user", decision="trajectories_exported", detail={"conversations": n})
        return {"jsonl": text, "count": n, "format": "sharegpt"}

    # ---- import from other agents ----
    @r.get("/import/sources")
    async def imp_sources(): return {"sources": st.importer.detect(), "history": st.importer.history()}
    @r.get("/import/{sid}/preview")
    @guard
    async def imp_preview(sid: str):
        p = await asyncio.to_thread(st.importer.preview, sid)
        return {**p, "items": [{k: v for k, v in i.items() if k != "data"} | {"text": i["data"] if isinstance(i["data"], str) else json.dumps(i["data"], indent=1)}
                               for i in p["items"]]}
    @r.post("/import/{sid}/apply")
    @guard
    async def imp_apply(sid: str, b: IdsIn): return await st.importer.apply(sid, b.ids)
    @r.post("/import/{iid}/revert")
    @guard
    async def imp_revert(iid: str): return await st.importer.revert(iid)

    # ---- specialist agents ----
    @r.get("/agents")
    async def ag_list(): return {"agents": st.specialists.all(), "templates": [{"id": k, **{x: v[x] for x in ("name", "icon", "description")}} for k, v in TEMPLATES.items()]}
    @r.post("/agents", status_code=201)
    @guard
    async def ag_new(b: AgentIn):
        d = b.model_dump(exclude_none=True); t = d.pop("template", None)
        return st.specialists.create(d, template=t)
    @r.get("/agents/{aid}")
    @guard
    async def ag_get(aid: str):
        a = st.specialists.get(aid)
        if a is None: raise KeyError(aid)
        routines = [x.as_dict() for x in svc.routine_store.list() if getattr(x, "agent_id", "") == aid]
        return {"agent": a, "chat": st.specialists.chat(aid), "routines": routines, "outputs": [o for o in st.outputs.all() if o.get("agent_id") == aid][-50:]}
    @r.put("/agents/{aid}")
    @guard
    async def ag_put(aid: str, b: AgentIn): return st.specialists.update(aid, b.model_dump(exclude_none=True))
    @r.delete("/agents/{aid}")
    async def ag_del(aid: str):
        if not st.specialists.delete(aid): raise HTTPException(404, "not found")
        return {"deleted": aid}
    @r.delete("/agents/{aid}/chat")
    @guard
    async def ag_clear(aid: str): st.specialists.clear_chat(aid); return {"cleared": aid}
    @r.post("/agents/{aid}/chat")
    async def ag_chat(aid: str, b: AgentMsg):
        if st.specialists.get(aid) is None: raise HTTPException(404, "unknown agent")
        return _sse(st.agent_chat(aid, b.text, b.model or None))
    @r.post("/agents/{aid}/outputs", status_code=201)
    @guard
    async def ag_save(aid: str, b: OutputIn):
        if st.specialists.get(aid) is None: raise KeyError(aid)
        return st.outputs.add(kind="agent", title=b.title, text=b.text, agent_id=aid)

    # ---- outputs gallery ----
    def _capture_crews():
        for cid, s in list(getattr(svc, "crews", {}).items()):
            run = getattr(s, "run", None)
            if run is not None and getattr(run, "final_text", ""):
                st.outputs.add(kind="crew", title=(getattr(run, "task", "") or "Crew report")[:120], text=run.final_text, source_ref=f"crew:{cid}")
    @r.get("/outputs")
    async def out_list(kind: str = "", q: str = ""):
        from .outputs import gallery
        _capture_crews()
        ws = svc.workspace
        return {"outputs": await asyncio.to_thread(gallery, st.outputs, documents=ws.documents, notes=ws.notes, research=ws.research,
                                                   workspace=svc.sandbox.workspace, kind=kind, q=q[:200])}
    @r.get("/outputs/{oid}")
    @guard
    async def out_get(oid: str):
        row = next((o for o in st.outputs.all() if o["id"] == oid), None)
        if row is None: raise KeyError(oid)
        return {**row, "text": st.outputs.text(oid)}
    @r.get("/outputs-file")
    @guard
    async def out_file(path: str):
        from ..security.paths import resolve_within
        f = resolve_within(svc.sandbox.workspace, path)
        if not f.is_file() or f.stat().st_size > 2 * 2**20: raise ValueError("Only files up to 2 MB can be shown.")
        return {"path": path, "text": f.read_text(encoding="utf-8", errors="replace")}
    @r.delete("/outputs/{oid}")
    async def out_del(oid: str):
        if not st.outputs.delete(oid): raise HTTPException(404, "not found")
        return {"deleted": oid}

    # ---- built for you ----
    @r.get("/built")
    async def bfy(): return {"proposals": st.built.list(), "settings": st.built.settings()}
    @r.put("/built/settings")
    async def bfy_cfg(b: OnOff): return st.built.configure(b.enabled)
    @r.post("/built/scan")
    async def bfy_scan(): return await asyncio.to_thread(st.built.scan)
    @r.post("/built/{pid}/{action}")
    @guard
    async def bfy_act(pid: str, action: str):
        if action == "accept": return st.built.accept(pid)
        if action == "decline": return st.built.decline(pid)
        if action == "revert": return st.built.revert(pid)
        raise HTTPException(404, "unknown action")

    # ---- marketplace ----
    @r.get("/market/settings")
    async def m_cfg(): return st.market.settings()
    @r.put("/market/settings")
    @guard
    async def m_cfg_put(b: MarketCfg): return st.market.configure(**b.model_dump())
    @r.get("/market/catalog")
    @guard
    async def m_cat(refresh: bool = False): return await st.market.catalog(refresh=refresh)
    @r.post("/market/preview")
    @guard
    async def m_prev(b: MarketPreviewIn):
        if b.key: p = await st.market.preview_catalog(b.key)
        elif b.git: p = await st.market.preview_git(b.git)
        elif b.folder: p = await asyncio.to_thread(st.market.preview_folder, b.folder)
        else: raise ValueError("Give a catalog item, a Git address or a folder.")
        pid = uuid.uuid4().hex[:12]; st._previews[pid] = p
        if len(st._previews) > 20: st._previews.pop(next(iter(st._previews)))
        return {"preview_id": pid, "source": {k: v for k, v in p["source"].items() if k != "dir"},
                "items": [{k: v for k, v in i.items() if k not in ("_raw", "extra_skills")} for i in p["items"]]}
    @r.post("/market/install")
    @guard
    async def m_inst(b: MarketInstallIn):
        p = st._previews.pop(b.preview_id, None)
        if p is None: raise ValueError("That preview expired; preview it again.")
        return await st.market.install(p, b.keys, approved=b.approved)
    @r.get("/market/installs")
    async def m_installs(): return {"installs": st.market.installs()}
    @r.post("/market/installs/{iid}/uninstall")
    @guard
    async def m_uninst(iid: str): return await st.market.uninstall(iid)

    # ---- programmatic tool use (direct run from the app, same approvals) ----
    @r.post("/scripts/run")
    @guard
    async def s_run(b: ScriptIn):
        if not st.config()["scripts"]: raise ValueError("Scripts are switched off (Settings → Terminal → Scripts).")
        events: list = []
        return {"result": await st.scripts.run(b.code, events.append), "events": redact(events)}

    # ---- execution backends ----
    @r.get("/backends")
    async def be(): return st.backend_settings.value()
    @r.put("/backends")
    @guard
    async def be_put(b: BackendIn):
        v = st.backend_settings.update(**b.model_dump()); svc.audit.record(actor="user", decision="terminal_backend_changed", detail={"backend": v["backend"]}); return v
    @r.post("/backends/check")
    async def be_check(): return await st.backend_shell.check()

    # ---- subscriptions (Claude Code / Codex CLIs) ----
    @r.get("/subscriptions")
    async def subs():
        rows = await asyncio.gather(*(cliproviders.status(c) for c in cliproviders.CLIS))
        cfg = st.config()
        return {"clis": [{**x, "enabled": cfg[f"cli_{x['id']}"]} for x in rows], "share_personal": cfg["cli_share_personal"]}

    # ---- coding panes ----
    @r.get("/coding/agents")
    async def c_agents(): return {"agents": st.coding.agents(), "models": [e for e in st._endpoints()]}
    @r.get("/coding/panes")
    async def c_panes(): return {"panes": [p.public() for p in st.coding.panes.values()]}
    @r.post("/coding/panes", status_code=201)
    @guard
    async def c_open(b: PaneIn): return await st.coding.open(b.project, b.agent, b.model)
    @r.post("/coding/git-init")
    @guard
    async def c_init(b: FolderIn): return await st.coding.init_git(b.folder)
    @r.post("/coding/panes/{pid}/send")
    @guard
    async def c_send(pid: str, b: PromptIn): return await st.coding.send(pid, b.text)
    @r.get("/coding/panes/{pid}/log")
    @guard
    async def c_log(pid: str, since: int = 0): return st.coding.log(pid, since)
    @r.post("/coding/panes/{pid}/stop")
    @guard
    async def c_stop(pid: str): return st.coding.stop(pid)
    @r.delete("/coding/panes/{pid}")
    @guard
    async def c_close(pid: str, delete_branch: bool = False): return await st.coding.close(pid, delete_branch=delete_branch)
    @r.get("/coding/panes/{pid}/status")
    @guard
    async def c_status(pid: str): return await st.coding.status(pid)
    @r.get("/coding/panes/{pid}/diff")
    @guard
    async def c_diff(pid: str, path: str | None = None): return await st.coding.diff(pid, path)
    @r.get("/coding/panes/{pid}/file")
    @guard
    async def c_read(pid: str, path: str): return st.coding.read_file(pid, path)
    @r.put("/coding/panes/{pid}/file")
    @guard
    async def c_write(pid: str, b: FileIn): return st.coding.write_file(pid, b.path, b.content)
    @r.post("/coding/panes/{pid}/commit")
    @guard
    async def c_commit(pid: str, b: CommitIn): return await st.coding.commit(pid, b.message)
    @r.post("/coding/panes/{pid}/apply")
    @guard
    async def c_apply(pid: str, b: GateIn): return await st.coding.apply(pid, b.approval_id)
    @r.post("/coding/panes/{pid}/push")
    @guard
    async def c_push(pid: str, b: PushIn): return await st.coding.push(pid, b.approval_id, pull_request=b.pull_request, title=b.title, body=b.body)

    # ---- WhatsApp ----
    @r.get("/whatsapp")
    async def wa(): return await st.whatsapp.status()
    @r.put("/whatsapp/settings")
    @guard
    async def wa_cfg(b: WACfg):
        if b.allowed is not None: await st.whatsapp.set_allowed(b.allowed)
        st.whatsapp.configure(enabled=b.enabled, consented=b.consented, always_on=b.always_on)
        if b.enabled is False: await st.whatsapp.stop()
        elif b.enabled: await st.whatsapp.start()
        elif b.always_on: await st.whatsapp.start(reason="always")
        elif b.always_on is False and st.whatsapp.proc is not None: st.whatsapp._linger(st.whatsapp.SCAN_GRACE)
        return await st.whatsapp.status()
    @r.post("/whatsapp/install")
    @guard
    async def wa_install(b: ConsentIn):
        await st.whatsapp.install(consent=b.consent)
        if st.whatsapp.settings()["enabled"]: await st.whatsapp.start()          # switched on earlier: show the pairing code right away
        return await st.whatsapp.status()
    @r.post("/whatsapp/start")
    @guard
    async def wa_start(): return await st.whatsapp.start()
    @r.post("/whatsapp/stop")
    async def wa_stop(): await st.whatsapp.stop(); return await st.whatsapp.status()
    @r.post("/whatsapp/logout")
    async def wa_logout(): return await st.whatsapp.logout()

    return r
