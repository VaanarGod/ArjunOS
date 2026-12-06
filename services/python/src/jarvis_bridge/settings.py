"""User settings owned by the bridge (JSON file, atomic writes, validated). Defaults are privacy-conservative."""
from __future__ import annotations
import json, os, tempfile
from dataclasses import dataclass, asdict, fields, field
from pathlib import Path

WEB_MODES = ("off", "keyword", "auto")


@dataclass
class BridgeSettings:
    web_search_mode: str = "auto"           # off | keyword (explicit 'search ...' only) | auto (also time-sensitive questions)
    web_search_consented: bool = False      # one-time consent: search QUERIES (not chats) go to DuckDuckGo
    web_search_max_results: int = 5
    youtube_consented: bool = False         # one-time consent: a pasted YouTube link fetches that video's captions from youtube.com
    memory_auto_inject: bool = True         # surface relevant saved memories to the model
    attachment_context_chars: int = 12000   # max characters of attached-file text given to the model per answer
    browser_enabled: bool = True            # the built-in browser's page can be given to the assistant as context
    page_context_chars: int = 16000         # max characters of the open page given to the model per answer
    read_paths: bool = True                 # files and folders the user names by path in a message are read and given to the model (any file type)
    apple_apps_enabled: bool = True         # the assistant may add events to Calendar and create, add to and read Apple Notes (macOS asks once per app)
    files_enabled: bool = True              # "create a markdown file": write files into the workspace without a prompt (no overwrite, safe types)
    shell_enabled: bool = True              # master switch for the sandboxed terminal (each command still needs approval)
    obsidian_enabled: bool = False          # use an Obsidian vault as a knowledge base and as storage for memories
    obsidian_vault_path: str = ""           # full path of the vault folder
    obsidian_auto_context: bool = True      # automatically give the model the notes that match what you ask
    obsidian_store_memories: bool = True    # keep memories as notes in the vault (two-way: edit or delete them in Obsidian)
    obsidian_allow_write: bool = True       # the model may create NEW notes in its own folder (it never edits your notes)
    obsidian_context_chars: int = 6000      # most note text given to the model per answer
    obsidian_agent_folder: str = "ArjunOS"  # the only folder the assistant writes to
    computer_consented: bool = False        # one-time permission: a local model may operate the built-in browser / (if switched on) the Mac desktop
    computer_browser_enabled: bool = True   # may drive the built-in browser (only after consent)
    computer_desktop_enabled: bool = False  # may click and type anywhere on the Mac (off by default; needs macOS permissions)
    computer_auto_start: bool = True        # a clear request such as "open Finder and find my Xcode projects" starts a task (after you approve it)
    computer_approval: str = "risky"        # risky = ask before consequential steps | every = ask before every step
    computer_max_steps: int = 40            # most actions in one task
    computer_browser_profile: str = "private"   # private = a throwaway browser with none of your logins | mine = your normal browser data
    computer_screenshot_dim: int = 1280     # longest side of a screenshot given to a vision model
    computer_marks: bool = True             # draw numbered boxes on the screenshot that match the [n] control list (helps small vision models)
    mcp_tool_mode: str = "auto"             # auto | native | text: how tools are offered to a model (auto = the engine's own function calling when the model has it)
    mcp_tool_budget_chars: int = 3600       # most characters of tool descriptions shown to the model per turn (smaller models: lower; roughly 4 characters per token)
    mcp_max_calls: int = 6                  # most real tool calls in one reply
    mcp_max_retries: int = 2                # most invalid tool calls in a row before the model is told to stop
    mcp_result_chars: int = 6000            # most characters of one tool's result given back to the model (the rest is cut and the model is told)
    mcp_trace_to_file: bool = False         # also write the tool-call debug log to a private file (it can contain private text)
    computer_num_ctx: int = 8192            # context window asked of the local model for computer tasks (too small and the model silently drops the START of the prompt, where the instructions are)
    computer_prompt_chars: int = 9000       # most characters of control list + page text given to the model per look (smaller = faster on a local model)
    computer_desktop_backend: str = "builtin"   # builtin = the app's own Accessibility/CGEvent driver | cua = the optional Cua Driver (background input)
    computer_cua_command: str = "cua-driver"    # the Cua Driver executable (a name on PATH or a full path); only used when the backend is cua
    computer_display: str = "main"          # which screen the agent looks at and clicks on: main | cursor (the one the pointer is on) | 1-9
    knowledge_enabled: bool = False         # build a personal knowledge base (Markdown) from the sources below, and use it in chat
    knowledge_consented: bool = False       # one-time consent: messages/files are read and summarised by a LOCAL model only
    knowledge_path: str = ""                # folder for the knowledge base ("" = ~/ArjunOS Knowledge Base)
    knowledge_imessage: bool = False        # read ~/Library/Messages/chat.db (needs Full Disk Access)
    knowledge_imessage_chats: list = field(default_factory=list)   # chat GUIDs to read; ["*"] = every chat. Nothing is read until chats are chosen
    knowledge_whatsapp: bool = False        # read WhatsApp desktop's ChatStorage.sqlite (needs Full Disk Access)
    knowledge_whatsapp_chats: list = field(default_factory=list)   # chat JIDs to read; ["*"] = every chat. Nothing is read until chats are chosen
    knowledge_photos: bool = False          # read photos the app exported with PhotoKit (one item per day; needs the Photos permission)
    knowledge_photos_days: int = 730        # how far back to read photos
    knowledge_notes: bool = False           # read Apple Notes (NoteStore.sqlite; needs Full Disk Access). Locked and deleted notes are never read
    knowledge_imessage_days: int = 90       # how far back to read messages
    knowledge_folders: list = field(default_factory=list)          # "downloads" | "desktop" | "documents" | an absolute folder path
    knowledge_model: str = ""               # "endpoint|model": a LOCAL chat model used for the summaries
    knowledge_num_ctx: int = 8192           # context the knowledge model runs with (conversation windows are sized to fit)
    knowledge_window_bytes: int = 5000      # most message text per conversation slice
    knowledge_portrait: bool = True         # let the local model write the README portrait (otherwise a plain fallback line)
    knowledge_auto_context: bool = True     # give the model the knowledge notes that match what you ask
    knowledge_context_chars: int = 3000     # most knowledge-base text given to the model per answer
    knowledge_schedule: str = "off"         # "off" | "nightly" | "interval": scheduled runs of an ALREADY STARTED analysis (the first run is always started by the user)
    knowledge_schedule_hour: int = 3        # nightly: the local hour a run may start (it may continue a backlog for a few hours after)
    knowledge_schedule_interval_hours: int = 24   # interval: hours between runs
    knowledge_schedule_ac_only: bool = True # skip scheduled runs while the Mac is on battery
    knowledge_schedule_min_free_mb: int = 3000    # skip scheduled runs when less memory than this is free (so they never fight the user's own models)
    knowledge_max_items_per_run: int = 400  # most items summarised in one run (the next run continues where it stopped)
    semantic_search: str = "off"            # off | auto: rank memories and notes by meaning too, with an embedding model already installed on this Mac
    embedding_model: str = ""               # "endpoint|model" to use; "" = pick the best installed embedding model automatically
    chat_thinking: bool = False             # let reasoning models (qwen3.5…) think before answering; measured 2-3x slower on a 4B model, so off by default
    context_max_tokens: int = 8192          # most context window asked of a local model per chat (bigger = reads more, uses more memory); never more than the model has
    voice_stt: str = "auto"                 # auto | whisper | parakeet | apple: the speech-to-text engine for push-to-talk
    voice_whisper_model: str = "base.en"    # which Whisper size whisper.cpp uses (ids in downloads/catalog.py WHISPER_GGML)
    voice_tts: str = "auto"                 # auto | kokoro | piper | apple: the voice for spoken replies
    assistant_name: str = "ArjunOS"        # what the assistant calls itself (chosen in setup / Settings → General)
    voice_kokoro_voice: str = "xm_jarvis"   # the Kokoro voice used for spoken replies (ids in voice/kokoro.py ALL_IDS; xm_jarvis is a blend)
    voice_speed: float = 1.0                # how fast local voices speak (0.7 slower … 1.4 faster)
    voice_kokoro_list: list = field(default_factory=list)   # the Kokoro voices the user ticked for their menus ([] = the recommended ones)
    voice_speak_replies: bool = False       # read every answer aloud
    ocr_mode: str = "auto"                  # auto | off: read scanned PDF pages (no selectable text) with a vision model on this Mac
    ocr_model: str = ""                     # "endpoint|model" of the vision model; "" = the smallest installed one
    ocr_max_pages: int = 20                 # most scanned pages read from one file (each page is one model call)

    def validate(self) -> "BridgeSettings":
        name = " ".join(str(self.assistant_name or "").split())
        if not name or len(name) > 40 or any(ord(ch) < 32 for ch in name) or any(ch in name for ch in "{}<>"):
            raise ValueError("assistant_name must be 1 to 40 characters, without { } < >")
        self.assistant_name = name
        if self.web_search_mode not in WEB_MODES:
            raise ValueError(f"web_search_mode must be one of {WEB_MODES}")
        if not (1 <= int(self.web_search_max_results) <= 10):
            raise ValueError("web_search_max_results must be between 1 and 10")
        if not (2000 <= int(self.attachment_context_chars) <= 100_000):
            raise ValueError("attachment_context_chars must be between 2000 and 100000")
        self.attachment_context_chars = int(self.attachment_context_chars)
        if not (2000 <= int(self.page_context_chars) <= 100_000):
            raise ValueError("page_context_chars must be between 2000 and 100000")
        self.page_context_chars = int(self.page_context_chars)
        self.web_search_max_results = int(self.web_search_max_results)
        self.web_search_consented = bool(self.web_search_consented)
        self.youtube_consented = bool(self.youtube_consented)
        self.memory_auto_inject = bool(self.memory_auto_inject)
        self.shell_enabled = bool(self.shell_enabled)
        self.files_enabled = bool(self.files_enabled)
        self.apple_apps_enabled = bool(self.apple_apps_enabled)
        self.read_paths = bool(self.read_paths)
        self.browser_enabled = bool(self.browser_enabled)
        self.obsidian_enabled = bool(self.obsidian_enabled)
        self.obsidian_auto_context = bool(self.obsidian_auto_context)
        self.obsidian_store_memories = bool(self.obsidian_store_memories)
        self.obsidian_allow_write = bool(self.obsidian_allow_write)
        if not (1500 <= int(self.obsidian_context_chars) <= 40_000):
            raise ValueError("obsidian_context_chars must be between 1500 and 40000")
        self.obsidian_context_chars = int(self.obsidian_context_chars)
        p = str(self.obsidian_vault_path or "").strip()
        if len(p) > 1000 or "\x00" in p: raise ValueError("obsidian_vault_path is not a valid path")
        self.obsidian_vault_path = p
        f = str(self.obsidian_agent_folder or "").strip()
        if not f or len(f) > 40 or f.startswith(".") or any(c in f for c in '/\\:*?"<>|\x00') or f in ("..", "."):
            raise ValueError("obsidian_agent_folder must be a simple folder name")
        self.obsidian_agent_folder = f
        self.computer_consented = bool(self.computer_consented); self.computer_browser_enabled = bool(self.computer_browser_enabled)
        self.computer_desktop_enabled = bool(self.computer_desktop_enabled); self.computer_auto_start = bool(self.computer_auto_start)
        if self.computer_approval not in ("risky", "every"): raise ValueError("computer_approval must be 'risky' or 'every'")
        if self.computer_browser_profile not in ("private", "mine"): raise ValueError("computer_browser_profile must be 'private' or 'mine'")
        if not (5 <= int(self.computer_max_steps) <= 120): raise ValueError("computer_max_steps must be between 5 and 120")
        if not (640 <= int(self.computer_screenshot_dim) <= 2048): raise ValueError("computer_screenshot_dim must be between 640 and 2048")
        self.computer_max_steps = int(self.computer_max_steps); self.computer_screenshot_dim = int(self.computer_screenshot_dim)
        self.computer_marks = bool(self.computer_marks)
        if self.mcp_tool_mode not in ("auto", "native", "text"): raise ValueError("mcp_tool_mode must be auto, native or text")
        for k, lo, hi in (("mcp_tool_budget_chars", 800, 30_000), ("mcp_max_calls", 1, 20), ("mcp_max_retries", 0, 6), ("mcp_result_chars", 500, 60_000)):
            if not (lo <= int(getattr(self, k)) <= hi): raise ValueError(f"{k} must be between {lo} and {hi}")
            setattr(self, k, int(getattr(self, k)))
        self.mcp_trace_to_file = bool(self.mcp_trace_to_file)
        if not (2048 <= int(self.computer_num_ctx) <= 65_536): raise ValueError("computer_num_ctx must be between 2048 and 65536")
        self.computer_num_ctx = int(self.computer_num_ctx)
        if not (2000 <= int(self.computer_prompt_chars) <= 40_000): raise ValueError("computer_prompt_chars must be between 2000 and 40000")
        self.computer_prompt_chars = int(self.computer_prompt_chars)
        if self.computer_desktop_backend not in ("builtin", "cua"): raise ValueError("computer_desktop_backend must be 'builtin' or 'cua'")
        c = str(self.computer_cua_command or "").strip()
        if not c or len(c) > 500 or any(ch in c for ch in "\x00\n\r;|&$`<>") : raise ValueError("computer_cua_command must be the name or path of an executable")
        self.computer_cua_command = c
        d = str(self.computer_display or "").strip().lower()
        if d not in ("main", "cursor") and not (len(d) == 1 and d in "123456789"): raise ValueError("computer_display must be main, cursor or a number 1-9")
        self.computer_display = d
        for k in ("knowledge_enabled", "knowledge_consented", "knowledge_imessage", "knowledge_whatsapp", "knowledge_notes", "knowledge_photos", "knowledge_portrait", "knowledge_auto_context", "knowledge_schedule_ac_only"): setattr(self, k, bool(getattr(self, k)))
        for k, lo, hi in (("knowledge_schedule_hour", 0, 23), ("knowledge_schedule_interval_hours", 1, 168), ("knowledge_schedule_min_free_mb", 256, 65_536), ("knowledge_imessage_days", 1, 3650), ("knowledge_photos_days", 1, 3650), ("knowledge_context_chars", 800, 20_000), ("knowledge_max_items_per_run", 1, 5000),
                          ("knowledge_num_ctx", 2048, 131_072), ("knowledge_window_bytes", 1000, 40_000)):
            if not (lo <= int(getattr(self, k)) <= hi): raise ValueError(f"{k} must be between {lo} and {hi}")
            setattr(self, k, int(getattr(self, k)))
        if self.knowledge_schedule not in ("off", "nightly", "interval"): raise ValueError("knowledge_schedule must be off, nightly or interval")
        kp = str(self.knowledge_path or "").strip()
        if len(kp) > 1000 or "\x00" in kp: raise ValueError("knowledge_path is not a valid path")
        self.knowledge_path = kp
        km = str(self.knowledge_model or "").strip()
        if len(km) > 300 or "\x00" in km or (km and "|" not in km): raise ValueError("knowledge_model must look like 'endpoint|model'")
        self.knowledge_model = km
        for k, cap in (("knowledge_folders", 20), ("knowledge_imessage_chats", 2000), ("knowledge_whatsapp_chats", 2000)):
            v = getattr(self, k)
            if not isinstance(v, list) or len(v) > cap: raise ValueError(f"{k} must be a list of at most {cap} entries")
            clean = []
            for e in v:
                e = str(e).strip()
                if not e or len(e) > 1000 or "\x00" in e: raise ValueError(f"{k} contains an invalid entry")
                clean.append(e)
            setattr(self, k, clean)
        if not (2048 <= int(self.context_max_tokens) <= 262_144): raise ValueError("context_max_tokens must be between 2048 and 262144")
        self.context_max_tokens = int(self.context_max_tokens)
        if self.voice_stt not in ("auto", "whisper", "parakeet", "apple"): raise ValueError("voice_stt must be auto, whisper, parakeet or apple")
        if self.voice_tts not in ("auto", "kokoro", "piper", "apple"): raise ValueError("voice_tts must be auto, kokoro, piper or apple")
        from .voice.kokoro import ALL_IDS
        if self.voice_kokoro_voice not in ALL_IDS: raise ValueError("voice_kokoro_voice must be one of the Kokoro voices")
        if not (0.7 <= float(self.voice_speed) <= 1.4): raise ValueError("voice_speed must be between 0.7 and 1.4")
        self.voice_speed = round(float(self.voice_speed), 2)
        if not isinstance(self.voice_kokoro_list, list) or any(v not in ALL_IDS for v in self.voice_kokoro_list):
            raise ValueError("voice_kokoro_list must list Kokoro voices")
        self.voice_kokoro_list = list(dict.fromkeys(self.voice_kokoro_list))
        if self.voice_whisper_model not in ("base.en", "small.en", "medium.en", "large-v3-turbo", "large-v3"):
            raise ValueError("voice_whisper_model must be base.en, small.en, medium.en, large-v3-turbo or large-v3")
        self.voice_speak_replies = bool(self.voice_speak_replies)
        if self.ocr_mode not in ("off", "auto"): raise ValueError("ocr_mode must be off or auto")
        om = str(self.ocr_model or "").strip()
        if len(om) > 300 or "\x00" in om or (om and "|" not in om): raise ValueError("ocr_model must look like 'endpoint|model'")
        self.ocr_model = om
        if not (1 <= int(self.ocr_max_pages) <= 100): raise ValueError("ocr_max_pages must be between 1 and 100")
        self.ocr_max_pages = int(self.ocr_max_pages)
        if self.semantic_search not in ("off", "auto"): raise ValueError("semantic_search must be off or auto")
        em = str(self.embedding_model or "").strip()
        if len(em) > 300 or "\x00" in em or (em and "|" not in em): raise ValueError("embedding_model must look like 'endpoint|model'")
        self.embedding_model = em
        return self

    @property
    def web_search_active(self) -> bool:
        return self.web_search_consented and self.web_search_mode != "off"


class SettingsStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.value = self._load()

    def _load(self) -> BridgeSettings:
        try:
            raw = json.loads(self.path.read_text())
            known = {f.name for f in fields(BridgeSettings)}
            return BridgeSettings(**{k: v for k, v in raw.items() if k in known}).validate()
        except FileNotFoundError:
            return BridgeSettings()
        except Exception:                       # corrupt/invalid file: fall back to safe defaults, keep the bad file
            try: self.path.rename(self.path.with_suffix(".corrupt"))
            except OSError: pass
            return BridgeSettings()

    def update(self, **changes) -> BridgeSettings:
        known = {f.name for f in fields(BridgeSettings)}
        bad = set(changes) - known
        if bad: raise ValueError(f"unknown settings: {sorted(bad)}")
        new = BridgeSettings(**{**asdict(self.value), **changes}).validate()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-")
        with os.fdopen(fd, "w") as f: json.dump(asdict(new), f, indent=2)
        os.replace(tmp, self.path)
        self.value = new
        return new
