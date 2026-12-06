"""JARVIS OS bridge: versioned local HTTP API (v1) consumed by the native Swift control plane."""
from __future__ import annotations
import argparse, asyncio, contextlib, functools, json, os, re, secrets, signal, threading, time
from pathlib import Path
from typing import AsyncIterator
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from .. import __version__, API_VERSION
from ..agents.registry import AgentRegistry, AgentDef, ModelAssignment, HierarchyError
from ..agents.runtime import AgentRuntime
from ..discovery.scanner import EndpointScanner
from ..inference.base import ChatMessage, ProviderError, collect as collect_stream
from ..inference.ollama import OllamaProvider
from ..inference.openai_compat import OpenAICompatProvider
from ..mcp.manager import MCPManager, ConfigError, normalize_name
from ..mcp.secrets import default_store as mcp_secrets_store
from ..mcp.client import MCPError
from ..chat.orchestrator import ChatServices, run_chat
from ..chat.budget import effective_window, fit_num_ctx, plan as plan_context
from ..chat.youtube import TranscriptError, fetch_transcript
from ..computer.agent import ComputerRunner, stream_options
from ..computer.broker import ComputerBroker
from ..computer.cua import CuaConnection
from ..computer.routing import RoutingBroker
from ..computer.intent import computer_intent
from ..profile import PROFILE_NAME_KEY, ProfileError, Profile, compile_block, estimate_tokens, MAX_BLOCK_CHARS, LIMITS as PROFILE_LIMITS, CHOICES as PROFILE_CHOICES, ProfileStore
from ..settings import SettingsStore
from ..files.extract import extract as extract_file, UnsupportedFile, ExtractionError, MAX_BYTES
from ..tools.websearch import DuckDuckGoSearch, SearchError
from ..tools.sandbox import ShellSandbox
from ..tools.shell import ShellRunner
from ..tools.files import FileCreator
from ..tools.apple import AppleApps
from ..routines.morning import MorningBrief
from ..memory.store import MemoryStore
from ..memory.semantic import SemanticSearch
from ..downloads.manager import DownloadManager, DownloadError
from ..routines.store import RoutineStore, RoutineError
from ..voice.engines import VoiceEngines, VoiceError
from ..routines.scheduler import RoutineScheduler, brief_prompt
from ..downloads.catalog import CATALOG as DOWNLOAD_CATALOG, recommend_vision
from ..files.scanned import pick_vision_model, scanned_pages, transcribe as transcribe_pages
from ..security.netguard import is_loopback_url
from ..obsidian.service import ObsidianService
from ..knowledge import ask as kn_ask
from ..knowledge.schedule import KnowledgeScheduler
from ..knowledge.service import KnowledgeError, KnowledgeService
from ..knowledge.triage import SCHEMA as KB_SCHEMA, stream_options as kb_stream_options
from ..obsidian.vault import VaultError, discover_vaults, validate_root
from ..security.audit import AuditLog
from ..security.netguard import NetPolicy, EndpointRejected
from ..security.policy import PolicyEngine
from ..security.redact import redact, redact_text
from ..workspace.integration import Workspace
from ..studio.integration import Studio
from ..orchestration.crew import CrewConfig, CrewEngine, CrewInput, CrewSession
from ..orchestration.governor import ProviderRuntime
from dataclasses import replace as dc_replace
from ..orchestration.resources import ModelRow, hardware_info, is_embedding, parse_params_b, read_system, warm_hardware, PREFERENCES

ALLOWED_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
MAX_REQUEST_BYTES = 100 * 1024 * 1024
CREW_CONTEXT = 16_384                  # context window for crew calls (see Services.crew_context_cap)


class AttachmentIn(BaseModel):
    name: str = Field(max_length=255); kind: str = Field(max_length=20)
    text: str | None = Field(default=None, max_length=700_000)
    image_b64: str | None = Field(default=None, max_length=8_000_000)
    page_images: list[str] = Field(default_factory=list, max_length=8)       # scanned PDF pages, for models that can see pictures
    note: str | None = Field(default=None, max_length=300)

class ChatMsg(BaseModel):
    role: str = Field(pattern="^(system|user|assistant|tool)$"); content: str = Field(max_length=200_000)
    attachments: list[AttachmentIn] = Field(default_factory=list, max_length=8)

class PageIn(BaseModel):
    """The active browser tab as the app read it. Every field is clamped again in chat/pagecontext.py; these limits just bound the request."""
    url: str = Field(default="", max_length=2048); title: str = Field(default="", max_length=300); tab_id: str | None = Field(default=None, max_length=64)
    status: str = "ready"; status_detail: str | None = Field(default=None, max_length=300)
    lang: str | None = Field(default=None, max_length=20); canonical: str | None = Field(default=None, max_length=2048)
    meta: dict[str, str] = Field(default_factory=dict); structured: list = Field(default_factory=list, max_length=12)
    prices: list[dict] = Field(default_factory=list, max_length=20); specs: list[dict] = Field(default_factory=list, max_length=80)
    headings: list[str] = Field(default_factory=list, max_length=60); tables: list = Field(default_factory=list, max_length=6)
    text: str = Field(default="", max_length=250_000); visible_text: str = Field(default="", max_length=8000)
    selection: str = Field(default="", max_length=8000); ocr_text: str = Field(default="", max_length=20_000)
    links: list[dict] = Field(default_factory=list, max_length=60); scroll: dict = Field(default_factory=dict)
    source: str = "dom"; notes: list[str] = Field(default_factory=list, max_length=10); captured_at: str | None = Field(default=None, max_length=40)

class ComputerOpt(BaseModel):
    mode: str = Field(pattern="^(browser|desktop|auto)$")      # the user switched computer use on for this message (auto: the assistant picks)

class ComputerResultReq(BaseModel):
    """What the app answers to a computer_request. Every field is optional and re-validated by computer/protocol.py."""
    ok: bool = True; error: str | None = Field(default=None, max_length=400); code: str | None = Field(default=None, max_length=30)
    note: str | None = Field(default=None, max_length=300)
    takeover: bool | None = None                                 # the person used the mouse or keyboard while the agent was working
    observation: dict | None = None; state: dict | None = None; element: dict | None = None

class ChatReq(BaseModel):
    endpoint: str; model: str; messages: list[ChatMsg] = Field(min_length=1, max_length=500)
    temperature: float | None = Field(default=None, ge=0, le=2)
    page: PageIn | None = None                    # the browser tab the user is looking at, when they want to ask about it
    computer: ComputerOpt | None = None
    specialist: str | None = Field(default=None, max_length=40)   # a specialist agent's own system prompt (studio)

class EndpointReq(BaseModel):
    url: str; hint: str = "user-configured"

class MemReq(BaseModel):
    content: str; category: str; project: str | None = None; agent_id: str | None = None
    sensitivity: str = "personal"; subject_key: str | None = None; confirmed: bool = False

class ProfileReq(BaseModel):
    """Every field optional: only what is sent changes. Lengths and choices are validated by ProfileStore."""
    call_me: str | None = None; name: str | None = None; pronouns: str | None = None; language: str | None = None
    time_zone: str | None = None; role: str | None = None; about: str | None = None
    directness: str | None = None; formality: str | None = None; length: str | None = None
    humor: str | None = None; emoji: str | None = None; feedback: str | None = None
    instructions: str | None = None; include: bool | None = None; onboarded: bool | None = None

class ResolveReq(BaseModel):
    approve: bool

class AgentReq(BaseModel):
    id: str; name: str; role: str; instructions: str; parent_id: str | None = None
    allowed_tools: list[str] = []

class AssignReq(BaseModel):
    policy: str = "fixed"; models: list[str] = []; profile: str = "balanced"; escalate_to: list[str] = []

class YouTubeReq(BaseModel):
    url: str = Field(max_length=2048)
    lang: str | None = Field(default=None, max_length=20, pattern=r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})?$")
    consent: bool = False                  # the user pressed "Get transcript": remember the one-time permission

class RunReq(BaseModel):
    prompt: str = Field(max_length=100_000)

class SettingsReq(BaseModel):
    web_search_mode: str | None = None
    web_search_consented: bool | None = None
    youtube_consented: bool | None = None
    web_search_max_results: int | None = Field(default=None, ge=1, le=10)
    memory_auto_inject: bool | None = None
    attachment_context_chars: int | None = Field(default=None, ge=2000, le=100_000)
    page_context_chars: int | None = Field(default=None, ge=2000, le=100_000)
    browser_enabled: bool | None = None
    shell_enabled: bool | None = None
    files_enabled: bool | None = None
    read_paths: bool | None = None
    obsidian_enabled: bool | None = None
    obsidian_vault_path: str | None = Field(default=None, max_length=1000)
    obsidian_auto_context: bool | None = None
    obsidian_store_memories: bool | None = None
    obsidian_allow_write: bool | None = None
    obsidian_context_chars: int | None = Field(default=None, ge=1500, le=40_000)
    obsidian_agent_folder: str | None = Field(default=None, max_length=40)
    computer_consented: bool | None = None
    computer_browser_enabled: bool | None = None
    computer_desktop_enabled: bool | None = None
    computer_auto_start: bool | None = None
    computer_approval: str | None = Field(default=None, pattern="^(risky|every)$")
    computer_max_steps: int | None = Field(default=None, ge=5, le=120)
    computer_browser_profile: str | None = Field(default=None, pattern="^(private|mine)$")
    computer_screenshot_dim: int | None = Field(default=None, ge=640, le=2048)
    computer_marks: bool | None = None
    mcp_tool_mode: str | None = Field(default=None, pattern="^(auto|native|text)$")
    mcp_tool_budget_chars: int | None = Field(default=None, ge=800, le=30_000)
    mcp_max_calls: int | None = Field(default=None, ge=1, le=20)
    mcp_max_retries: int | None = Field(default=None, ge=0, le=6)
    mcp_result_chars: int | None = Field(default=None, ge=500, le=60_000)
    mcp_trace_to_file: bool | None = None
    computer_num_ctx: int | None = Field(default=None, ge=2048, le=65_536)
    computer_prompt_chars: int | None = Field(default=None, ge=2000, le=40_000)
    computer_desktop_backend: str | None = Field(default=None, pattern="^(builtin|cua)$")
    computer_cua_command: str | None = Field(default=None, max_length=500)
    computer_display: str | None = Field(default=None, pattern="^(main|cursor|[1-9])$")
    knowledge_enabled: bool | None = None
    knowledge_consented: bool | None = None
    knowledge_path: str | None = Field(default=None, max_length=1000)
    knowledge_imessage: bool | None = None
    knowledge_imessage_chats: list[str] | None = Field(default=None, max_length=2000)
    knowledge_whatsapp: bool | None = None
    knowledge_whatsapp_chats: list[str] | None = Field(default=None, max_length=2000)
    knowledge_notes: bool | None = None
    knowledge_photos: bool | None = None
    knowledge_photos_days: int | None = None
    knowledge_schedule: str | None = Field(default=None, pattern="^(off|nightly|interval)$")
    knowledge_schedule_hour: int | None = Field(default=None, ge=0, le=23)
    knowledge_schedule_interval_hours: int | None = Field(default=None, ge=1, le=168)
    knowledge_schedule_ac_only: bool | None = None
    knowledge_schedule_min_free_mb: int | None = Field(default=None, ge=256, le=65_536)
    knowledge_imessage_days: int | None = Field(default=None, ge=1, le=3650)
    knowledge_folders: list[str] | None = Field(default=None, max_length=20)
    knowledge_model: str | None = Field(default=None, max_length=300)
    knowledge_num_ctx: int | None = Field(default=None, ge=2048, le=131_072)
    knowledge_window_bytes: int | None = Field(default=None, ge=1000, le=40_000)
    knowledge_portrait: bool | None = None
    knowledge_auto_context: bool | None = None
    knowledge_context_chars: int | None = Field(default=None, ge=800, le=20_000)
    knowledge_max_items_per_run: int | None = Field(default=None, ge=1, le=5000)
    semantic_search: str | None = Field(default=None, pattern="^(off|auto)$")
    ocr_mode: str | None = Field(default=None, pattern="^(off|auto)$")
    voice_stt: str | None = Field(default=None, pattern="^(auto|whisper|parakeet|apple)$")
    voice_tts: str | None = Field(default=None, pattern="^(auto|kokoro|piper|apple)$")
    assistant_name: str | None = Field(default=None, max_length=60)
    voice_kokoro_voice: str | None = Field(default=None, pattern="^[a-z]{2}_[a-z]{2,20}$")
    voice_kokoro_list: list[str] | None = Field(default=None, max_length=60)
    voice_speed: float | None = Field(default=None, ge=0.7, le=1.4)
    voice_whisper_model: str | None = Field(default=None, pattern="^(base\\.en|small\\.en|medium\\.en|large-v3-turbo|large-v3)$")
    voice_speak_replies: bool | None = None
    context_max_tokens: int | None = Field(default=None, ge=2048, le=262_144)
    chat_thinking: bool | None = None
    ocr_model: str | None = Field(default=None, max_length=300)
    ocr_max_pages: int | None = Field(default=None, ge=1, le=100)
    embedding_model: str | None = Field(default=None, max_length=300)

class KnowledgeRunReq(BaseModel):
    mode: str = Field(default="auto", pattern="^(auto|initial|iterative)$")
    max_items: int | None = Field(default=None, ge=1, le=5000)

class KnowledgeResetReq(BaseModel):
    delete_files: bool = False

class KnowledgeAskReq(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    limit: int = Field(default=6, ge=1, le=12)

class ObsConnectReq(BaseModel):
    path: str = Field(max_length=1000)

class ObsReindexReq(BaseModel):
    force: bool = False

class ObsNoteReq(BaseModel):
    title: str = Field(min_length=1, max_length=120); body: str = Field(min_length=1, max_length=200_000)
    tags: list[str] = Field(default_factory=list, max_length=10)

class CrewInputIn(BaseModel):
    name: str = Field(max_length=255); kind: str = Field(default="text", max_length=20)
    text: str = Field(default="", max_length=700_000)
    images_b64: list[str] = Field(default_factory=list, max_length=40)       # page renders for scanned PDFs / photos (app-side, PDFKit)
    worker_model: str | None = Field(default=None, max_length=300)           # force a model for this input; None = automatic
    note: str | None = Field(default=None, max_length=300)
    chars: int = Field(default=0, ge=0, le=50_000_000)                         # preview only: how long the file is (the text itself is not sent)
    pages: int = Field(default=0, ge=0, le=100_000)

class CrewReq(BaseModel):
    task: str = Field(max_length=20_000); boss: str = Field(max_length=300)
    worker_model: str | None = Field(default=None, max_length=300)
    worker_models: list[str] = Field(default_factory=list, max_length=8)      # the models switched on: work is spread over ALL of them
    inputs: list[CrewInputIn] = Field(default_factory=list, max_length=12)
    preference: str = Field(default="auto", pattern="^(auto|parallel|boss_and_one|one_at_a_time|boss_sleeps)$")
    max_workers: int = Field(default=4, ge=1, le=6)
    ui_browser: bool = False                                                  # the app can open pages in each agent's own browser panel
    review: bool = True                                                       # the boss reviews finished reports before the final answer
    quick: bool = True                                                        # a short job: the boss may answer it alone instead of starting workers
    context_tokens: int | None = Field(default=None, ge=2048, le=131_072)      # the window every crew call uses (default: CREW_CONTEXT, never above Settings)

class CrewMessageReq(BaseModel):
    text: str = Field(min_length=1, max_length=8000)

class CrewShellReq(BaseModel):
    command: str = Field(min_length=1, max_length=2000)

class CrewAnswerReq(BaseModel):
    id: str = Field(max_length=40); text: str = Field(max_length=20_000)

class CrewPageReq(BaseModel):
    agent: str = Field(max_length=20); page: PageIn

class CrewBrowseResultReq(BaseModel):
    id: str = Field(max_length=40); ok: bool; page: PageIn | None = None; error: str | None = Field(default=None, max_length=300)

class SearchTestReq(BaseModel):
    query: str = Field(default="DuckDuckGo", max_length=200)

class McpImportReq(BaseModel):
    text: str = Field(max_length=200_000)
    name: str | None = None
    overwrite: bool = False

class McpSaveReq(BaseModel):
    config: dict | None = None
    text: str | None = Field(default=None, max_length=100_000)     # raw JSON text from the editor (preserves key names exactly)

class TrustReq(BaseModel):
    trusted: bool

class McpPreviewReq(BaseModel):
    query: str = Field(max_length=2000)
    mode: str = Field(default="text", pattern="^(text|native)$")
    budget: int | None = Field(default=None, ge=800, le=30_000)


class RoutineScheduleIn(BaseModel):
    type: str = Field(default="daily", pattern="^(once|daily|weekdays|weekly|interval)$")
    at: str = Field(default="08:00", max_length=5); date: str = Field(default="", max_length=10)
    days: list[int] = Field(default_factory=list, max_length=7); every_minutes: int = Field(default=60, ge=5, le=10080)

class RoutineReq(BaseModel):
    kind: str = Field(pattern="^(reminder|brief|agent|morning)$"); title: str = Field(min_length=1, max_length=120)
    agent_id: str = Field(default="", max_length=40); deliver: list[str] = Field(default_factory=list, max_length=3)
    message: str = Field(default="", max_length=2000); schedule: RoutineScheduleIn = Field(default_factory=RoutineScheduleIn)
    place: str = Field(default="", max_length=120); sections: list[str] = Field(default_factory=list, max_length=4)
    mail_focus: list[str] | None = Field(default=None, max_length=40); mail_skip: list[str] | None = Field(default=None, max_length=40)
    apple_mail: bool = False; ai_summary: bool = True
    enabled: bool = True; ac_only: bool = False; min_free_mb: int = Field(default=2000, ge=256, le=65536); model: str = Field(default="", max_length=300)


class AgendaEventIn(BaseModel):
    title: str = Field(default="", max_length=300); start: str = Field(default="", max_length=20); end: str = Field(default="", max_length=20)
    all_day: bool = False; location: str = Field(default="", max_length=300); calendar: str = Field(default="", max_length=120)


class AgendaReminderIn(BaseModel):
    title: str = Field(default="", max_length=300); due: str | None = Field(default=None, max_length=20); list: str = Field(default="", max_length=120)


class AgendaReq(BaseModel):
    day: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    events: list[AgendaEventIn] | None = Field(default=None, max_length=60); reminders: list[AgendaReminderIn] | None = Field(default=None, max_length=60)


class SpeakReq(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    voice: str | None = Field(default=None, pattern="^[a-z]{2}_[a-z]{2,20}$")     # a Kokoro voice to try (Settings → Voice preview)


class DownloadStartReq(BaseModel):
    consent: bool = False                  # true only after the user clicked "Download" in the app's consent sheet


class Services:
    def __init__(self, state_dir: Path, *, offline: bool = False, scanner: EndpointScanner | None = None,
                 search: DuckDuckGoSearch | None = None, mcp_http_transport=None, workspace: Path | None = None,
                 sandbox: ShellSandbox | None = None):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.state_dir, self.offline = state_dir, offline
        self._tool_caps: dict = {}
        self.net = NetPolicy(offline_mode=offline)
        self.audit = AuditLog(state_dir / "audit.db")
        self.policy = PolicyEngine(self.audit)
        self.memory = MemoryStore(state_dir / "memory.db")
        self.registry = AgentRegistry(state_dir / "agents.db")
        self.settings = SettingsStore(state_dir / "settings.json")
        self.profile = ProfileStore(state_dir / "profile.json")
        self.scanner = scanner or EndpointScanner(policy=self.net)
        self.search = search or DuckDuckGoSearch(offline=offline)
        self.mcp = MCPManager(state_dir / "mcp", self.policy, state_file=state_dir / "mcp_state.json", secrets=mcp_secrets_store(state_dir),
                              net_policy=self.net, http_transport=mcp_http_transport)
        self.providers: dict = {}
        self.workspace = Workspace(self, state_dir, offline=offline)            # Odysseus features: cloud models, ...
        self.runtime = AgentRuntime(self.registry, self.policy, self._resolve, self._stream)
        self.sandbox = sandbox or ShellSandbox(workspace or state_dir / "workspace")
        self.shell = ShellRunner(self.sandbox, self.policy, self.audit)
        self.files = FileCreator(self.sandbox.workspace, self.policy)
        self.obsidian = ObsidianService(self.settings, state_dir, self.memory, audit=lambda **kw: self.audit.record(**kw))
        self.knowledge = KnowledgeService(self.settings, state_dir, audit=lambda **kw: self.audit.record(**kw))
        self._knowledge_task = None
        self.knowledge_scheduler = KnowledgeScheduler(self.knowledge, self.knowledge_generate)
        self.downloads = DownloadManager(state_dir / "models", DOWNLOAD_CATALOG, offline=offline, audit=lambda **kw: self.audit.record(**kw),
                                         ollama_url=self.local_ollama_url)
        self.knowledge.describe_provider = self.knowledge_describe          # photos in Knowledge: described by the knowledge model when it can see
        self.knowledge.ocr_provider = self.knowledge_ocr                    # scanned PDFs in knowledge folders: read by a local vision model
        self.routine_store = RoutineStore(state_dir / "routines.db")
        self.voice = VoiceEngines(state_dir / "models", self.settings)              # speech programs run from the consent-gated models folder
        self.routines = RoutineScheduler(self.routine_store, brief_writer=self.write_brief, audit=lambda **kw: self.audit.record(**kw))
        self.semantic = SemanticSearch(self.settings, self.embedding_candidates, self.memory, lambda: [self.knowledge.index, self.obsidian.index], policy=self.net)
        self.knowledge.embedder_provider = lambda: self.semantic.embedder           # Knowledge topics: fold small topics by meaning
        self.computer_broker = ComputerBroker()                              # the macOS app answers through this one (POST /computer/requests/{id}/result)
        self.cua = CuaConnection(lambda: self.settings.value.computer_cua_command)       # the optional Cua Driver: only started when the desktop backend is "cua"
        self.computer_router = RoutingBroker(self.computer_broker, self.cua, self.settings)
        self.computer = ComputerRunner(self.settings, self.policy, self.audit, self.computer_router, offline=offline)
        self.chat = ChatServices(self.memory, self.settings, self.search, self.mcp, self.shell, self.files, obsidian=self.obsidian, profile=self.profile, computer=self.computer, knowledge=self.knowledge,
                                 apple=AppleApps(self.policy))
        self.studio = Studio(self, state_dir, offline=offline)                  # Hermes / Dodaios features: system prompt, agents, WhatsApp, ...
        self.routines.agent_runner, self.routines.deliver = self.studio.run_agent_routine, self.deliver_routine
        self.morning = MorningBrief(mailbox=lambda: getattr(self.workspace, "mail", None), mcp=self.mcp, audit=lambda **kw: self.audit.record(**kw))
        self.routines.morning_writer = self.morning.write
        self.morning.summarizer = self.summarize_brief_mail
        self.crews: dict = {}                       # crew id -> CrewSession (one running at a time: crews share the machine's memory; the last finished one is kept for follow-up chats)
        self._agent_shells: dict = {}               # (crew id, agent id) -> ShellRunner with that agent's own private workspace
        warm_hardware()                             # read CPU/GPU facts in the background so the first memory reading is not slow

    async def startup(self):
        """Reconnect servers the user already approved (best effort; failures are visible in their status)."""
        try:                                                                  # credentials still written in server files move to the Keychain (backup first)
            rep = await asyncio.to_thread(self.mcp.migrate_secrets)
            if rep["files"]: self.audit.record(actor="system", decision="mcp_secrets_migrated", detail={"files": rep["files"], "secrets": rep["moved"]})
        except Exception: pass
        await self.mcp.start_on_demand()                                     # servers start when a tool is called; only "keep_running" ones (or unknown tool lists) start now
        self.knowledge_scheduler.start()                                     # decides every minute; never starts a first analysis, never overrides a pause
        self.semantic.start()                                                # embeds new memories/notes in the background (only when switched on)
        self.routines.start()                                                # reminders and the daily brief (never acts; only notifies)
        self.mcp.start_supervisor()                                          # keeps "keep_running" servers up (and reads unknown tool lists): retries with growing pauses
        await self.workspace.startup()                                       # Odysseus features that run in the background (remote access, when on)
        await self.studio.startup()                                          # WhatsApp (when on), built-for-you scans, the learned profile

    async def tool_support(self, prov, endpoint: str, model: str) -> bool | None:
        """Whether the model can do native function calling: True/False when the engine says, None when it cannot tell. Cached for ten minutes."""
        key = (endpoint, model); hit = self._tool_caps.get(key)
        if hit and time.monotonic() - hit[0] < 600: return hit[1]
        probe = getattr(prov, "model_capabilities", None)
        try: val = (await probe(model)).tools if probe else None
        except Exception: val = None
        self._tool_caps[key] = (time.monotonic(), val)
        return val

    # ---- scanned pages: a vision model on this Mac reads pages that have no selectable text ----
    async def vision_model(self) -> str | None:
        cfg = self.settings.value
        if cfg.ocr_mode == "off": return None
        rows = await self.model_rows()                                       # local engines only
        return pick_vision_model(list(rows.values()), cfg.ocr_model)

    def vision_ask(self, ref: str):
        key, _, model = ref.partition("|"); prov = self.provider_for(key)
        if not getattr(prov, "local", False): raise HTTPException(409, "Scanned pages are only read by a model on this Mac.")
        async def ask(prompt: str, image_b64: str) -> str:
            msgs = [ChatMessage("user", prompt, images_b64=(image_b64,))]
            text, _ = await asyncio.wait_for(collect_stream(prov.chat_stream(model, msgs, temperature=0, num_predict=2000, max_tokens=2000,
                                                                             keep_alive="10m", think=False)), 240)
            return text
        return ask

    async def knowledge_describe(self):
        """For the knowledge runner: the knowledge model's (prompt, image) -> text when it can see pictures, else None (Apple's labels are used)."""
        ref = self.settings.value.knowledge_model
        row = (await self.model_rows()).get(ref) if ref else None
        return self.vision_ask(ref) if row is not None and row.vision is True else None

    async def knowledge_ocr(self):
        """For the knowledge runner: an async (pages) -> text reader when the knowledge model itself can see pictures, else None
        (scanned pages are then skipped quietly; there is no separate vision model)."""
        if self.settings.value.ocr_mode == "off": return None
        ref = self.settings.value.knowledge_model
        row = (await self.model_rows()).get(ref) if ref else None
        if row is None or row.vision is not True: return None
        ask = self.vision_ask(ref)
        async def read(pages: list) -> str: return (await transcribe_pages(pages, ask))[0]
        return read

    # ---- the daily brief: a LOCAL model summarises memories and recent knowledge notes ----
    async def deliver_routine(self, routine, title: str, body: str):
        """Where a routine's result goes besides the Mac notification: WhatsApp (Studio) and/or email to the user's own address."""
        await self.studio.deliver(routine, title, body)
        if "email" in (routine.deliver or []):
            async def send():
                try: await self.morning.email(routine, title, body)
                except Exception as e:
                    why = str(getattr(e, "message", None) or e)[:300]
                    self.audit.record(actor="system", decision="routine_delivered", detail={"routine": routine.id, "channel": "email", "ok": False})
                    self.routine_store.notify(routine, f"{routine.title}: email not sent", why, "reminder")
            t = asyncio.get_running_loop().create_task(send())          # retries can take minutes; the brief itself is already saved
            self._email_tasks = getattr(self, "_email_tasks", set()); self._email_tasks.add(t); t.add_done_callback(self._email_tasks.discard)

    async def summarize_brief_mail(self, routine, prompt: str) -> str:
        """The morning brief's mail summary, by a model on this Mac. No time limit; a model that wasn't already in memory is
        loaded only for this and let go as soon as the answer is written (keep_alive 0). Skipped when memory is short."""
        rows = await self.model_rows()                                       # local engines only
        ref = routine.model or self.settings.value.knowledge_model
        if ref not in rows:
            from ..orchestration.resources import pick_worker
            w = pick_worker(list(rows.values())); ref = w.ref if w else None
        if not ref: raise RuntimeError("no local model is available")
        key, _, model = ref.partition("|"); prov = self.provider_for(key)
        if not getattr(prov, "local", False): raise RuntimeError("the brief only uses a model on this Mac")
        loaded = {}
        try: loaded = await prov.loaded_models() if hasattr(prov, "loaded_models") else {}
        except Exception: pass
        warm = model in loaded
        if not warm:
            from ..orchestration.resources import read_system
            try: sm = await asyncio.to_thread(read_system)
            except Exception: sm = None
            if sm is not None and sm.available < routine.min_free_mb * 1024 * 1024: raise RuntimeError("not enough free memory to load the model")
        keep = "5m" if warm else 0                                         # a model the user already had loaded stays as it was
        text, _ = await collect_stream(prov.chat_stream(model, [ChatMessage("user", prompt)], num_predict=500, max_tokens=500, think=False, keep_alive=keep))
        return redact_text(text)

    async def write_brief(self, routine) -> str:
        rows = await self.model_rows()                                       # local engines only
        ref = routine.model or self.settings.value.knowledge_model
        if ref not in rows:
            from ..orchestration.resources import pick_worker
            w = pick_worker(list(rows.values())); ref = w.ref if w else None
        if not ref: raise RuntimeError("no local model is available for the daily brief")
        mems = [m.content for m in self.memory.list(limit=60) if m.status in ("confirmed", "inferred") and m.sensitivity != "sensitive"][:25]
        notes = []
        try:
            for n in self.knowledge.index.recent(8):
                if n["rel"] == "README.md": continue
                try: notes.append((n["title"], self.knowledge.read_note(n["rel"], max_chars=600)["body"]))
                except Exception: continue
        except Exception: pass
        key, _, model = ref.partition("|"); prov = self.provider_for(key)
        if not getattr(prov, "local", False): raise RuntimeError("the daily brief only uses a model on this Mac")
        prompt = brief_prompt(routine, mems, notes, time.time())
        text, _ = await asyncio.wait_for(collect_stream(prov.chat_stream(model, [ChatMessage("user", prompt)], num_predict=600, max_tokens=600, think=False, keep_alive="5m")), 300)
        return redact_text(text)

    def local_ollama_url(self) -> str | None:
        """The first validated Ollama on this Mac (downloads of Ollama models go through it), or None."""
        for e in self.scanner.endpoints():
            if e.usable and e.kind == "ollama" and is_loopback_url(e.base_url): return e.base_url
        return None

    async def embedding_candidates(self) -> list:
        """Every installed model on every usable endpoint, as plain rows for semantic search to choose an embedding model from."""
        rows = []
        for e in self.scanner.endpoints():
            if not e.usable: continue
            try: models = await self.provider_for(e.key).list_models()
            except Exception: continue
            for m in models:
                rows.append({"ref": f"{e.key}|{m.id}", "id": m.id, "size": m.size_bytes, "embeddings": m.capabilities.embeddings,
                             "kind": e.kind, "base_url": e.base_url, "key": e.key})
        return rows

    def remember_context(self, endpoint: str, model: str, ctx: int | None) -> None:
        """Model listings already carry each model's context length: keep it, so a chat never needs an extra probe."""
        if ctx: self._tool_caps[("ctx", endpoint, model)] = (time.monotonic(), ctx)

    async def model_context(self, prov, endpoint: str, model: str, *, probe: bool = False) -> int | None:
        """The model's context length (tokens) from the last model listing (or, with probe=True, one /api/show), cached for ten minutes.
        None when unknown (most OpenAI-compatible servers say nothing)."""
        key = ("ctx", endpoint, model); hit = self._tool_caps.get(key)
        if hit and (time.monotonic() - hit[0] < 600 or not probe): return hit[1]
        if not probe: return None
        probe = getattr(prov, "model_context", None)
        try: val = await probe(model) if probe else None
        except Exception: val = None
        self._tool_caps[key] = (time.monotonic(), val)
        return val

    def provider_for(self, key: str):
        if self.workspace.is_cloud(key): return self.workspace.provider(key)      # hosted model the user connected with an API key
        if key.startswith("cli:"): return self.studio.provider(key)              # the user's own Claude / ChatGPT subscription through its CLI
        ep = next((e for e in self.scanner.endpoints() if e.key == key), None)
        if ep is None or not ep.usable:
            raise HTTPException(404, f"endpoint {key!r} is unknown or not validated")
        p = self.providers.get(key)
        if p is None:
            p = OllamaProvider(ep.base_url, provider_id=key, policy=self.net) if ep.kind == "ollama" else \
                OpenAICompatProvider(ep.base_url, provider_id=key, policy=self.net)
            self.providers[key] = p
        return p

    def _resolve(self, agent, assignment):
        return list(assignment.models)            # "endpointkey|model" refs, validated at run time

    async def _stream(self, ref: str, msgs: list):
        key, _, model = ref.partition("|")
        async for c in self.provider_for(key).chat_stream(model, msgs):
            yield c

    # ---- crew (boss + workers) ----
    async def model_rows(self) -> dict:
        """Every local chat model as a ModelRow keyed by 'endpoint|model' (remote providers are never used by a crew)."""
        rows: dict = {}
        for e in self.scanner.endpoints():
            if not e.usable: continue
            try:
                prov = self.provider_for(e.key)
                if not prov.local: continue
                models = await prov.list_models()
            except Exception: continue
            for m in models:
                ref = f"{e.key}|{m.id}"
                self.remember_context(e.key, m.id, m.context_length)
                rows[ref] = ModelRow(ref, m.id, m.size_bytes, parse_params_b(m.parameter_size, m.id, m.size_bytes), m.capabilities.vision,
                                     m.capabilities.chat is not False and not is_embedding(m.id), bool(getattr(prov, "can_manage_memory", False)), m.context_length)
        return rows

    def agent_shell(self, crew: str, agent: str) -> ShellRunner:
        """Each agent gets its OWN terminal: the same allow-list, approval rules and OS sandbox, but a private workspace folder
        (workspace/agents/<crew>/<agent>), so one agent's files never mix with another's."""
        key = (crew, agent)
        runner = self._agent_shells.get(key)
        if runner is None:
            main = self.shell.sandbox
            box = ShellSandbox(main.workspace / "agents" / crew / agent, backend=main.backend, node=main.node, timeout=main.timeout)
            runner = ShellRunner(box, self.policy, self.audit)
            if len(self._agent_shells) > 60: self._agent_shells.pop(next(iter(self._agent_shells)))
            self._agent_shells[key] = runner
        return runner

    def agent_chat_services(self, crew: str | None, agent: str | None) -> ChatServices:
        """The chat services a crew worker gets: its own terminal, and NEVER computer control (a document it reads must not be able to drive your Mac)."""
        chat = dc_replace(self.chat, shell=self.agent_shell(crew, agent)) if (agent and crew and self.chat.shell is not None) else self.chat
        return dc_replace(chat, computer=None)

    def model_runtime(self) -> ProviderRuntime:
        return ProviderRuntime(lambda: [(e.key, self.providers[e.key]) for e in self.scanner.endpoints() if e.usable and e.key in self.providers])

    def crew_context_cap(self, asked: int | None = None) -> int:
        """The context window every crew call uses. Small on purpose: a 131k window on a 16 GB Mac makes each model load slowly and
        eat memory, and a crew splits work so no single call needs much. Never more than Settings allows."""
        return max(2048, min(int(asked or CREW_CONTEXT), int(self.settings.value.context_max_tokens)))

    async def crew_engine(self, context_tokens: int | None = None) -> CrewEngine:
        rows = await self.model_rows()
        cap = self.crew_context_cap(context_tokens)
        def window_for(ref: str, prov) -> tuple:
            return effective_window(rows[ref].context_length if ref in rows else None, cap, engine_sets_window=isinstance(prov, OllamaProvider))
        async def llm(ref: str, msgs: list, json: bool = False) -> str:
            key, _, model = ref.partition("|"); prov = self.provider_for(key)
            _w, num_ctx = window_for(ref, prov)
            opts = {"think": False, **({"num_ctx": num_ctx} if num_ctx else {}), **({"format": "json"} if json else {})}     # same window as the workers: no model reload between steps
            text, _last = await asyncio.wait_for(collect_stream(prov.chat_stream(model, msgs, **opts)), 900)
            return text
        async def agent_chat(ref: str, msgs: list, page: dict | None = None, agent: str | None = None, crew: str | None = None):
            key, _, model = ref.partition("|"); prov = self.provider_for(key)
            window, num_ctx = window_for(ref, prov)
            extra = {"think": False, **({"num_ctx": num_ctx} if num_ctx else {})}      # no hidden reasoning: a small model would spend minutes on it per step
            def stream(m, messages, **kw): return prov.chat_stream(m, messages, **{**extra, **kw})
            chat = self.agent_chat_services(crew, agent)
            async for ev in run_chat(stream, model, list(msgs), chat, supports_vision=rows[ref].vision if ref in rows else None, page=page, context_window=window):
                yield redact(ev)
        return CrewEngine(llm=llm, agent_chat=agent_chat, models=rows, runtime=self.model_runtime(), sysmem=read_system)

    async def knowledge_generate(self):
        """The model call for knowledge mapping. LOCAL providers only: the raw text of messages and files is never sent to a hosted model."""
        cfg = self.settings.value
        if not cfg.knowledge_model: raise HTTPException(409, "Choose a local model for the knowledge base first (Knowledge → Personal → Setup).")
        key, _, model = cfg.knowledge_model.partition("|")
        try: prov = self.provider_for(key)
        except Exception: raise HTTPException(409, "The model chosen for the knowledge base is not available. Choose another in Knowledge → Personal → Setup.")
        if not getattr(prov, "local", False):
            raise HTTPException(409, "The knowledge base only uses models running on this Mac. Choose a local model (Ollama or LM Studio on this machine).")
        opts = kb_stream_options(cfg.knowledge_num_ctx)
        text_opts = {k: v for k, v in opts.items() if k != "format"} | {"num_predict": 500, "max_tokens": 500}
        async def generate(prompt: str, json: bool = True) -> str:
            text, _last = await asyncio.wait_for(collect_stream(prov.chat_stream(model, [ChatMessage("user", prompt)], **(opts if json else text_opts))), 300)
            return text
        return generate

    async def close(self):
        await self.knowledge_scheduler.stop()
        await self.routines.stop()
        await self.semantic.stop()
        self.knowledge.close()
        for p in self.providers.values(): await p.aclose()
        await self.workspace.close()
        await self.studio.close()
        await self.mcp.close()
        await self.cua.close()                                               # stops the Cua Driver process if it was ever started


def create_app(state_dir: str | Path, token: str, *, offline: bool = False, services: Services | None = None) -> FastAPI:
    svc = services or Services(Path(state_dir), offline=offline)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        asyncio.create_task(svc.startup())
        yield
        await svc.close()

    app = FastAPI(title="JARVIS OS bridge", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.svc = svc

    @app.middleware("http")
    async def guard(request: Request, call_next):
        host = (request.headers.get("host") or "").rsplit(":", 1)[0] if not (request.headers.get("host") or "").startswith("[") \
            else (request.headers.get("host") or "").split("]")[0] + "]"
        if host not in ALLOWED_HOSTS:                                          # DNS-rebinding defence
            return JSONResponse({"error": "bad host"}, 421)
        if "origin" in request.headers:                                        # we are not a browser API
            return JSONResponse({"error": "browser origins are not permitted"}, 403)
        if not secrets.compare_digest((request.headers.get("authorization") or "").encode(), f"Bearer {token}".encode()):
            return JSONResponse({"error": "unauthorized"}, 401)
        try: declared = int(request.headers.get("content-length", "0"))
        except ValueError: declared = 0
        if declared > MAX_REQUEST_BYTES:                                       # bounded memory: one oversized body cannot exhaust the bridge
            return JSONResponse({"error": "request too large"}, 413)
        return await call_next(request)

    @app.exception_handler(Exception)
    async def boom(request: Request, exc: Exception):                          # never leak secrets in errors
        return JSONResponse({"error": "internal_error", "detail": redact_text(f"{type(exc).__name__}: {exc}")}, 500)

    v = f"/{API_VERSION}"

    def _pdf_ready() -> bool:
        try:
            import importlib; importlib.invalidate_caches(); importlib.import_module("pypdf"); return True
        except Exception: return False

    svc.workspace.install(app)                                              # /v1/cloud ... (Odysseus features)
    svc.studio.install(app)                                                 # /v1/studio ... (Hermes / Dodaios features)

    @app.get(v + "/health")
    async def health():
        import sys
        return {"ok": True, "bridge_version": __version__, "api_version": API_VERSION, "offline_mode": svc.offline,
                "memory_schema": svc.memory.schema_version, "python": sys.executable, "pdf_support": _pdf_ready()}

    # ---- providers & models ----
    @app.get(v + "/providers")
    async def providers():
        return [{"key": e.key, "base_url": e.base_url, "kind": e.kind, "status": e.status, "owner": e.owner, "hint": e.hint,
                 "version": e.version, "models": e.models, "latency_ms": e.latency_ms, "last_seen": e.last_seen,
                 "last_error": e.last_error, "failures": e.failures} for e in svc.scanner.endpoints()]

    @app.post(v + "/providers/scan")
    async def scan():
        ev = await svc.scanner.scan_once(manual=True)
        return {"events": [e.__dict__ for e in ev], "log_tail": svc.scanner.log[-20:]}

    @app.post(v + "/providers/endpoints")
    async def add_endpoint(r: EndpointReq):
        try: ep = svc.scanner.add_user_endpoint(r.url, r.hint)
        except EndpointRejected as e: raise HTTPException(422, str(e))
        await svc.scanner.scan_once(manual=True); return {"key": ep.key, "status": ep.status}

    @app.delete(v + "/providers/endpoints/{key}")
    async def rm_endpoint(key: str):
        if not svc.scanner.remove(key): raise HTTPException(404, "unknown endpoint")
        p = svc.providers.pop(key, None)
        if p: await p.aclose()
        return {"removed": key}

    @app.get(v + "/models")
    async def models():
        out = []
        for e in svc.scanner.endpoints():
            if not e.usable: continue
            try: ms = await svc.provider_for(e.key).list_models()
            except ProviderError as ex: out.append({"endpoint": e.key, "error": ex.as_dict()}); continue
            for m in ms: svc.remember_context(e.key, m.id, m.context_length)
            out += [{"endpoint": e.key, "id": m.id, "size_bytes": m.size_bytes, "family": m.family, "quantization": m.quantization,
                     "context_length": m.context_length, "capabilities": m.capabilities.__dict__, "local": m.local} for m in ms]
        return out + await svc.workspace.model_rows() + await svc.studio.model_rows()

    @app.post(v + "/chat")
    async def chat(r: ChatReq):
        prov = svc.provider_for(r.endpoint)
        if not prov.local and svc.offline: raise HTTPException(409, "offline mode is on; remote providers are disabled")
        if not prov.local and not svc.workspace.is_cloud(r.endpoint) and not svc.studio.is_cli(r.endpoint): raise HTTPException(409, "remote provider requires explicit per-request approval")
        chat_svc = svc.workspace.chat_services_for(r.endpoint, svc.chat)   # hosted models: no computer, knowledge base or vault; memory only if shared
        chat_svc = svc.studio.chat_services(r.endpoint, r.specialist, chat_svc)   # system prompt, context files, learned profile, terminal backend
        msgs = [ChatMessage(m.role, m.content, attachments=tuple(a.model_dump() for a in m.attachments)) for m in r.messages]
        supports_vision = None
        last_user = next((m.content for m in reversed(r.messages) if m.role == "user"), "")
        cu = svc.computer; cfg_ = svc.settings.value
        wants_cu = bool(r.computer) or bool(cfg_.computer_auto_start and computer_intent(last_user, desktop_ok=cu.available("desktop"), browser_ok=cu.available("browser")))
        if any(a.image_b64 or a.page_images for m in r.messages for a in m.attachments) or wants_cu:
            try:
                info = next((x for x in await prov.list_models() if x.id == r.model), None)
                supports_vision = info.capabilities.vision if info else None
            except ProviderError: supports_vision = None
        opts = {"temperature": r.temperature} if r.temperature is not None else {}
        ctx_len = await svc.model_context(prov, r.endpoint, r.model)
        window, num_ctx = effective_window(ctx_len, cfg_.context_max_tokens, engine_sets_window=isinstance(prov, OllamaProvider))
        is_ollama = isinstance(prov, OllamaProvider)
        if is_ollama and not cfg_.chat_thinking: opts["think"] = False         # hidden reasoning off unless asked for (Settings): 2-3x faster replies
        sized = [0]                                                            # the window actually asked for; only ever grows within this reply
        supports_tools = None
        svc.mcp.trace.set_file(svc.state_dir / "mcp_trace.jsonl" if cfg_.mcp_trace_to_file else None)
        if cfg_.mcp_tool_mode == "auto" and svc.mcp.catalog.specs(): supports_tools = await svc.tool_support(prov, r.endpoint, r.model)
        def stream(model, messages, **extra):
            o = {**opts, **extra}
            if num_ctx and "num_ctx" not in extra:                             # Ollama: ask for a window that fits this prompt (8K, 16K, … up to the cap),
                sized[0] = max(sized[0], fit_num_ctx(messages, num_ctx, extra.get("tools")))     # not the whole cap: less memory, faster load,
                o["num_ctx"] = sized[0]                                        # and the same 8K the other jobs use, so the model isn't reloaded
            return prov.chat_stream(model, messages, **o)
        def cstream(model, messages, **extra):                                 # computer use: keep the model loaded, answer in JSON, cap the length (fast decisions)
            o = stream_options(cfg_); o.update(extra)
            return prov.chat_stream(model, messages, **o)
        turn = svc.workspace.turn(r.endpoint, stream, r.model, msgs)          # Odysseus: matching skills in, automatic memory + skill learning after
        msgs = turn.messages
        async def sse() -> AsyncIterator[str]:
            try:
                async for ev in run_chat(stream, r.model, msgs, chat_svc, supports_vision=supports_vision, page=r.page.model_dump() if r.page else None,
                                         computer=r.computer.model_dump() if r.computer else None, computer_stream=cstream, supports_tools=supports_tools,
                                         context_window=window):
                    turn.see(ev)
                    yield "data: " + json.dumps(redact(ev)) + "\n\n"
                turn.finish()
            except Exception as e:                                            # never leave the client hanging
                yield "data: " + json.dumps({"error": {"kind": "internal", "message": redact_text(f"{type(e).__name__}: {e}")}}) + "\n\n"
        return StreamingResponse(sse(), media_type="text/event-stream")

    # ---- context window: how much a model can be given (for the budget settings in the app) ----
    @app.get(v + "/context")
    async def context_info(endpoint: str, model: str):
        prov = svc.provider_for(endpoint)
        cfg_ = svc.settings.value
        ctx_len = await svc.model_context(prov, endpoint, model[:300], probe=True)
        window, num_ctx = effective_window(ctx_len, cfg_.context_max_tokens, engine_sets_window=isinstance(prov, OllamaProvider))
        full = plan_context({"files": cfg_.attachment_context_chars, "page": cfg_.page_context_chars, "vault": cfg_.obsidian_context_chars,
                             "knowledge": cfg_.knowledge_context_chars}, window=window, num_ctx=num_ctx, history_chars=0, present={"files", "page", "vault", "knowledge"})
        from ..chat.budget import CHARS_PER_TOKEN, REPLY_TOKENS, OVERHEAD_TOKENS
        room = max(0, int((window - REPLY_TOKENS - OVERHEAD_TOKENS) * CHARS_PER_TOKEN)) if window else None
        return {"model": model, "context_length": ctx_len, "cap": cfg_.context_max_tokens, "window": window, "num_ctx": num_ctx, "room_chars": room,
                "all_sources": full.as_event()}

    # ---- compact: the model summarises earlier turns so the chat fits the context window again ----
    @app.post(v + "/chat/compact")
    async def chat_compact(r: ChatReq):
        prov = svc.provider_for(r.endpoint)
        if not prov.local and svc.offline: raise HTTPException(409, "offline mode is on; remote providers are disabled")
        if not prov.local and not svc.workspace.is_cloud(r.endpoint) and not svc.studio.is_cli(r.endpoint): raise HTTPException(409, "remote provider requires explicit per-request approval")
        from ..chat.compact import compact as compact_chat
        from ..chat.budget import CHARS_PER_TOKEN, REPLY_TOKENS, OVERHEAD_TOKENS
        cfg_ = svc.settings.value
        window, num_ctx = effective_window(await svc.model_context(prov, r.endpoint, r.model), cfg_.context_max_tokens, engine_sets_window=isinstance(prov, OllamaProvider))
        opts = {"temperature": 0.2, "think": False, "num_predict": 1200, "max_tokens": 1200}
        if num_ctx: opts["num_ctx"] = num_ctx
        room = int((window - REPLY_TOKENS - OVERHEAD_TOKENS) * CHARS_PER_TOKEN) if window else None
        msgs = [ChatMessage(m.role, m.content) for m in r.messages]
        def stream(model, messages, **extra): return prov.chat_stream(model, messages, **{**opts, **extra})
        try: summary = await compact_chat(stream, r.model, msgs, input_chars=room, timeout=170)   # under the app's 180 s request timeout
        except ValueError as e: raise HTTPException(422, str(e))
        except asyncio.TimeoutError: raise HTTPException(504, "the model took too long to write the summary")
        except ProviderError as e: raise HTTPException(502, e.as_dict().get("message") or "the model could not write the summary")
        return {"summary": summary, "chars_before": sum(len(m.content) for m in msgs), "chars_after": len(summary)}

    # ---- computer use: the app answers what the bridge asked it to do ----
    @app.post(v + "/computer/requests/{rid}/result")
    async def computer_result(rid: str, r: ComputerResultReq):
        if not re.fullmatch(r"cr_[0-9a-f]{24}", rid) or not svc.computer_broker.resolve(rid, r.model_dump(exclude_none=True)):
            raise HTTPException(404, "nothing is waiting for that answer")
        return {"ok": True}

    @app.post(v + "/computer/stop")
    async def computer_stop():
        n = svc.computer.stop_all()
        svc.audit.record(actor="user", agent_id="computer", tool_id="computer:run", decision="stop_requested", detail={"pending": n})
        return {"stopped": n}

    @app.get(v + "/computer/status")
    async def computer_status():
        c = svc.settings.value
        return {"running": svc.computer.running, "consented": c.computer_consented, "browser": svc.computer.available("browser"), "desktop": svc.computer.available("desktop"),
                "offline": svc.offline, "last_run": svc.computer.last_stats}

    # ---- files ----
    @app.post(v + "/files/extract")
    async def files_extract(request: Request):
        """Raw file bytes in the body, original name in X-Filename (percent-encoded). Returns extracted text."""
        from urllib.parse import unquote
        try: declared = int(request.headers.get("content-length", "0"))
        except ValueError: declared = 0
        if declared > MAX_BYTES + 1024: raise HTTPException(413, f"File is larger than the {MAX_BYTES // 2**20} MB limit.")
        data = await request.body()
        name = unquote(request.headers.get("x-filename", "file"))
        try:
            ex = await asyncio.wait_for(asyncio.to_thread(extract_file, name, data), 45)
        except UnsupportedFile as e: raise HTTPException(415, str(e))
        except ExtractionError as e: raise HTTPException(422, str(e))
        except asyncio.TimeoutError: raise HTTPException(422, "Reading this file took too long and was stopped.")
        svc.audit.record(actor="user", decision="file_attached", target=redact_text(ex.name)[:120], detail={"kind": ex.kind, "chars": ex.chars, "bytes": len(data)})
        return {"name": ex.name, "kind": ex.kind, "text": ex.text, "chars": ex.chars, "truncated": ex.truncated, "warning": ex.warning}

    # ---- settings & web search ----
    @app.get(v + "/settings")
    async def get_settings():
        from dataclasses import asdict
        return {**asdict(svc.settings.value), "web_search_active": svc.settings.value.web_search_active, "offline_mode": svc.offline}

    @app.put(v + "/settings")
    async def put_settings(r: SettingsReq):
        from dataclasses import asdict
        try: new = svc.settings.update(**{k: x for k, x in r.model_dump().items() if x is not None})
        except ValueError as e: raise HTTPException(422, str(e))
        detail = asdict(new)
        detail["knowledge_imessage_chats"] = len(new.knowledge_imessage_chats)          # chat GUIDs carry phone numbers and emails, folder paths carry names:
        detail["knowledge_whatsapp_chats"] = len(new.knowledge_whatsapp_chats)         # JIDs carry phone numbers: counts only
        detail["knowledge_folders"] = len(new.knowledge_folders)                        # the audit log keeps counts only
        detail["knowledge_path"] = bool(new.knowledge_path)
        svc.audit.record(actor="user", decision="settings_changed", detail=detail)
        if r.semantic_search is not None or r.embedding_model is not None:
            with contextlib.suppress(Exception): await svc.semantic.configure()
        return {**asdict(new), "web_search_active": new.web_search_active, "offline_mode": svc.offline}

    # ---- semantic search (a local embedding model; off by default) ----
    @app.get(v + "/semantic/status")
    async def semantic_status():
        return await asyncio.to_thread(svc.semantic.status)

    @app.get(v + "/semantic/models")
    async def semantic_models():
        """Installed embedding models on this Mac, best first. Nothing is ever downloaded."""
        return {"models": [{"ref": m["ref"], "id": m["id"], "size": m.get("size"), "endpoint": m["key"]} for m in await svc.semantic.models()]}

    @app.post(v + "/semantic/apply")
    async def semantic_apply():
        return await svc.semantic.configure()

    # ---- voice: speech-to-text (push-to-talk) and spoken replies, with local programs only ----
    @app.get(v + "/voice/status")
    async def voice_status():
        return await asyncio.to_thread(svc.voice.status)

    @app.get(v + "/voice/whisper-installs")
    async def voice_whisper_installs():
        """Every Whisper program, model, Python package and app on this Mac (read-only scan; nothing is run)."""
        from ..voice.whisper_scan import scan
        def go():
            f = svc.voice.find()
            return scan(svc.voice.dir, in_use={"program": f.whisper_cpp, "model": f.ggml_model})
        return await asyncio.to_thread(go)

    @app.post(v + "/voice/transcribe")
    async def voice_transcribe(request: Request):
        """Raw WAV bytes in; X-Engine may name whisper | parakeet (default: the chosen one). The audio is deleted right after."""
        data = await request.body()
        engine = (request.headers.get("x-engine") or "").strip() or None
        if engine not in (None, "whisper", "parakeet"): raise HTTPException(422, "engine must be whisper or parakeet")
        try: out = await asyncio.to_thread(svc.voice.transcribe, data, engine)
        except VoiceError as e: raise HTTPException(e.status, str(e))
        svc.audit.record(actor="user", decision="voice_transcribed", detail={"engine": out["engine"], "seconds": out["seconds"], "bytes": len(data)})   # never the words
        return out

    @app.post(v + "/voice/speak")
    async def voice_speak(r: SpeakReq):
        from fastapi.responses import Response
        try: wav = await asyncio.to_thread(svc.voice.speak, r.text, r.voice)
        except VoiceError as e: raise HTTPException(e.status, str(e))
        return Response(content=wav, media_type="audio/wav")

    # ---- routines: reminders and the daily brief (notifications only; they never act) ----
    def _rt(e: RoutineError): return HTTPException(422, str(e))

    @app.get(v + "/routines")
    async def routines_list():
        return {"routines": [r.as_dict() for r in svc.routine_store.list()], "paused": svc.routine_store.paused, "last_tick": svc.routines.last_tick}

    @app.post(v + "/routines", status_code=201)
    async def routines_create(r: RoutineReq):
        try:
            rt = svc.routine_store.create(**{**r.model_dump(), "schedule": r.schedule.model_dump()})
            rt = svc.routine_store.save(svc.routines.plan(rt))
        except RoutineError as e: raise _rt(e)
        svc.audit.record(actor="user", decision="routine_created", detail={"routine": rt.id, "kind": rt.kind, "schedule": rt.schedule.type})
        return rt.as_dict()

    @app.put(v + "/routines/agenda")
    async def routines_agenda(a: AgendaReq):
        """The app's view of today's calendar and reminders (Work → Calendar's EventKit store), for the morning brief. Kept in memory only."""
        svc.morning.set_agenda(a.model_dump())
        return {"ok": True}

    @app.put(v + "/routines/{rid}")
    async def routines_update(rid: str, r: RoutineReq):
        old = svc.routine_store.get(rid)
        if old is None: raise HTTPException(404, "unknown routine")
        try:
            for k, x in r.model_dump().items(): setattr(old, k, x)
            from ..routines.store import Schedule
            old.schedule = Schedule(**r.schedule.model_dump())
            rt = svc.routine_store.save(svc.routines.plan(old.validate()))
        except RoutineError as e: raise _rt(e)
        return rt.as_dict()

    @app.delete(v + "/routines/{rid}")
    async def routines_delete(rid: str):
        if not svc.routine_store.delete(rid): raise HTTPException(404, "unknown routine")
        svc.audit.record(actor="user", decision="routine_deleted", detail={"routine": rid})
        return {"deleted": rid}

    @app.post(v + "/routines/{rid}/run")
    async def routines_run(rid: str):
        rt = svc.routine_store.get(rid)
        if rt is None: raise HTTPException(404, "unknown routine")
        res = await svc.routines.run_now(rt)
        if res["outcome"] == "no_model": raise HTTPException(409, "No local chat model is available to write the brief. Start Ollama or choose a model.")
        return res

    @app.post(v + "/routines/pause")
    async def routines_pause():
        svc.routine_store.set_paused(True); return {"paused": True}

    @app.post(v + "/routines/resume")
    async def routines_resume():
        svc.routine_store.set_paused(False); return {"paused": False}

    @app.get(v + "/routines/notifications")
    async def routines_notifications(undelivered: bool = False, limit: int = 50):
        return {"notifications": svc.routine_store.notifications(undelivered=undelivered, limit=max(1, min(limit, 200)))}

    @app.post(v + "/routines/notifications/{nid}/delivered")
    async def routines_delivered(nid: str):
        if not svc.routine_store.mark_delivered(nid): raise HTTPException(404, "unknown notification")
        return {"delivered": nid}

    @app.post(v + "/routines/notifications/clear")
    async def routines_clear():
        return {"cleared": svc.routine_store.clear_notifications()}

    # ---- scanned PDFs (no selectable text): read page pictures with a local vision model ----
    @app.get(v + "/vision/status")
    async def vision_status():
        cfg = svc.settings.value
        rows = await svc.model_rows()
        vis = sorted(r.ref for r in rows.values() if r.vision is True and r.chat)
        chosen = await svc.vision_model()
        offer = None
        if not vis and not svc.offline:
            try: sm = await asyncio.to_thread(read_system); offer = recommend_vision(sm.available, sm.total)
            except Exception: offer = recommend_vision(None)
        return {"mode": cfg.ocr_mode, "model": chosen, "models": vis, "max_pages": cfg.ocr_max_pages, "offer": offer}

    @app.post(v + "/files/ocr")
    async def files_ocr(request: Request):
        """Raw PDF bytes in (X-Filename header, like /files/extract). Pages without text are read by a local vision model."""
        from urllib.parse import unquote
        name = unquote(request.headers.get("x-filename") or "file.pdf")[:255]
        data = await request.body()
        if len(data) > MAX_BYTES: raise HTTPException(413, f"File is larger than the {MAX_BYTES // 2**20} MB limit.")
        if not name.lower().endswith(".pdf") and not data.startswith(b"%PDF"): raise HTTPException(415, "Only PDFs can be read this way.")
        ref = await svc.vision_model()
        if ref is None:
            raise HTTPException(409, "Reading scanned pages is off." if svc.settings.value.ocr_mode == "off" else
                                "No vision model is installed on this Mac, so scanned pages can't be read yet.")
        try: sp = await asyncio.wait_for(asyncio.to_thread(scanned_pages, data, max_pages=svc.settings.value.ocr_max_pages), 60)
        except Exception as e: raise HTTPException(422, f"Couldn't read this PDF ({type(e).__name__}).")
        text, ok = await transcribe_pages(sp.images, svc.vision_ask(ref)) if sp.images else ("", 0)
        warn = []
        if sp.skipped: warn.append(f"Only the first {len(sp.images)} scanned pages were read ({sp.skipped} more not read; the limit is in Settings → Files).")
        if sp.images and ok < len(sp.images): warn.append(f"{len(sp.images) - ok} scanned page(s) gave no text.")
        if sp.no_picture: warn.append(f"{sp.no_picture} page(s) had neither text nor a picture.")
        svc.audit.record(actor="user", decision="ocr_pages", detail={"pages": len(sp.images), "read": ok, "model": ref})   # counts only, never text
        return {"name": name, "text": text, "model": ref, "pages_total": sp.total, "pages_scanned": len(sp.images), "pages_read": ok,
                "pages_with_text": sp.text_pages, "skipped": sp.skipped, "warning": " ".join(warn) or None}

    # ---- downloads: models and tools a feature needs, only after consent in the app (never in offline mode) ----
    def _dl(e: DownloadError): return HTTPException(e.status, str(e))

    @app.get(v + "/downloads")
    async def downloads_list():
        return await svc.downloads.view()

    @app.post(v + "/downloads/{item_id}/start", status_code=202)
    async def downloads_start(item_id: str, r: DownloadStartReq):
        from dataclasses import asdict
        try: return asdict(svc.downloads.start(item_id[:100], consent=r.consent))
        except DownloadError as e: raise _dl(e)

    @app.post(v + "/downloads/{item_id}/cancel")
    async def downloads_cancel(item_id: str):
        return {"cancelled": svc.downloads.cancel(item_id[:100])}

    @app.delete(v + "/downloads/{item_id}")
    async def downloads_delete(item_id: str):
        try: return await svc.downloads.delete(item_id[:100])
        except DownloadError as e: raise _dl(e)

    @app.post(v + "/semantic/reindex")
    async def semantic_reindex():
        if svc.semantic.embedder is None: raise HTTPException(409, "Semantic search is off or has no embedding model.")
        return await asyncio.to_thread(svc.semantic.reindex)

    @app.post(v + "/youtube/transcript")
    async def youtube_transcript(r: YouTubeReq):
        """A YouTube video's captions as chat context. Contacts youtube.com only after the user's one-time OK."""
        if r.consent and not svc.settings.value.youtube_consented: svc.settings.update(youtube_consented=True)
        if not svc.settings.value.youtube_consented: raise HTTPException(409, "Getting a transcript contacts YouTube; it needs your one-time permission first.")
        try: t = await fetch_transcript(r.url, lang=r.lang, offline=svc.offline)
        except TranscriptError as e: raise HTTPException(422, str(e))
        svc.audit.record(actor="user", decision="allowed", tool_id="youtube:transcript", target=t.video_id, outcome="ok", detail={"segments": len(t.segments)})
        return t.as_dict()

    @app.post(v + "/tools/web_search/test")
    async def web_search_test(r: SearchTestReq):
        if not svc.settings.value.web_search_consented: raise HTTPException(409, "web search needs your one-time permission first")
        try: res = await svc.search.search(r.query, max_results=svc.settings.value.web_search_max_results)
        except SearchError as e: raise HTTPException(502, str(e))
        return {"query": r.query, "results": [x.__dict__ for x in res]}

    # ---- profile: who the user is, how they like answers, their standing instructions ----
    def _profile_out() -> dict:
        d = svc.profile.describe()
        d["choices"] = {k: [c for c in t if c] for k, t in PROFILE_CHOICES.items()}
        return d

    def _sync_name_memory() -> None:
        """What to call the user is also their first memory (visible and editable in the Memory screen). Kept in step with the profile."""
        who = svc.profile.value.call_me or svc.profile.value.name
        if not who: return
        text = f"The user goes by {who}. Address them as {who}."
        existing = svc.memory.find_by_subject(PROFILE_NAME_KEY)
        if existing is None:
            svc.memory.add(text, category="preference", source="user", subject_key=PROFILE_NAME_KEY, confirmed=True, provenance={"via": "profile"})
        elif existing.content != text:
            svc.memory.edit(existing.id, text)

    @app.get(v + "/profile")
    async def get_profile(): return _profile_out()

    @app.put(v + "/profile")
    async def put_profile(r: ProfileReq):
        changes = {k: x for k, x in r.model_dump().items() if x is not None}
        try: svc.profile.update(**changes)
        except ProfileError as e: raise HTTPException(422, str(e))
        if "call_me" in changes or "name" in changes: _sync_name_memory()
        svc.audit.record(actor="user", decision="profile_changed", detail={"fields": sorted(changes)})        # which fields, never their text
        return _profile_out()

    @app.post(v + "/profile/preview")
    async def preview_profile(r: ProfileReq):
        """What the model would receive for these (unsaved) values, and what it costs. Powers the live token meter."""
        from dataclasses import asdict
        try: p = Profile(**{**asdict(svc.profile.value), **{k: x for k, x in r.model_dump().items() if x is not None}}).validate()
        except ProfileError as e:
            return {"ok": False, "error": str(e), "compiled": "", "chars": 0, "tokens": 0, "max_chars": MAX_BLOCK_CHARS}
        block = compile_block(p)
        return {"ok": True, "error": None, "compiled": block, "chars": len(block), "tokens": estimate_tokens(block), "max_chars": MAX_BLOCK_CHARS}

    # ---- sandboxed terminal ----
    @app.get(v + "/shell/status")
    async def shell_status():
        return {"enabled": svc.settings.value.shell_enabled, **svc.sandbox.status()}

    @app.post(v + "/shell/selftest")
    async def shell_selftest():
        """User-initiated: runs fixed probes that try to delete/write/spawn/connect/read from inside the sandbox."""
        checks = await svc.sandbox.selftest(svc.state_dir)
        svc.audit.record(actor="user", decision="shell_selftest", detail={"ok": all(c.ok for c in checks)})
        return {"ok": all(c.ok for c in checks), "checks": [c.__dict__ for c in checks]}

    # ---- memory ----
    @app.post(v + "/memory")
    async def mem_add(r: MemReq):
        try: m = svc.memory.add(r.content, category=r.category, source="user", project=r.project, agent_id=r.agent_id,
                                sensitivity=r.sensitivity, subject_key=r.subject_key, confirmed=r.confirmed)
        except ValueError as e: raise HTTPException(422, str(e))
        return m.__dict__

    @app.get(v + "/memory")
    async def mem_list(category: str | None = None, status: str | None = None, project: str | None = None, limit: int = 200):
        """Everything saved, newest first (the Memory screen shows this when it opens, so nothing hides behind a search)."""
        return [m.__dict__ for m in svc.memory.list(category=category, status=status, project=project, limit=max(1, min(limit, 1000)))]

    @app.get(v + "/memory/search")
    async def mem_search(q: str, project: str | None = None, agent_id: str | None = None, limit: int = 8):
        return [{"memory": h.memory.__dict__, "score": h.score, "why": h.why} for h in svc.memory.search(q, project=project, agent_id=agent_id, limit=min(limit, 50))]

    @app.post(v + "/memory/{mid}/confirm")
    async def mem_confirm(mid: str):
        if not svc.memory.get(mid, touch=False): raise HTTPException(404, "unknown memory")
        return svc.memory.confirm(mid).__dict__

    @app.delete(v + "/memory/{mid}")
    async def mem_del(mid: str):
        if not svc.memory.delete(mid): raise HTTPException(404, "unknown memory")
        return {"deleted": mid}

    @app.get(v + "/memory/stats")
    async def mem_stats(): return svc.memory.storage_stats()

    # ---- approvals & audit ----
    @app.get(v + "/approvals")
    async def approvals():
        return [{"id": p.approval_id, "tool": p.request.tool_id, "target": p.request.target, "agent": p.request.agent_id,
                 "args": redact(p.request.args), "flags": sorted(p.request.flags)} for p in svc.policy.pending()]

    @app.post(v + "/approvals/{aid}/resolve")
    async def resolve(aid: str, r: ResolveReq):
        try: svc.policy.resolve(aid, r.approve)
        except KeyError: raise HTTPException(404, "no such pending approval")
        return {"id": aid, "approved": r.approve}

    @app.get(v + "/audit")
    async def audit(limit: int = 100): return svc.audit.query(limit=min(limit, 1000))

    # ---- agents ----
    @app.get(v + "/agents/tree")
    async def tree(): return svc.registry.tree()

    @app.post(v + "/agents")
    async def create_agent(r: AgentReq):
        try: a = svc.registry.create(AgentDef(**r.model_dump()))
        except HierarchyError as e: raise HTTPException(422, str(e))
        return a.__dict__

    @app.put(v + "/agents/{aid}/models")
    async def assign(aid: str, r: AssignReq):
        try: svc.registry.assign_models(aid, ModelAssignment(**r.model_dump()))
        except KeyError: raise HTTPException(404, "unknown agent")
        return {"agent": aid, **r.model_dump()}

    @app.post(v + "/agents/{aid}/run")
    async def run_agent(aid: str, r: RunReq):
        t = await svc.runtime.run(aid, r.prompt)
        return {"id": t.id, "state": t.state.value, "output": t.output, "error": t.error, "model": t.model_used, "degraded": t.degraded,
                "tokens": {"prompt": t.prompt_tokens, "completion": t.completion_tokens}, "duration_s": t.duration,
                "trace": [{"ts": e.ts, "kind": e.kind, "detail": redact(e.detail)} for e in t.trace]}

    # ---- personal knowledge base (messages + files -> local model -> Markdown notes) ----
    kn = svc.knowledge

    def _kn_err(e: KnowledgeError): raise HTTPException(e.status, str(e))

    @app.get(v + "/knowledge/status")
    async def knowledge_status(): return kn.status()

    @app.get(v + "/knowledge/activity")
    async def knowledge_activity(limit: int = 500, status: str | None = None):
        """Which items the runs kept, skipped or left out, and why. Describes items (source, chat or file name, date); never their content."""
        limit = max(1, min(int(limit), 3000))
        return {"entries": await asyncio.to_thread(kn.activity.entries, limit, status), "counts": await asyncio.to_thread(kn.activity.counts)}

    @app.post(v + "/knowledge/activity/{entry_id}/keep")
    async def knowledge_activity_keep(entry_id: str):
        try: return await kn.keep_anyway(entry_id)
        except KnowledgeError as e: _kn_err(e)

    @app.post(v + "/knowledge/activity/clear")
    async def knowledge_activity_clear():
        kn.activity.clear(); svc.audit.record(actor="user", decision="knowledge_activity_clear", detail={})
        return {"cleared": True}

    @app.get(v + "/knowledge/sources/check")
    async def knowledge_check(): return {"sources": await asyncio.to_thread(kn.check_sources)}

    @app.get(v + "/knowledge/imessage/chats")
    async def knowledge_chats():
        try: return {"chats": await asyncio.to_thread(kn.list_chats)}
        except KnowledgeError as e: _kn_err(e)

    @app.get(v + "/knowledge/whatsapp/chats")
    async def knowledge_whatsapp_chats():
        try: return {"chats": await asyncio.to_thread(kn.list_whatsapp_chats)}
        except KnowledgeError as e: _kn_err(e)

    @app.post(v + "/knowledge/run", status_code=202)
    async def knowledge_run(r: KnowledgeRunReq):
        try: kn.preflight(r.mode)
        except KnowledgeError as e: _kn_err(e)
        gen = await svc.knowledge_generate()                                          # 409 unless the chosen model runs on this Mac

        async def go():
            try: await kn.run(gen, mode=r.mode, max_items=r.max_items)
            except KnowledgeError as e: kn.last_run = {"error": str(e)}
            except Exception as e: kn.last_run = {"error": f"The analysis stopped ({type(e).__name__}). Your progress is saved; run it again to continue."}
        svc._knowledge_task = asyncio.get_running_loop().create_task(go())
        return {"started": True}

    @app.get(v + "/knowledge/schedule")
    async def knowledge_schedule(): return svc.knowledge_scheduler.describe()

    @app.get(v + "/knowledge/diagnostics")
    async def knowledge_diagnostics():
        """Plain-language health report: what works, what does not, and exactly what to do. Reads no message, note or file content."""
        from ..knowledge import diagnostics as KD
        sources = await asyncio.to_thread(kn.check_sources) if svc.settings.value.knowledge_enabled else []
        model_ok, model_msg = True, ""
        if svc.settings.value.knowledge_enabled:
            try: await svc.knowledge_generate()
            except HTTPException as e: model_ok, model_msg = False, str(e.detail)
            except Exception as e: model_ok, model_msg = False, f"The model could not be checked ({type(e).__name__})."
        try: sysmem = await asyncio.to_thread(read_system)
        except Exception: sysmem = None
        rows = KD.build(kn, sources=sources, model_ok=model_ok, model_message=model_msg, sysmem=sysmem, schedule=svc.knowledge_scheduler.describe())
        return {**KD.summary(rows), "checks": rows, "bridge_version": __version__}

    @app.post(v + "/knowledge/selftest")
    async def knowledge_selftest():
        """Runs the built-in self-test on SYNTHETIC data in a temporary folder: never touches your real messages, notes or files."""
        from ..knowledge.selftest import run_selftest
        rows = await asyncio.to_thread(run_selftest)
        bad = sum(1 for r in rows if r["status"] != "ok")
        return {"status": "ok" if not bad else "fail", "headline": "The knowledge system works on this Mac." if not bad else f"{bad} self-test check(s) failed.", "checks": rows}

    @app.post(v + "/knowledge/pause")
    async def knowledge_pause():
        svc.audit.record(actor="user", decision="knowledge_pause", detail={})
        return svc.knowledge_scheduler.pause()

    @app.post(v + "/knowledge/resume")
    async def knowledge_resume():
        svc.audit.record(actor="user", decision="knowledge_resume", detail={})
        return svc.knowledge_scheduler.resume()

    @app.post(v + "/knowledge/cancel")
    async def knowledge_cancel(): return {"cancelling": kn.cancel()}

    @app.post(v + "/knowledge/build")
    async def knowledge_build():
        if not kn.active: raise HTTPException(409, "The knowledge base is off or has no consent yet.")
        if kn.running: raise HTTPException(409, "An analysis is running; the notes are rebuilt when it finishes.")
        gen = None
        if svc.settings.value.knowledge_portrait and svc.settings.value.knowledge_model:
            try: gen = await svc.knowledge_generate()
            except HTTPException: gen = None                                          # no usable local model: the plain portrait line is used
        return await kn.build(gen)

    @app.get(v + "/knowledge/search")
    async def knowledge_search(q: str, limit: int = 6):
        return {"results": await asyncio.to_thread(kn.search, q, max(1, min(limit, 20)))}

    @app.post(v + "/knowledge/ask")
    async def knowledge_ask(r: KnowledgeAskReq):
        """Ask your Knowledge: an answer written by the local knowledge model from the matching notes (knowledge base + Obsidian vault), with numbered sources."""
        found = await asyncio.to_thread(kn_ask.gather, r.question, knowledge=kn, obsidian=svc.obsidian, limit=r.limit)
        return await kn_ask.ask(r.question, knowledge=kn, obsidian=svc.obsidian, generate_factory=svc.knowledge_generate, limit=r.limit, found=found)

    # ---- the 3D knowledge map: read-only views of the knowledge folder (nothing here writes a file or reads a message) ----
    @app.get(v + "/knowledge/graph")
    async def knowledge_graph(known: str | None = None, max_nodes: int = 4000, similar: bool = False):
        """Notes as nodes, [[links]] as edges. Pass the `version` you already have as `known`: if nothing changed the answer is one line.
        similar=true adds "similar" (meaning-based pairs, a separate list; needs semantic search)."""
        return await asyncio.to_thread(functools.partial(kn.graph, (known or "")[:64] or None, max(50, min(max_nodes, 8000)), similar=similar))

    @app.get(v + "/knowledge/graph/search")
    async def knowledge_graph_search(q: str, limit: int = 60):
        return {"results": await asyncio.to_thread(kn.graph_search, q[:300], max(1, min(limit, 100)))}

    @app.get(v + "/knowledge/note")
    async def knowledge_note(path: str):
        try: return await asyncio.to_thread(kn.read_note, path[:1000])
        except KnowledgeError as e: _kn_err(e)

    @app.post(v + "/knowledge/reset")
    async def knowledge_reset(r: KnowledgeResetReq):
        try: return kn.reset(delete_files=r.delete_files)
        except KnowledgeError as e: _kn_err(e)

    # ---- Obsidian vault (knowledge base + memory storage) ----
    obs = svc.obsidian

    def _obs_active():
        if not obs.active: raise HTTPException(409, obs.issue or "No Obsidian vault is connected. Choose one in Settings → Obsidian.")

    def _background(fn, *a, **kw):
        asyncio.get_running_loop().create_task(asyncio.to_thread(fn, *a, **kw))

    @app.get(v + "/obsidian/status")
    async def obsidian_status():
        st = obs.status()
        if st["active"] and not st["last_index"]:                                  # first look since the bridge started: index and sync in the background
            def warm():
                try: obs.refresh(max_seconds=300); obs.sync_memories()
                except Exception: pass
            _background(warm)
        return st

    @app.get(v + "/obsidian/discover")
    async def obsidian_discover(): return {"vaults": discover_vaults()}

    @app.post(v + "/obsidian/connect")
    async def obsidian_connect(r: ObsConnectReq):
        try: root = validate_root(r.path)
        except VaultError as e: raise HTTPException(422, str(e))
        svc.settings.update(obsidian_enabled=True, obsidian_vault_path=str(root))
        svc.audit.record(actor="user", decision="obsidian_connected", detail={"vault": root.name})
        if not obs.active: raise HTTPException(422, obs.issue or "That folder can't be used as a vault.")
        rep = await asyncio.to_thread(obs.refresh, max_seconds=8)
        if rep.get("pending"): _background(obs.refresh, max_seconds=600)
        _background(obs.sync_memories)
        return obs.status()

    @app.post(v + "/obsidian/reindex")
    async def obsidian_reindex(r: ObsReindexReq):
        _obs_active()
        rep = await asyncio.to_thread(obs.refresh, force=r.force, max_seconds=15)
        if rep.get("pending"): _background(obs.refresh, max_seconds=600)
        return {**obs.status(), "report": rep}

    @app.post(v + "/obsidian/memories/sync")
    async def obsidian_sync():
        _obs_active()
        if not svc.settings.value.obsidian_store_memories: raise HTTPException(409, "Storing memories in the vault is turned off in Settings.")
        return await asyncio.to_thread(obs.sync_memories)

    @app.get(v + "/obsidian/search")
    async def obsidian_search(q: str, limit: int = 8, folder: str | None = None, tag: str | None = None):
        _obs_active()
        hits = await asyncio.to_thread(obs.search, q[:500], min(max(limit, 1), 30), folder=folder, tag=tag)
        return [{"path": h.rel, "title": h.title, "heading": h.heading or None, "excerpt": redact_text(h.text.strip())[:500], "score": round(h.score, 3), "tags": h.tags} for h in hits]

    @app.get(v + "/obsidian/note")
    async def obsidian_note(path: str):
        _obs_active()
        n = await asyncio.to_thread(obs.read, path, 60_000)
        if n is None: raise HTTPException(404, "no such note")
        n["body"] = redact_text(n["body"]); n.pop("frontmatter", None)
        return n

    @app.post(v + "/obsidian/note")
    async def obsidian_new_note(r: ObsNoteReq):
        """The user saves something to the vault (for example 'Save to Obsidian'). New notes only, in the ArjunOS folder."""
        _obs_active()
        try: return await asyncio.to_thread(obs.create_note_as_user, r.title, r.body, r.tags)
        except VaultError as e: raise HTTPException(422, str(e))

    @app.get(v + "/obsidian/recent")
    async def obsidian_recent(limit: int = 20):
        _obs_active(); await asyncio.to_thread(obs.ensure_fresh)
        return {"notes": obs.index.recent(min(max(limit, 1), 100)), "tags": obs.index.tags(40)}

    # ---- system resources & crews ----
    @app.get(v + "/system/resources")
    async def system_resources():
        eng = await svc.crew_engine()
        try: loaded = await eng.runtime.loaded()
        except Exception: loaded = {}
        await asyncio.to_thread(hardware_info)                                  # cached after the first call
        return {**read_system().as_dict(), "loaded": [{"ref": r, "bytes": b} for r, b in sorted(loaded.items())],
                "models": [{"ref": m.ref, "id": m.id, "size_bytes": m.size_bytes, "params_b": m.params_b, "vision": m.vision,
                            "manageable": m.manageable, "context_length": m.context_length}
                           for m in eng.models.values() if m.chat]}

    def _crew_inputs(r: CrewReq) -> list:
        return [CrewInput(i.name, i.kind, i.text, list(i.images_b64), i.worker_model, i.note, hint_chars=i.chars, hint_pages=i.pages,
                          hint_images=bool(i.images_b64) and not i.text and i.kind == "pdf") for i in r.inputs]

    def _crew_roles() -> list:
        """The saved agents (Crew → Team) plus the built-in roles, for the boss to hand work to. Saved ones win on a name clash."""
        from ..studio.specialists import TEMPLATES
        try: saved = svc.studio.specialists.all()
        except Exception: saved = []
        out, seen = [], set()
        for a in [*saved, *TEMPLATES.values()]:
            name = str(a.get("name") or "").strip()
            if not name or name.lower() in seen: continue
            seen.add(name.lower())
            out.append({"name": name, "description": str(a.get("description") or "")[:200], "instructions": str(a.get("system_prompt") or "")[:1500],
                        "model": str(a.get("model") or "")})
        return out[:12]

    def _crew_cfg(r: CrewReq) -> CrewConfig:
        return CrewConfig(boss=r.boss, worker_model=r.worker_model, worker_models=list(dict.fromkeys(r.worker_models)), preference=r.preference, max_workers=r.max_workers, review=r.review,
                          attachment_chars=min(svc.settings.value.attachment_context_chars, 60_000), roles=_crew_roles(), allow_direct=r.quick,
                          context_tokens=svc.crew_context_cap(r.context_tokens))

    async def _crew_checked(r: CrewReq):
        eng = await svc.crew_engine(r.context_tokens)
        for ref in [r.worker_model, *r.worker_models, *[i.worker_model for i in r.inputs]]:          # a missing boss is replaced by the strongest local model
            if ref and ref not in eng.models: raise HTTPException(422, f"{ref.partition('|')[2] or ref} isn't an installed local model")
        return eng

    @app.post(v + "/crew/preview")
    async def crew_preview(r: CrewReq):
        """What would run and how: the memory mode, which small model each file gets. Loads nothing."""
        eng = await _crew_checked(r); cfg = _crew_cfg(r)
        lay = eng.layout(cfg, _crew_inputs(r))
        plan, rows = await eng.make_plan(cfg, _crew_inputs(r), lay=lay)
        return {"plan": plan.as_dict(), "system": read_system().as_dict(), "boss": r.boss,
                "layout": {"parts": [{"name": p.name, "parent": p.parent, "label": p.label, "model": (lay.assign[p.name].ref if lay.assign.get(p.name) else None),
                                      "chars": len(p.text) or p.hint_chars} for p in lay.inputs],
                           "split": lay.report, "unused": [m.ref for m in lay.unused]},
                "workers": [{"ref": w.ref, "id": w.id, "vision": w.vision, "params_b": w.params_b, "size_bytes": w.size_bytes} for w in rows]}

    @app.post(v + "/crew/run")
    async def crew_run(r: CrewReq):
        if any(s_.running for s_ in svc.crews.values()):
            raise HTTPException(409, "A crew is already running. Stop it first: crews share your Mac's memory.")
        eng = await _crew_checked(r)
        for old in [k for k, s_ in svc.crews.items() if not s_.running]: svc.crews.pop(old, None)        # only the latest finished crew is kept
        session = CrewSession(); session.has_ui_browser = r.ui_browser; svc.crews[session.id] = session
        svc.audit.record(actor="user", decision="crew_started", detail={"boss": r.boss, "inputs": len(r.inputs), "preference": r.preference})
        eng.start(session, r.task, _crew_inputs(r), _crew_cfg(r))
        async def sse() -> AsyncIterator[str]:
            try:
                yield "data: " + json.dumps({"crew_id": session.id}) + "\n\n"
                async for ev in eng.stream(session, heartbeat=5.0):
                    yield "data: " + json.dumps(redact(ev)) + "\n\n"
            except Exception as e:
                yield "data: " + json.dumps({"error": {"kind": "internal", "message": redact_text(f"{type(e).__name__}: {e}")}}) + "\n\n"
            finally:
                session.cancel(); session.finished_at = time.time()           # the app went away or the run ended; the session stays so you can keep talking to its agents
        return StreamingResponse(sse(), media_type="text/event-stream")

    def _crew(cid: str) -> CrewSession:
        s_ = svc.crews.get(cid)
        if s_ is not None and not s_.running and s_.finished_at and time.time() - s_.finished_at > 7200:
            svc.crews.pop(cid, None); s_ = None                                  # a finished crew is forgotten after two hours
        if s_ is None: raise HTTPException(404, "no such crew")
        return s_

    def _agent_id(aid: str) -> str:
        if not re.fullmatch(r"boss|w[0-9]{1,3}", aid): raise HTTPException(422, "not a valid agent id")
        return aid

    @app.post(v + "/crew/{cid}/answer")
    async def crew_answer(cid: str, r: CrewAnswerReq):
        if not _crew(cid).answer(r.id, r.text): raise HTTPException(404, "that question is no longer waiting")
        return {"ok": True}

    @app.post(v + "/crew/{cid}/page")
    async def crew_page(cid: str, r: CrewPageReq):
        """The app pushes what an agent's own browser panel is showing; that agent sees it as its page context from its next step."""
        s_ = _crew(cid); s_.pages[r.agent] = r.page.model_dump(); s_.has_ui_browser = True
        return {"ok": True}

    @app.post(v + "/crew/{cid}/browse_result")
    async def crew_browse_result(cid: str, r: CrewBrowseResultReq):
        res = {"ok": r.ok, "page": r.page.model_dump() if r.page else None, "error": r.error}
        if not _crew(cid).browse_result(r.id, res): raise HTTPException(404, "that page request is no longer waiting")
        return {"ok": True}

    @app.post(v + "/crew/{cid}/agents/{aid}/message")
    async def crew_agent_message(cid: str, aid: str, r: CrewMessageReq):
        """Say something to an agent that is working right now; it sees it at its next step."""
        s_ = _crew(cid); _agent_id(aid)
        if not s_.running: raise HTTPException(409, "The crew isn't running. Use chat to talk to this agent.")
        if aid != "boss":
            sub = s_.run.subs.get(aid) if s_.run else None
            if sub is None: raise HTTPException(404, "no such agent")
            if sub.state not in ("queued", "working", "waiting_user"): raise HTTPException(409, "That agent has finished. Use chat to talk to it.")
        s_.send_to_agent(aid, r.text)
        return {"queued": True}

    @app.post(v + "/crew/{cid}/agents/{aid}/chat")
    async def crew_agent_chat(cid: str, aid: str, r: CrewMessageReq):
        """A follow-up chat with one agent (streams events). Wakes its model if it is asleep, within what memory allows."""
        s_ = _crew(cid); _agent_id(aid)
        if s_.run is None: raise HTTPException(409, "This crew never got started.")
        if aid == "boss" and s_.running: raise HTTPException(409, "The boss is busy running the crew. Send it a message instead.")
        busy = getattr(s_, "_chatting", None)
        if busy is None: busy = s_._chatting = set()
        if aid in busy: raise HTTPException(409, "This agent is already answering. Wait for it to finish.")
        busy.add(aid)
        async def sse() -> AsyncIterator[str]:
            try:
                async for ev in s_.run.e.chat(s_, aid, r.text):
                    yield "data: " + json.dumps(redact(ev)) + "\n\n"
            except Exception as e:
                yield "data: " + json.dumps({"error": {"kind": "internal", "message": redact_text(f"{type(e).__name__}: {e}")}}) + "\n\n"
            finally: busy.discard(aid)
        return StreamingResponse(sse(), media_type="text/event-stream")

    @app.get(v + "/crew/{cid}/agents/{aid}/terminal")
    async def crew_agent_terminal(cid: str, aid: str):
        _crew(cid); _agent_id(aid)
        if svc.shell is None or not svc.settings.value.shell_enabled: return {"enabled": False}
        st = svc.agent_shell(cid, aid).sandbox.status()
        return {"enabled": True, "workspace": st["workspace"], "allowed": st["allowed"], "javascript_ready": st["javascript_ready"], "sandbox": st["sandbox"]}

    @app.post(v + "/crew/{cid}/agents/{aid}/shell")
    async def crew_agent_shell(cid: str, aid: str, r: CrewShellReq):
        """A command YOU type in an agent's terminal: same allow-list and sandbox as the agent's own, in that agent's private workspace."""
        _crew(cid); _agent_id(aid)
        if svc.shell is None or not svc.settings.value.shell_enabled: raise HTTPException(409, "The terminal is turned off in Settings.")
        return await svc.agent_shell(cid, aid).run_user(r.command, label=f"{cid}/{aid}")

    @app.post(v + "/crew/{cid}/cancel")
    async def crew_cancel(cid: str):
        _crew(cid).cancel(); return {"ok": True}

    # ---- MCP (one JSON file per server) ----
    def mcp_call(fn):
        @functools.wraps(fn)
        async def wrapper(*a, **k):
            try: return await fn(*a, **k)
            except KeyError: raise HTTPException(404, "unknown MCP server")
            except (ConfigError, MCPError) as e: raise HTTPException(422, redact_text(str(e)))
        return wrapper

    @app.get(v + "/mcp/servers")
    async def mcp_list(): return svc.mcp.status()

    # ---- MCP debugging: what was discovered, what a model was shown, what it asked for, what really ran ----
    @app.get(v + "/mcp/tools")
    async def mcp_tools():
        """Every discovered tool with its COMPLETE description and input schema, exactly as the server reported it."""
        out = []
        for server in sorted({sp.server for sp in svc.mcp.catalog.specs()}):
            tools = [sp for sp in svc.mcp.catalog.specs() if sp.server == server]
            out.append({"server": server, "instructions": svc.mcp.catalog.instructions(server),
                        "tools": [{"name": sp.name, "qualified": sp.qualified, "title": sp.title, "description": sp.description, "input_schema": sp.input_schema,
                                   "annotations": sp.annotations, "schema_hash": sp.schema_hash} for sp in tools]})
        return {"servers": out}

    @app.get(v + "/mcp/trace")
    async def mcp_trace(turn: str | None = None, since: int = 0, limit: int = 300):
        from ..toolcall.trace import describe
        return {"turns": svc.mcp.trace.turns(), "entries": [{**e, **describe(e)} for e in svc.mcp.trace.entries(turn=turn, since=since, limit=min(max(int(limit), 1), 1000))]}

    @app.delete(v + "/mcp/trace")
    async def mcp_trace_clear(): svc.mcp.trace.clear(); return {"cleared": True}

    @app.post(v + "/mcp/preview")
    async def mcp_preview(r: McpPreviewReq):
        """What a model would be shown for this request, without calling any model and without logging a turn."""
        from ..toolcall.protocol import NativeProtocol, TextProtocol
        from ..toolcall import render as _render
        budget = r.budget or svc.settings.value.mcp_tool_budget_chars
        sel = svc.mcp.catalog.select(r.query, budget)
        proto = NativeProtocol(sel, frozenset(_render._words(r.query))) if r.mode == "native" else TextProtocol(sel)
        return {"mode": r.mode, "budget": budget, "chars": sel.chars, "tools_total": sel.total, "with_cards": [c.spec.qualified for c in sel.cards],
                "grouped": [m.qualified for c in sel.cards for m in c.siblings], "names_only": [x.qualified for x in sel.index], "prompt_block": proto.system_block(),
                "native_tools": proto.request_options().get("tools", [])}

    @app.get(v + "/mcp/directory")
    async def mcp_dir(): return {"path": str(svc.mcp.dir)}

    @app.post(v + "/mcp/servers/import")
    @mcp_call
    async def mcp_import(r: McpImportReq): return {"created": await svc.mcp.import_text(r.text, name=r.name, overwrite=r.overwrite)}

    @app.put(v + "/mcp/servers/{name}")
    @mcp_call
    async def mcp_save(name: str, r: McpSaveReq):
        if r.text is not None:
            try: cfg = json.loads(r.text)
            except json.JSONDecodeError as e: raise ConfigError(f"not valid JSON: {e}")
        elif r.config is not None: cfg = r.config
        else: raise ConfigError("send the server JSON as \"text\"")
        await svc.mcp.save(name, cfg); return next(x for x in svc.mcp.status() if x["name"] == normalize_name(name))

    @app.delete(v + "/mcp/servers/{name}")
    @mcp_call
    async def mcp_delete(name: str): await svc.mcp.delete(name); return {"deleted": normalize_name(name)}

    @app.post(v + "/mcp/servers/{name}/approve")
    @mcp_call
    async def mcp_approve(name: str):
        svc.mcp.approve(name); svc.audit.record(actor="user", decision="mcp_server_approved", tool_id=f"mcp:{normalize_name(name)}")
        return {"approved": normalize_name(name)}

    @app.post(v + "/mcp/servers/{name}/connect")
    @mcp_call
    async def mcp_connect(name: str):
        await svc.mcp.connect(name); return next(x for x in svc.mcp.status() if x["name"] == normalize_name(name))

    @app.post(v + "/mcp/servers/{name}/disconnect")
    @mcp_call
    async def mcp_disconnect(name: str): await svc.mcp.disconnect(name); return {"disconnected": normalize_name(name)}

    @app.post(v + "/mcp/servers/{name}/tools/{tool}/trust")
    @mcp_call
    async def mcp_trust(name: str, tool: str, r: TrustReq):
        (svc.mcp.trust_tool if r.trusted else svc.mcp.untrust_tool)(normalize_name(name), tool); return {"tool": tool, "trusted": r.trusted}

    return app


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate_self() -> None:
    """Graceful: SIGTERM lets uvicorn run shutdown (which stops MCP server child processes). Hard exit only as a fallback."""
    t = threading.Timer(8.0, lambda: os._exit(0)); t.daemon = True; t.start()
    os.kill(os.getpid(), signal.SIGTERM)


def watch_parent(pid: int, *, interval: float = 2.0, on_gone=_terminate_self, alive=_pid_alive) -> threading.Thread:
    """Exit when the host app dies, so a crashed/force-quit app never leaves an orphaned bridge behind."""
    def loop():
        while True:
            time.sleep(interval)
            if not alive(pid):
                on_gone(); return
    t = threading.Thread(target=loop, daemon=True, name="parent-watchdog"); t.start(); return t


def main():
    ap = argparse.ArgumentParser(prog="jarvis-bridge")
    ap.add_argument("--state-dir", required=True); ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--parent-pid", type=int, default=0, help="exit when this process disappears")
    a = ap.parse_args()
    if a.parent_pid > 0: watch_parent(a.parent_pid)
    token = os.environ.pop("JARVIS_BRIDGE_TOKEN", "")
    if len(token) < 32: raise SystemExit("JARVIS_BRIDGE_TOKEN (>=32 chars) must be supplied by the host app")
    import uvicorn
    uvicorn.run(create_app(a.state_dir, token, offline=a.offline), host="127.0.0.1", port=a.port, log_level="warning")

if __name__ == "__main__":
    main()
