# Implementation status

Legend — **Verified**: automated test run against real code over real sockets/processes · **Mock**: tested against a test double, not the real third-party service · **Unbuilt**: written, never compiled/run · **Missing**.

Last Python run: `343 passed in 21.98s`. Last renderer run (Node + jsdom): `# pass 20 # fail 0`. Swift: the core layer (`JarvisCore`) compiled on the author's Mac earlier; **everything added since (reducer, new models/client calls, the whole redesigned UI, MCP screen, settings) has only been syntax-checked** with tree-sitter, not type-checked or run.

## Python bridge (`services/python`)
| Area | State | Evidence / limits |
|---|---|---|
| Secret redaction, audit log, network guard, policy engine, path/shell/untrusted guards | Verified | adversarial tests; redaction no longer masks token *counts* |
| Endpoint discovery & fingerprinting | **Mock** | real HTTP vs mock Ollama/OpenAI servers; not live Ollama/LM Studio. Safety tests mutation-checked |
| Ollama + OpenAI-compatible providers (streaming, usage, auth) | **Mock** | |
| Model router, memory store (FTS5, provenance, conflicts, isolation, stopword-gated retrieval) | Verified | no real embedding model wired; no encryption at rest |
| MCP client (stdio + Streamable HTTP, cancel, pagination, lifecycle) | Verified/Mock | real stdio test server; HTTP is a mock; no legacy SSE, no OAuth |
| **MCP per-file manager** (files, approval-bound-to-contents, trust, live approval wait) | Verified | real stdio server; security properties mutation-checked |
| **Chat orchestrator** (rule-triggered search, model-requested tags, remember, recall, MCP calls, round limits) | Verified vs a **scripted fake model** | behavior with real small models is **unverified** |
| **DuckDuckGo search** (consent, redaction, host pin, redirects, offline) | Verified vs a **synthetic** page | **never run against the live site**; markup/rate-limit changes will surface as a clear error. Use Settings → Test web search |
| Settings store, consent flow | Verified | |
| Agents (9 roles, hierarchy, assignment, delegation limits, traces) | Verified | fake streamer; one mock-Ollama run via API |
| Local API v1, parent-death shutdown, startup reconnect | Verified | incl. a real-process test: approved MCP server reconnects on launch; no orphaned child after the parent dies |
| Plugin/skills manager, cost telemetry | **Missing** | scheduler (routines), STT/TTS (voice), embeddings: added 2026-11-27 |

## Markdown / math renderer (`apps/macos/Web`)
| Area | State | Evidence / limits |
|---|---|---|
| marked + KaTeX + `render.js`: tables, headings, lists, code + Copy, `$..$` `$$..$$` `\(..\)` `\[..\]` `\begin{align}`, currency not mistaken for math, single `~` never strikes text, streaming-safe | Verified (real libraries in jsdom) | 20 tests; rendering in a *real WebKit view* is **unverified** |
| Security: raw HTML escaped, remote images blocked, only http(s)/mailto links, strict CSP, navigation blocked | Verified for the JS; CSP/navigation **not enforced by jsdom** | CSP text asserted; WKWebView policy code is Unbuilt |

## File attachments
| Area | State | Evidence / limits |
|---|---|---|
| Extraction: text/code/HTML, PDF (pypdf), DOCX, XLSX; binary/encrypted/zip-bomb/DTD refusal; truncation reporting | Verified with generated real files (hand-built PDF, DOCX, XLSX, encrypted PDF) | 34 tests, mutation-checked. Not tested on messy real-world files (complex layouts, odd encodings) |
| Budgeted context: fair split across files, relevance excerpts (FTS5), "read in full / excerpts" disclosure, history files kept, fenced as untrusted | Verified | 18 tests, mutation-checked; answer quality with real models unverified |
| Images: vision gating (dropped with notice when unsupported), Ollama `images` + OpenAI-style parts | Verified vs mock Ollama; OpenAI-style image parts untested against a real server | |
| Upload API (415/422/413, audit without content) | Verified | |
| Swift: attach button, drag-and-drop, chips, image downscaling (ImageIO), sent-message chips | Unbuilt; core encoding/decoding + reducer tests written | |
| OCR for scans, PowerPoint, legacy Office, folders | **Missing** | paste-image-from-clipboard: added (feature 2) |

## Swift app (`apps/macos`) — Unbuilt unless stated
| Area | State |
|---|---|
| JarvisCore: models, BridgeClient (+SSE), supervisor, Keychain, ConversationStore | compiled earlier; additions unbuilt |
| ChatReducer (event → message activity) | Unbuilt; unit tests written (+ contract tests decoding real API fixtures) |
| UI: glass sidebar/history, greeting + binary field, glass composer, activity chips (search sources, memory saved + Undo, tool calls), consent banner, inline approvals, Models, Agents, MCP Servers (one card per file, editor sheet), Memory, Tasks, System, Settings (web search, memory) | Unbuilt, syntax-checked only |
| Packaging (`scripts/package.sh`: .app, bundled bridge, icon, ad-hoc signature, DMG) | script only `bash -n` checked; icon generator visually verified |
| Voice, Knowledge | honest "not implemented" screens |
| Global shortcut, quick overlay, palette, launch-at-login, setup wizard, notifications, drag-and-drop, light mode, attachments | **Missing** |

## Known defects / risks
- Whether small local models follow the `<search>`/`<recall>`/`<tool>` tag protocol is untested; rule-based triggers (explicit "search", time-sensitive words, "remember") do not depend on it.
- The auto-search heuristic can fire on questions that don't need it (e.g. any prompt containing "news" or "today"); it is always visible and can be limited to "only when I say search".
- DuckDuckGo may rate-limit or change its HTML; the app reports it rather than inventing results.
- Token usage excludes a tool round that was cut off at the closing tag.
- MCP credentials: moved to the macOS Keychain (feature 7); the files keep references.
- SwiftUI/Liquid Glass/WebKit code was never type-checked here: expect first-compile fixes.
- The chat renders each assistant message in its own web view; very long conversations rely on lazy loading plus a height cache. Untested at scale.
- Context window: budgets now follow each model's window (feature 6); the token count is an estimate.

## Next steps
1. Compile and run on a Mac; fix errors. 2. Run against your real Ollama model; check the tag protocol and the search \"Test\" button against live DuckDuckGo. 3. Keychain-backed MCP secrets. 4. whisper.cpp / Piper subprocess providers. 5. Scheduler. 6. Setup wizard, global shortcut, launch-at-login.


## Computer use (added)

| Piece | Status |
|---|---|
| Bridge: protocol, safety rules, verification, plan/execute/verify loop, approvals, audit, intent, API | Implemented. Covered by `tests/test_computer.py` (67 tests) and a mutation check of the key protections. |
| Chat integration, settings, Ollama `keep_alive`/JSON mode | Implemented and tested, including an end-to-end run over real HTTP/SSE with a scripted Ollama. |
| Mac app: browser driver, desktop driver (Accessibility, Vision OCR, ScreenCaptureKit, CGEvent), overlay, settings, composer switch | Written, syntax-checked with a parser, **not compiled or run**. Needs a build and the manual checklist on a Mac. |
| Real-model quality and latency | **Not measured.** |


## Features added 2026-11-27

Test runs at the time of each feature are recorded in its row. Python baseline before these features: 1169 passed, 3 skipped, 1 failure that is
environmental (`test_http_chats_picker_and_source_check_report_problems_plainly`: macOS blocks the test process from listing
`~/Library/Application Support/AddressBook/Sources`). Swift baseline: 138/138.

| Feature | State | Evidence / limits |
|---|---|---|
| **1. Semantic search** (local embeddings for memories, the knowledge base and the Obsidian vault) | Implemented, tested vs mock Ollama/OpenAI engines | `inference/embeddings.py` (Ollama `/api/embed` → `/api/embeddings` fallback, OpenAI `/v1/embeddings`; loopback only; cached queries; back-off), `memory/semantic.py` (model choice, background embedding), hybrid BM25 + cosine in `obsidian/index.py` with stored chunk vectors (incremental, dropped on model change), meaning-only memory hits, `similar=true` on `/knowledge/graph` (a separate `similar` list, never in `edges`; pure Python, capped at 400 notes). Settings: `semantic_search` off/auto (off by default), `embedding_model`. API: `/semantic/status|models|apply|reindex`. UI: Settings → Memory → Search by meaning. Tests: `tests/test_semantic.py` (10). Ranking quality with real embedding models is **not measured**; thresholds (0.45 search / 0.6 unasked context) are untuned. |
| **Download manager** (shared; consent-gated) | Implemented, tested with mocked network | `downloads/manager.py` + `catalog.py`; API `/downloads`, `/downloads/{id}/start|cancel`, `DELETE /downloads/{id}`. Consent required per start, offline mode blocks, pinned hosts (local Ollama pull, huggingface.co, github.com release assets; redirect hops re-checked, private addresses refused), Range resume, SHA-256/size checks, safe archive extraction. UI: one consent sheet for every download, progress/cancel/retry, Settings → Downloads lists and deletes. Tests: `tests/test_downloads.py` (10). No real download was made during development. |
| **2. Chat basics** | Implemented; logic unit-tested, UI compiled | Regenerate (on the last answer; uses the composer's model), edit a sent message and resend (cuts the answers after it, keeps attachments), "this message only" model override in the composer (cleared after one send), paste an image from the clipboard (⌘V or + → Paste image; Finder-copied files attach as files; text paste is never intercepted). Pure logic in `JarvisCore/ChatEditing.swift` (`ChatEditingTests`, 3 tests); UI in `ChatBasics.swift`. The bridge needed no change: every `/v1/chat` request already names its model. Clicking through the UI is **not automated**. |
| **3. Knowledge sources settings page** | Implemented; compiled; logic and wire format tested | Settings → Knowledge → Knowledge sources: enable + consent, local summary model, knowledge folder, iMessage/WhatsApp toggles with a chat picker (`GET /knowledge/imessage/chats`, `/knowledge/whatsapp/chats`; "all chats" or one by one; chats deleted on the Mac drop out), lookback, Apple Notes, Downloads/Desktop/Documents + custom folders, schedule (off/nightly/interval, hour, interval, power-only, free-memory floor, items per run), chat context, "Check sources". Full Disk Access errors (409) explain the fix and open System Settings. `KnowledgeSourcesPage.swift`; types in `FeatureModels.swift`. Tests: `KnowledgeSourcesTests` (5, decodes the real settings fixture), `tests/test_knowledge_settings_page.py` (every field round-trips; audit holds counts only). Never run against a real chat.db with Full Disk Access granted. |
| **4. Scanned PDFs** | Implemented; bridge tested vs mock Ollama, app compiled | Chat attachments: a PDF with under 150 characters per page is read with Apple Vision text recognition (`Scanned/ScanReader.swift`); when that reads too little, the bridge's `POST /v1/files/ocr` sends page pictures to the smallest installed local vision model (`files/scanned.py`: the largest embedded picture per page; JPEG works without Pillow, other encodings need Pillow; ≤1600 px; page and size limits). Knowledge folders: scanned PDFs (first 3 pages, as before) are read by the vision model inside the run (`RunOptions.ocr`). Settings `ocr_mode` (auto/off), `ocr_model`, `ocr_max_pages` (20); Settings → Files → Scanned PDFs; `GET /v1/vision/status` offers a vision download sized to free memory (Qwen2.5-VL 7B Apache-2.0, or 3B under the non-commercial Qwen Research License; Llama 3.2 Vision 11B also listed). Tests: `tests/test_scanned.py` (8), `ScanPlanTests` (4). Apple Vision OCR is **not** covered by an automated test (it lives in the app target). **Pillow and psutil are declared dependencies but were missing from this Mac's venv**; `scripts/setup.sh` (run by package.sh) installs them. |
| **5. Routines + notifications** | Implemented; bridge tested (fake clock, mock Ollama), app compiled | `routines/store.py` (SQLite, validation, durable pause, notification log capped at 500) and `routines/scheduler.py` (once/daily/weekdays/weekly/interval in local time; missed occurrences after sleep fire once, never replayed; reminders need no model; the daily brief is written by a local model from confirmed memories + recent knowledge notes, fenced as untrusted and redacted; skipped on battery (optional) or low free memory and retried every 10 min within 3 h, then waits for the next day). API `/v1/routines` (CRUD, `/run`, `/pause`, `/resume`, `/notifications`, `/notifications/{id}/delivered`, `/notifications/clear`); audit holds ids/outcomes only. App: Tasks screen → Routines list/editor (replaces the "not implemented" line), the app polls every 20 s and posts macOS notifications with UserNotifications (packaged .app only; permission asked on first save). Tests: `tests/test_routines.py` (7), `RoutineTests` (3). Notification display itself is **not** automated. |
| **6. Context-window awareness** | Implemented; tested vs mock Ollama | `chat/budget.py`: the window is the model's own context length (cached from model listings, so a chat makes no extra `/api/show` call; unknown for most OpenAI-compatible servers), capped by the new `context_max_tokens` setting (8192 default) and sent to Ollama as `num_ctx` (also for crew agents). Room for the reply and instructions is reserved; the files / page / vault / knowledge budgets of the sources actually present shrink to fit (settings stay the ceiling) and the chat says so; the oldest turns are left out when the history itself does not fit (images stay attached to the right turns). `GET /v1/context` explains the plan; Settings → Files (with the window limit), Browser and Knowledge sources show it for the selected model. Tests: `tests/test_context_budget.py` (5), `ContextInfoTests` (1, real fixture). Token counts are estimated (3.2 chars/token), not tokenised. |
| **7. Keychain-backed MCP secrets** | Implemented; tested with a fake store and a real stdio MCP server | `mcp/secrets.py`: credential values in a server's `env`/`headers` (names like key/token/secret/password/auth/cookie/session, or anything the redactor recognises) move to the login Keychain (service "ArjunOS MCP Secret", via the shared `/usr/bin/security` store in `workspace/cloud/secrets.py`); the 0600 JSON file keeps `keychain:<server>/<env|header>/<NAME>` references, resolved only when the server process starts. Approval stays bound to the real values (a changed secret revokes it; re-saving references does not); unused and deleted servers' secrets are removed; a refusing Keychain never rewrites a file. At bridge start existing files are migrated, each first copied owner-only to `state/mcp-backup-<time>/`, approvals kept. The app, API, editor and logs only ever see references; MCP screen shows "N secrets kept in the macOS Keychain". Tests use a file store (`tests/conftest.py`) and never touch the real Keychain. Tests: `tests/test_mcp_secrets.py` (7). The real `security` round trip is **not** exercised by tests. |
| **8. Voice** | Implemented; bridge tested with fake speech programs, app compiled | Push-to-talk in the composer (hold to talk, or click to start/stop) and a Voice screen (replaces "not implemented"). Speech-to-text engines: **Whisper** (a whisper.cpp program already on the Mac, e.g. Homebrew `whisper-cli`, with the official ggml model; otherwise sherpa-onnx with Whisper base.en), **NVIDIA Parakeet TDT 0.6B v2** (int8, CC-BY-4.0, via sherpa-onnx), and Apple's on-device `SFSpeechRecognizer` (on-device only; used when nothing is installed and the download is declined, or when chosen). Spoken replies: **Piper** voice LibriTTS-R (CC-BY-4.0) via sherpa-onnx, else `AVSpeechSynthesizer`. All downloads go through the consent manager (sherpa-onnx v1.13.8 osx-arm64 since 2026-11-29, because 2.x dropped the espeak-ng support Piper needs; first shipped as v2.0.3 with its published SHA-256; Hugging Face files with their LFS SHA-256; the sherpa Whisper archive is checked by exact size, as GitHub publishes no digest for it). `voice/engines.py` runs fixed-argument programs from the models folder (no shell, time limits, temp files deleted); API `/v1/voice/status`, `/v1/voice/transcribe`, `/v1/voice/speak`; settings `voice_stt`, `voice_tts`, `voice_speak_replies`. Mic + speech-recognition usage strings are set by `scripts/package.sh`. Tests: `tests/test_voice.py` (9), `VoicePlanTests` (4). **Not verified end to end with real models** (none were downloaded during development); the `whisper-cli` flags were checked against the installed Homebrew build 1.9.5. Not shipped: the rhasspy Piper program (its macOS "aarch64" archive contains an x86_64 program) and a whisper.cpp program (whisper.cpp publishes no macOS binaries); both are replaced by sherpa-onnx. The LibriTTS-R and Whisper-archive checksums come from GitHub API reads that were partly summarised; a wrong value fails safely (the file is deleted and the download reports a checksum/size mismatch). |


## Agent studio: features borrowed from Hermes Agent and Dodaios (added 2026-11-27)

Bridge package `services/python/src/jarvis_bridge/studio/`, API `/v1/studio/...`, Swift `Sources/JarvisCore/Studio/`, `Sources/JarvisOS/Studio/`.
New screens: **Agents** (Agents, Outputs, Built for you, Marketplace, Search chats, Import) and **Coding**. New Settings pages: System prompt,
Learned profile, Wake phrase, Terminal backends, Subscriptions, WhatsApp. Tests: `tests/test_studio.py` (20) and `StudioTests` (3, decodes
real bridge responses in `Fixtures/studio.json`). Last runs: Python 1302 passed, 1 known environmental failure (AddressBook), 3 skipped;
Swift 195/195; `swift build` clean. **The new screens compile but were not clicked through in the running app.**

| # | Feature | State | Evidence / limits |
|---|---|---|---|
| 1 | Coding-agent panes | Implemented; bridge tested with real git and a fake agent | Each pane = its own git worktree + branch (`<repo>/.worktrees`, listed in info/exclude). Agents: Claude Code, Codex, OpenCode, Aider, Cursor CLI when installed, plus the built-in ArjunOS agent (local model + sandboxed terminal). Local models: OpenCode/Aider via any loopback OpenAI-compatible server, Codex `--oss` and Claude Code via Ollama only; remote endpoints refused. Agents run headless (`-p`/`exec`/`run`/`--message`), so panes show live output, not a full TTY (interactive TUIs are not emulated). Diff, file editor, commit, Apply (git apply --3way into your tree) and Push/PR (gh) each need a PolicyEngine approval; push is flagged external. Real CLI runs were **not** exercised by tests. No voice-to-pane. |
| 2 | Specialist agents | Implemented; tested vs mock Ollama | Templates (researcher, writer, coder, planner), own prompt (append/replace), model, project folder, persistent chat (searchable), saved outputs, routines (routine kind `agent`, no approval-needing tools when scheduled). |
| 3 | Built for you | Implemented; tested | No model needed: own messages clustered by stems; 3× on 3 days → skill, 4 days at the same time → daily routine, a domain of ≥3 needs → agent. Proposals only; build, decline, undo. Thresholds from Dodaios, untuned for ArjunOS. |
| 4 | Outputs gallery | Implemented; tested | Specialist/routine outputs and crew reports (captured when the gallery is opened) are stored; documents, notes, research reports and workspace files are listed live. |
| 5 | Marketplace | Implemented; tested with a synthetic catalog | Community catalog in Dodaios's index format (off until allowed; https only), Git URL (https, shallow clone, hooks off) or local folder. Full preview, explicit approval; skills → drafts, agents → specialists, plugins → unapproved MCP servers with secret values blanked; uninstall. Never fetched live during tests. |
| 6 | Voice: wake phrase + hands-free | Implemented (Swift); matcher unit-tested | Custom phrase, Apple on-device recognition only (refuses when the Mac can't do it on-device), fuzzy matcher ported from Dodaios, conversation mode with follow-ups until "stop listening" or silence; never listens while speaking. **Not run with a real microphone** (needs the packaged app). Phone calls skipped: they need a paid telephony account. |
| 7 | Subscriptions via CLIs | Implemented; tested with fake CLI streams | `cli:claude` (Claude Code `--print --tools ""`) and `cli:codex` (`codex exec` read-only sandbox), off until switched on; credentials never read; treated as hosted (no computer/knowledge/vault; personal context only if shared). Not run against the real CLIs. |
| 8 | WhatsApp gateway | Implemented; Python side tested with a fake bridge | Node/Baileys bridge adapted from Hermes, installed with consent via npm; QR pairing in Settings; self-chat + allow-listed numbers only (checked in the bridge and again in Python), groups ignored; every message fenced untrusted; risky tools still wait for in-app approval; voice notes → ffmpeg → local STT. **Never paired with a real phone; the Node bridge was not run.** WhatsApp-Web bridges are unofficial. |
| 9 | Routine delivery to WhatsApp | Implemented; tested | Routine field `deliver: ["whatsapp"]`; a failed delivery never loses the notification. |
| 10 | Search past conversations | Implemented; tested | Separate FTS5 index of the app's conversation files, specialist and WhatsApp chats (rebuildable, incremental), Hermes query sanitiser + any-word fallback, optional local-model summary (hits fenced). |
| 11 | Programmatic tool use | Implemented; tested end to end on this Mac | `<script>` tag (off by default): whole script approved first, Python under Seatbelt (no network except one unix socket, writes only in its run folder), ≤20 calls, every RPC call through PolicyEngine (read-only tools registered SAFE, terminal/MCP keep their own approvals). |
| 12 | Import from other agents | Implemented; tested with a fake home folder | Claude Code, Codex CLI, Cursor, OpenClaw, Hermes: preview, pick, apply, undo. Credential files never opened, `.env` never read, secret MCP values left empty and listed. Hermes `config.yaml` MCP servers and Cursor's in-app rules are not imported. |
| 13 | Docker / SSH backends | Implemented; tested with a fake runner | Opt-in; same parsing and per-command approval; Docker: no network, cap-drop ALL, read-only root, limits; SSH: BatchMode with your keys (the bridge's minimal environment may not include `SSH_AUTH_SOCK`). Real Docker/SSH runs not exercised by tests. |
| 14 | Project context files | Implemented; tested | Hermes priority (.hermes.md → AGENTS.md chain → CLAUDE.md → .cursorrules), injection-looking files blocked, links out of the project refused, budget follows the window. |
| 15 | Learned user model | Implemented; tested | Local model only, own messages only, sensitive topics and secrets dropped, edit/pin/reject (rejected never re-inferred), daily when on. |
| 16 | Trajectory export | Implemented; tested | ShareGPT JSONL, redacted, optional system prompt. |
| 17 | System prompt | Implemented; tested vs mock Ollama | Default in `studio/prompt.py`, editable file `state/studio/system_prompt.md`, reset, per-specialist override, composed first (then context files, learned model, profile) and its size is taken off the context budget (`chat/budget.py fixed_chars`). Crew workers do not receive it. |

Image generation was not added. The Dodaios `control-api` skill was not copied.


## Round 2 (2026-11-28): vision, lightweight, WhatsApp, iPhone app

| Area | State | Evidence / limits |
|---|---|---|
| Vision without a separate vision model | Implemented; tested | Chat: pictures and scanned pages (`page_images`) go to the chosen model when it can see; otherwise the text recognised on the Mac (Apple Vision) is used with a “Read as text” note; never an error (`tests/test_attachments.py`, `test_api.py`). Crew: no vision-model routing; a worker gets pictures only if its model can see, else the OCR text (`test_crew.py`). Knowledge folders: scans read only if the knowledge model can see. Apple Vision OCR itself is not covered by an automated test. |
| Lightweight | Implemented; bridge measured | Test bridge with a fresh state, idle 20 s: **74 → 69 MB** RSS. Studio parts, the research engine and the WhatsApp gateway load on first use; background studio work waits 1 h; helper model calls use `keep_alive=1m`. App: idle polling 15 → 30 s, notifications 20 → 45 s while hidden, Crew agents' web views freed between runs. **The full app's memory was not measured** (the app was not launched during this round). |
| WhatsApp QR | Fixed; tested | The bridge announced an outdated WhatsApp web version and WhatsApp closed the connection (405) before any QR code. It now asks Baileys for the current version; a test run produced a QR code. Settings shows a plain status line (Node missing, helper not installed, connecting, failed with code). |
| iPhone app (`apps/ios`) | Implemented; compiles for iOS | Xcode project reusing `JarvisCore` (`CompanionClient`, `CompanionDashboard`, conversation store). Tabs: Home dashboard, Chats, Voice, Settings. Pairing via QR or link (private-network hosts only), streaming chats, model + shared-agent picker, auto-reconnect with backoff, voice mode (push-to-talk, hands-free, orb, interrupt; on-device or Mac Whisper; iPhone voices or Mac Piper), connection/Tailscale diagnostics. Bridge side tested (`test_companion_dashboard.py`), JSON decoding tested (`PhoneDashboardTests`). Compile-only check succeeds. **Not run on a phone or simulator yet.** |
| Tailscale (Mac) | Implemented; tested with fakes | `workspace/tailscale.py` (`/v1/tailscale`): detection (app, CLI, process), `status --json` parsing (checked against the real tailnet), start-at-launch without duplicates, fixed command catalogue; `up`/`down`/quit need PolicyEngine approval. UI: Settings → Tailscale. `test_tailscale.py`. Auto-start not yet seen in the installed app. |

## Rounds 5–8 (2026-11-28 to 2026-11-29)

Last runs: Python 1,412 passed (the known AddressBook failure deselected), Swift 223/223, iOS compiles, fixtures current.

| Area | State | Evidence / limits |
|---|---|---|
| Bridge timeouts | Implemented; tested | App waits 180 s per request (health 10 s) and shows "still working…" (`BridgeError.timedOut`) instead of "Cannot reach". Mail list cached 60 s on the bridge. |
| Mail rendering | Implemented; tested | `workspace/mail/render.py`: MIME, quoted-printable/base64 (also cut-off previews), HTML sanitiser, `cid:` images inlined; app shows HTML in a WebKit view with JavaScript off and remote images behind "Show images" (`tests/test_mail_render.py`). |
| Short background jobs | Implemented; tested vs mock Ollama | `inference/base.py task_opts()`: `think=False` + `num_predict` for Mail summary/reply/triage, research, calendar parsing and documents. Cause of the Mail "Summarize" 502: a thinking model reasoned for about 2 minutes first. Mail timeouts: summarize 150 s, reply 170 s, triage 90 s. |
| Doc pane | Implemented; edit format unit-tested, app compiled | `JarvisCore/DocEdits.swift` (SEARCH/REPLACE edit blocks), `JarvisOS/Doc/`. Opens .md/.txt (Markdown) and .docx/.rtf (rich text, saved back in place; first save keeps the original in `~/Documents/ArjunOS Docs/Originals`). New docs saved in `~/Documents/ArjunOS Docs`. |
| Calendar + Apple Notes in chat | Implemented; tested with fake AppleScript; form step checked on six local models | `tools/apple.py`: rules pick the action, dates are read in code, the model fills a flat JSON form, AppleScript gets values as arguments. Writes are additive only (`apple:calendar`, `apple:notes`, SAFE). Setting `apple_apps_enabled` (Settings → Files). Hosted models only get it when personal context is shared. **Not yet tried against the real Calendar and Notes** (needs the Automation permission in the installed app). Limits: repeats of recurring events are not listed; events can't be edited or deleted. |
| YouTube transcripts | Implemented; tested against a mocked youtube.com | `chat/youtube.py`, `POST /v1/youtube/transcript` (409 until the one-time consent `youtube_consented`), audited as `youtube:transcript`. The transcript is an attachment, re-excerpted each turn within the attachment budget (`select_excerpts(spread=True)`). **Real youtube.com not yet exercised.** Tests: `tests/test_youtube.py`, `YouTubeTests.swift`. |
| Voice: Whisper size, Piper runtime | Implemented; checked on the real Mac | Whisper sizes base.en, small.en, medium.en, large-v3-turbo, large-v3 (setting `voice_whisper_model`; falls back to the smallest installed). Piper speaks through sherpa-onnx v1.13.8 (tested in scratch; 2.x is treated as unable to run Piper). |
| Crew page | Redesigned; compiled | `Crew/CrewThread.swift`: chat-thread layout, Crew chats slide-over, Graph & panels sheet, composer with boss/worker menus and gear popover. Group and Coding tabs removed from Crew (code kept, unused). |
| Knowledge by topic + photos | Implemented; tested; topic pass run on the user's 149 notes | `knowledge/topics.py` (topic per item in batches of 25, small topics folded into the nearest big one by nomic-embed-text centroid ≥0.45, else a pick-from-list model pass; cached), `kbvault.plan(topics=)` (Topics/, one Documents/ note per file, Photos/ by month). Fair share per source and 400 items per run (`runner.py`). Photos: `Vault/PhotosExport.swift` (PhotoKit, local) + `knowledge/photos.py` (one item per day, described by the knowledge model, Apple labels fallback), off by default (`knowledge_photos`, 730 days). Chat chip from `knowledge_used`. Tests: `test_knowledge_topics.py`, `test_knowledge_photos.py`, `test_knowledge_fair_share.py`, `KnowledgeUsedTests`. Photos not yet run on a real library. |
| Meetings | Implemented; bridge checked with real whisper-cli on `say` audio | `meetings/` (bridge) and `JarvisOS/Meetings/` (call detection, mic + system audio recording, floating card, Work → Meetings). Notes by local models only; recordings deleted after transcription. Based on Atticus (MIT). Tests: `test_meetings.py`, `MeetingsTests`. **A live call has not been recorded yet.** |
| MCP on demand + weather guide | Implemented; tested | `mcp/manager.py` lazy start/idle stop, `mcp/guides.py` Open-Meteo guide (`prepare_args`, `shape_result`). Tests: `test_mcp_on_demand.py`. WhatsApp bridge runs only during scans (`test_whatsapp_on_scan.py`). |
| Voice: Kokoro Jarvis, iPhone streaming, photos | Implemented; tested; installed on the user's iPhone | `voice/kokoro.py` blend `xm_jarvis`, `voice_speed`, faster fp32 model (`tts.kokoro-multi-lang-v1_0-full`, RTF ~0.57 vs 0.91 on M1). iPhone speaks the Mac voice per sentence (`VoicePlan.readyPiece`, `VoiceController`), sends up to 4 photos (`Msg.images`). |
| Redeploy to iPhone | Implemented; compiled | `Settings/IPhoneRedeploy.swift`: shown only when the source folder has `scripts/install-iphone.sh`; runs it with `--launch`. |
| Cursor indicator crash | Workaround | `CursorIndicatorWorkaround.swift`: macOS 27.3 AppKit crash; sets `TSMLanguageIndicatorEnabled=false` for ArjunOS only. |
| Personas | Removed | Sidebar entry, `PersonasTab.swift`, `/v1/personas*`, the active persona and SOUL.md import are gone; `PersonaStore` stays only for built-in group-chat voices. |
| Sidebars | Fixed | Classic: one chevron on Work/More (`SidebarFold`), no Voice "soon" badge. Dark: no Browser row under Work. |

## 0.3.1 (2026-12-03)

| Fix | Status | Where / notes |
|---|---|---|
| Morning brief email retry | Fixed; tested | `routines/morning.py` retries an unreachable server after 30 s / 2 min / 5 min; `workspace/mail/mailbox.py` falls back SSL 465 <-> STARTTLS 587 with a 45 s timeout; `api/server.py` sends in the background. Tests: `test_morning_brief.py`. |
| Contacts crash in iMessage picker | Fixed | `knowledge/contacts.py` skips AddressBook folders macOS blocks (no Full Disk Access). |
| Personal questions sent to web search | Fixed; tested | `tools/websearch.py` `_PERSONAL` keeps "my calendar/notes/mail…" and "am I free" local. Tests: `test_websearch.py`. |
| Recent notes lookup | Fixed; tested | `tools/apple.py` `recent_notes` lists the newest Apple Notes for "my N most recent notes". Tests: `test_apple_tools.py`. |

## 0.3.0 (2026-12-02)

| Feature | Status | Where / notes |
|---|---|---|
| Morning brief | Implemented; tested; run for real once | `routines/morning.py` (calendar, reminders, unread mail incl. Apple Mail, weather, local-model AI summary), emailed to the Mail account's own address. App: `Routines/BriefCard.swift`, `MorningBriefOptions.swift`, `AgendaFeed.swift`. Tests: `test_morning_brief.py`, `MorningBriefTests`. |
| Ask your Knowledge | Implemented; tested on real notes with qwen3.5:2b | `knowledge/ask.py`, `POST /v1/knowledge/ask`; app `Vault/AskKnowledgeView.swift`. Small models sometimes skip citations. Tests: `test_knowledge_ask.py`, `KnowledgeAskTests`. |
| Meeting follow-ups | Implemented; tested; not tried with real Reminders | `meetings/followups.py`; app `Meetings/MeetingFollowUpsCard.swift`. Whole-meeting transcripts (voiced stretches only, 120 s call-end grace). |
| Context bar + Compact | Implemented; tested | `chat/compact.py`, `POST /v1/chat/compact`, `done` carries `context_window`/`context_used`; app `ContextUsageBar.swift`, `JarvisCore/ContextUsage.swift`. Tests: `test_chat_compact.py`, `ContextUsageTests`. |
| Performance pass | Implemented; profiled with `sample` | Wake-phrase restart loop (83–95% of main-thread samples) fixed in `Studio/HandsFree.swift`; CallDetector scan and Calendar EventKit reads off the main thread; notes `next_due` infinite loop fixed; Documents/Learning/Knowledge build off the event loop. |
| Connectors page | Implemented; installed on the Mac | `JarvisOS/Connectors/`: MCP + plugins + skills; suggestions from a local app-usage tally (+ Screen Time if readable). OAuth-only servers left out (no MCP OAuth yet). |
| iPhone chat sync + shared look | Implemented; installed on Mac and iPhone | Bridge `workspace/companion/chatsync.py`; app `PhoneSync.swift`, `JarvisCore/ChatSync.swift`; phone `PhoneSync.swift`, `PhoneLook.swift`, `ChatPhotos.swift`. Tests: `test_companion_sync.py`, `ChatSyncTests`. LAN connection still being finished. |
| Island (notch) assistant | Implemented; installed | `Floating/IslandView.swift`, `CompanionLook` (Pet / Island / both). |
| Knowledge activity log | Implemented; tested | `knowledge/activity.py` (JSONL, max 3000, no content; sensitive items masked), `GET /v1/knowledge/activity`, keep-anyway endpoint. |

