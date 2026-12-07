<div align="center">

# ArjunOS
![Website](https://vaanargod.github.io/ArjunOS/)
**A local-first personal AI assistant for macOS.**
Native SwiftUI app · tested Python bridge · your models, your Mac, your data.

![macOS 14+](https://img.shields.io/badge/macOS-14%2B-000000?logo=apple&logoColor=white)
![Swift 5.9](https://img.shields.io/badge/Swift-5.9-F05138?logo=swift&logoColor=white)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![License Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue)
![Status early](https://img.shields.io/badge/status-early-orange)

[Features](#features) · [Quick start](#quick-start) · [Settings](#settings) · [Crew](#crew) · [Architecture](#architecture) · [Security](#security-model) · [Development](#development) · [Docs](#documentation)

</div>

> **Status: early.** The chat core, safety layer, memory, MCP, web search, file reading, voice, routines, the agent studio and the interface are real and have been run on a Mac. Several newer parts are tested only against stand-ins (see the status doc), and the app is signed ad hoc (not notarized). A first-run setup wizard installs the bridge's Python and packages from inside the app. Read [`docs/implementation-status.md`](docs/implementation-status.md) before trusting any claim.

---

## Features

| | |
|---|---|
| 💬 **Local chat** | Streams from models you already run: Ollama, LM Studio, llama.cpp, vLLM, or any OpenAI-compatible server. Models are discovered automatically and a default is chosen for you. |
| 👥 **Crew** | A boss model splits a job (for example, several PDFs) between small worker models. A run reads like a chat thread: your job, the boss's plan, each worker's report, questions for you, the final answer. Free RAM decides who is awake, or choose **boss sleeps, several workers at once**. |
| 🌐 **Built-in browser** | Tabs, downloads, popups, camera/mic prompts. Ask about the page you have open; it is read as the primary source. |
| 🔎 **Web search** | DuckDuckGo, no key. Asks permission first; only a short query is ever sent, never your chat. |
| ▶️ **YouTube videos** | Paste a YouTube link in the composer (or **+ → YouTube video…**) and its transcript is attached as a chip, so you can ask about the video. Asks once before contacting YouTube; works with small models (long transcripts are excerpted to fit). Switch: Settings → Web search. |
| 📅 **Calendar and Apple Notes** | "Add lunch with Sam on Friday at 1", "what's on tomorrow?", "add milk to my shopping note": the model fills a short form, the app does the rest, so it works even on small models without tool calling (for example gemma3:4b). It can add events and create, add to and read notes; it can't edit or delete events yet. Switch: Settings → Files. |
| 📄 **Doc pane** | A document beside the chat that you and the model write together. Opens .md, .txt, .docx and .rtf; Word and RTF files keep their formatting and are saved back in place (the first save keeps a copy of the original). |
| 🎙️ **Voice** | Push-to-talk and a Voice screen. Speech to text with Whisper (pick a size from Base to Large v3), Parakeet or Apple's on-device recognizer; spoken replies with Kokoro voices (the default "Jarvis" voice, a speed slider and an optional faster model), Piper, or the Mac's own voices. The first sentence is spoken while the rest is prepared. Every download asks first. |
| 🗂️ **Knowledge** | A personal knowledge base built on your Mac from your messages (iMessage, WhatsApp), Apple Notes, folders and, if you switch it on, Photos. Up to 400 items per run, 2 years back. A local model sorts everything into topics, each file gets its own note, and chat shows "Used N notes from Knowledge" when an answer drew on it. Search by meaning uses nomic-embed-text. Off until you consent. |
| 🎧 **Meetings** | Work → Meetings notices calls (off by default), records both sides, transcribes locally with Whisper and writes notes with a local model. Recordings are deleted after the transcript. |
| ☀️ **Morning brief** | A routine that emails you each morning: today's calendar, reminders, unread mail (Apple Mail accounts too) and the weather, with a short summary written by a local model. |
| ❓ **Ask your Knowledge** | Knowledge → Ask answers from your knowledge base and Obsidian vault only, with clickable sources. |
| 📏 **Context bar** | The composer shows how much of the model's context window a chat uses; "Compact conversation" folds earlier turns into a summary. |
| 🔌 **Connectors** | MCP servers, plugins and skills on one page, with suggestions based on the apps you use (counted locally). |
| 🏝️ **Island** | The floating assistant can be a pet, a notch-style island the chat tucks under, or both. |
| 🌦️ **Weather** | Through the Open-Meteo MCP server, with a built-in guide so even small models look up the place and give the real forecast. |
| 🧠 **Memory** | Say "remember …". Notes live in local SQLite (FTS5), are all listed when you open the screen, can be undone, and never store secrets. |
| 🪪 **Profile** | Tell it what to call you (asked once at first launch), set how you like answers, and write your own standing instructions. Kept tiny on purpose, see [Profile](#profile). |
| 🔌 **MCP tools** | One JSON file per server. Servers start on first use and stop after 5 idle minutes. See [`docs/mcp.md`](docs/mcp.md). |
| 📎 **Any file** | Attach a file, or just write its path in a message ("summarise ~/Documents/budget.xlsx"). Text, code, PDF, Word, Excel, PowerPoint, OpenDocument, RTF, EPUB, SQLite, archives, images (sent to models that can see them; other models get the text read on your Mac) and anything else. See [Files](#reading-any-file). |
| 📚 **Obsidian** | Connect a vault so the model can search it and add notes to its own folder. It never edits your notes. |
| 🐾 **Floating assistant** | A pet and mini chat above your other windows, opened with a global shortcut. Supports Codex-format pets. |
| 🖥️ **Sandboxed terminal** | A short allow-list of commands, each run only after you approve it. |
| 📝 **Create files** | "Create a markdown file about cats" writes into the workspace folder and never overwrites. |
| 🧮 **Rich answers** | Markdown, tables, code with Copy, and math (KaTeX), all rendered offline. |

## Agent studio

Features borrowed from [Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT) and Dodaios (Apache-2.0), see [`NOTICE`](NOTICE) and [`docs/implementation-status.md`](docs/implementation-status.md):

| | |
|---|---|
| 🧑‍💻 **Coding** | Panes running Claude Code, Codex, OpenCode, Aider or the built-in agent, each in its own git worktree. The bridge side is in place, but the screen is hidden for now (it used to be a Crew tab). |
| 🧑‍🔬 **Agents** | Specialist agents with their own chat, prompt, routines and saved outputs; an Outputs gallery; “Built for you” suggestions; a marketplace (catalog, Git URL or folder, always previewed); search across all past chats with export for fine-tuning; import from Claude Code, Codex, Cursor, OpenClaw and Hermes. |
| 📝 **System prompt** | A strong default you can edit or reset (Settings → System prompt), project context files (AGENTS.md, CLAUDE.md, .hermes.md, .cursorrules) and a learned, editable profile. |
| 🎙️ **Wake phrase** | Your own phrase and hands-free conversation, on-device only (Settings → Wake phrase). |
| 💬 **WhatsApp** | Chat from WhatsApp with the same memory; off by default, QR pairing, only your own chat/numbers (unofficial bridge). Routines can deliver there. |
| 🔑 **Subscriptions** | Use the Claude Code / Codex apps you are already signed in to as models. |
| 🐳 **Terminal backends** | Run approved commands in Docker or over SSH, and let the model run one approved multi-tool script. |

## Quick start

**Requirements:** macOS 14+, Xcode 15+ (or a Swift 5.9 toolchain), Python 3.11+. Optional: [Ollama](https://ollama.com) or another local model server.

```bash
git clone <this repo> && cd jarvis-os
scripts/doctor.sh        # read-only environment report
scripts/setup.sh         # creates the bridge virtualenv and installs it
cd apps/macos && swift run JarvisOS
```

Install a model yourself; ArjunOS never downloads weights on its own:

```bash
ollama pull llama3.2:3b
```

ArjunOS checks `127.0.0.1:11434` every few seconds, lists the models you have, and selects one automatically. Change it from the model menu in the composer.

### Build the app (.app + .dmg)

```bash
scripts/package.sh              # dist/ArjunOS.app and dist/ArjunOS-<version>.dmg
scripts/package.sh --open       # ...and launch it
scripts/package.sh --install    # ...and copy it to ~/Applications
```

The app is ad-hoc signed for local use, not notarized. If macOS blocks it on another Mac, right-click → Open. Prefer the packaged app over `swift run`: a bare executable is not a real app bundle, which can make keyboard input unreliable.

If the bridge fails to start the app stays usable and shows the reason (**Settings → Diagnostics → Restart**).

## Settings

Settings has a list on the left and **one page per feature** on the right. Every choice uses the same rows, switches and dropdowns.

| Group | Page | What it controls |
|---|---|---|
| Assistant | **Profile** | What to call you, pronouns, language, time zone, answer style, your own instructions, and a live token meter. |
| | **General** | The assistant's display name. |
| | **Floating assistant** | Display mode, shortcut, screen sharing for the mini chat, pet look, size, opacity, position. |
| Assistant | **Appearance**, **System prompt**, **Wake phrase** | Classic or Dark window design; the assistant's standing instructions and project files; your own wake phrase. |
| Abilities | **Web search** | Permission, when to search (Automatic / When I ask / Never), results per search, a test button, and **YouTube videos** (read transcripts of pasted links). |
| | **Browser** | Reading the open page, how much page text the model gets, OCR, links, clearing browsing data. |
| | **Computer use** | Letting a local model operate the browser and, if you allow it, other Mac apps. |
| | **Files** | Creating files, the workspace folder, how much attached-file text is read per answer, and **Calendar and Notes** (let the assistant add events and use Apple Notes). |
| | **Terminal** | The command sandbox, Node status, a sandbox self-test, and where commands run (this Mac, Docker or SSH). |
| Knowledge | **Memory & learning** | Whether saved memories are used, automatic learning, and the profile learned from your chats. |
| | **Knowledge** | Your Obsidian vault, and which messages, notes, folders and photos the personal knowledge base may read, how far back, and how many items per run. |
| App | **Cloud models & subscriptions**, **Remote access**, **WhatsApp** | Optional hosted models with your own key (OpenAI, Anthropic, Google Gemini and others; paste the key in Cloud models) or subscription; pairing the iPhone app (plus **Redeploy to iPhone** on the developer's own Mac); chatting from WhatsApp. All off until you set them up. |
| | **Privacy**, **Downloads** | Offline mode; models and tools downloaded with your consent. |
| | **Diagnostics & system** | Bridge status and restart, Python path, engines, logs, state folder, and **Run setup again**. |
| | **About** | The app and bridge versions. |

The Voice screen (sidebar → More → Voice) holds the speech settings, including the Whisper size.

## Crew

Crew is the multi-model workspace. You give the **boss** a job; it hands each piece to a **worker**.

The page reads like a chat thread. Type the job in the composer at the bottom, pick the boss (crown) and workers (people icon), and press **Start** (⌘Return). The gear holds memory, review and how the work is split. **Crew chats** opens past runs in a slide-over, and **Graph & panels** opens the agent graph and each agent's own chat, browser and terminal.

1. Attach files (drag them in) and say what you want.
2. The boss splits the work, one file per worker. Scanned pages go as pictures to a worker whose model can see them, and as text recognised on your Mac to any other worker.
3. Workers can ask the boss questions, share facts with the team, read each other's reports and browse the web in their own panel.
4. If a worker gets stuck the boss tries to fix it; if that fails, you choose to retry with new instructions or skip it.
5. **Free RAM decides who is awake.** Plenty of memory: everyone runs together. Less: workers take turns. Very little: one model at a time.

Workers default to the smallest installed model that can do the job.

**How workers share memory** (Crew → gear → Memory):

| Choice | What happens |
|---|---|
| Automatic | The most capable arrangement that fits your free memory. |
| Boss and several workers at once | Everything stays loaded. Needs the most memory. |
| Boss awake, one worker at a time | The boss stays loaded; workers take turns. |
| **Boss sleeps, several workers at once** | The boss model is unloaded while up to *N* workers run in parallel. It wakes (the workers pause after their current step) to answer a question, review reports and write the final answer. Fast on a tight Mac. |
| One model at a time | Slowest, least memory. |

## Reading any file

Write a path in your message and the file is read for you: `~/Documents/Q3 deck.pptx`, a quoted path with spaces, a `file://` link, `Downloads/data.csv`, or a folder (you get a listing). Drag-and-drop and the file picker accept any type too.

| Type | What the model gets |
|---|---|
| Text, code, CSV, JSON, logs, HTML | The text. A huge log is read as its start and end. |
| PDF, Word (.docx), Excel (.xlsx/.xlsm) | Text, headings, tables, every sheet. |
| PowerPoint (.pptx) | Slides in deck order: titles, text, tables, speaker notes, picture descriptions. |
| OpenDocument, RTF, EPUB | The text. |
| SQLite, property lists | Schema, row counts and sample rows; the contents as JSON. |
| Zip and tar archives | A listing plus the text files inside (never unpacked to disk). |
| Old .doc / .xls / .ppt | Best-effort text pulled out of the binary, clearly labelled as approximate. |
| Images, scans | Sent as pictures to a model that can see them (PNG, JPEG, GIF, WebP, scanned PDF pages); for other models the text in them is recognised on your Mac (Apple Vision) and a small “Read as text” note is shown. |
| Anything else | What it is, its size, and a sample of any readable text inside, never presented as its real content. |

Safety: only paths **you type** are read (never ones found in a web page, file or tool result), the content is fenced as untrusted data, you are told exactly what was read, and at most six files are read per message. **Credential stores are never read**: SSH and cloud keys, keychains, browser logins and any file containing a private key, because if a document tricked the assistant, those are the secrets that could leak. Turn the whole feature off in Settings → Files.

## Architecture

```
┌──────────────────────────── macOS ────────────────────────────┐
│  ArjunOS.app  (SwiftUI)                                        │
│   UI · conversations (JSON files) · Keychain wrapper           │
│        │  http://127.0.0.1:<random port>   (loopback only)     │
│        │  Authorization: Bearer <random per-launch token>      │
│        ▼                                                       │
│  jarvis_bridge  (Python, FastAPI)                              │
│   discovery → providers → orchestrator → tools                 │
│   memory · MCP · crew · files · settings · audit               │
│        ▼                    ▼                    ▼             │
│  Ollama / OpenAI-    MCP servers          DuckDuckGo           │
│  compatible (local)  (stdio or HTTPS)     (queries only)       │
└────────────────────────────────────────────────────────────────┘
```

Swift gives a native app; Python has mature libraries for PDFs, SQLite FTS and HTTP. The seam is a versioned local HTTP API (`/v1/...`). The app owns exactly one child process (the bridge), starts it with a minimal environment, and stops it on quit.

```
apps/macos/        Swift package: JarvisCore (models, client) + JarvisOS (UI) + tests
  Sources/JarvisOS/Settings/   the Settings pages and their shared components
  Sources/JarvisOS/Crew/       the Crew workspace
services/python/   the bridge (jarvis_bridge) and its tests
scripts/           doctor, setup, build, package, test, fixture generation
docs/              architecture decisions, security, MCP, status
```

## Profile

The first time you open ArjunOS it asks one question: **what should I call you?** The answer is saved to your profile and becomes the first memory (visible and editable in Memory). Nothing is read from macOS.

**Settings → Profile** adds optional details (full name, pronouns, language, time zone, what you do), answer style dropdowns (directness, formality, length, humor, emojis, feedback) and a box for your own standing instructions, which works as your system prompt.

All of it is context sent with every message, so it is built to be cheap:

- **Terse lines, not prose.** A typical profile compiles to about 40 to 70 tokens. Fields left empty, and choices like "Balanced", add nothing.
- **Hard limits.** Each field has a maximum, and the whole block is capped at 1,600 characters (about 400 tokens). The page shows a live meter and the exact text that is sent.
- **Sent first, byte-identical every turn.** Engines that reuse the already-processed start of a prompt (Ollama, llama.cpp) compute it once per chat. Per-message extras such as recalled memories come after it.
- **No double-spending.** The name memory is not injected again when the profile already says it, and it does not switch on the recall tool by itself.
- **Stays out of the way.** It is never written into saved chats, and Crew workers and memory-rewriting calls never receive it. One switch turns it off without deleting anything.

## Performance

ArjunOS is built to stay quiet when you are not using it.

- **One web engine for all messages.** Rendered answers share a single WebKit process instead of starting one per message.
- **Calm streaming.** Replies are built off to the side and shown about 14 times a second, and the sidebar no longer redraws on every token.
- **Fast launch.** The chat list loads headers only (cached after the first launch). A chat's messages are read when you open it, and saved off the main thread. Searching message text runs in the background.
- **Background animation that sleeps.** The drifting background runs at 5 fps and stops when the window is hidden or covered, when ArjunOS is not frontmost, in Low Power Mode, or with Reduce Motion on.
- **Polite polling.** Engine discovery is quick only while no model is connected, relaxed once one is, and slower when the window is hidden. Opening the window triggers one immediate catch-up.
- **Browser reading backs off.** If a page keeps looking the same, background reads space out (4 s up to 32 s) and pause while the app is in the background. Sending a message always reads the page fresh.
- **Wake phrase without a busy main thread.** Listening restarts only for the current listener, with a back-off on errors (an endless restart loop used to keep the main thread 83–95% busy).
- **Pages that switch lightly.** A short fade between pages, Calendar data loaded in the background, lazy lists, and decorative animations that pause when ArjunOS isn't frontmost.

## Security model

- **Loopback only.** The bridge listens on `127.0.0.1` with a per-launch bearer token. **Offline mode** makes it refuse every non-loopback endpoint.
- **One approval per action.** Approvals cover a single tool call with its exact arguments, expire after 5 minutes and can't be reused.
- **Terminal sandbox.** Commands are parsed into an argument list and never reach a shell. `node` also runs under macOS Seatbelt (no network, no spawning programs, no deleting files, no writing outside the workspace). Allowed: `node`, `ls`, `cat`, `pwd`, `echo`, `mkdir`, `touch`, `head`, `tail`, `wc`. Never allowed: `sudo`/`su`, `rm`, pipes, redirects, `&&`. Known gap: JavaScript can overwrite files *inside* the workspace.
- **Untrusted pages.** Page text is fenced as data, and while a page is in context the terminal and external tools are switched off.
- **Secrets stay out.** API keys and anything that looks like a secret are never saved to memory or mirrored to Obsidian.
- **Resilience.** Heartbeat every 5 s; a stalled reply is stopped after 90 s with a clear error.

Details: [`docs/security.md`](docs/security.md).

## Where your data lives

| What | Path |
|---|---|
| State (memory, profile, audit) | `~/Library/Application Support/JarvisOS/state` |
| Conversations | `~/Library/Application Support/JarvisOS/conversations/*.json` |
| Workspace (created files, terminal) | `…/state/workspace` |
| Bridge virtualenv | `~/Library/Application Support/JarvisOS/venv` |

Back up by copying that folder. Uninstall by deleting it.

## Development

```bash
scripts/test.sh                              # everything that can run on this machine
cd services/python && python -m pytest -q    # bridge tests only
cd apps/macos && swift test                  # Swift tests
cd apps/macos/Web && npm test                # markdown / math renderer
```

`scripts/test.sh` also checks that the API contract fixtures are current (`scripts/gen_fixtures.py --check`). Parts that need Node or Swift are skipped with a message when those tools are missing.

## Documentation

| | |
|---|---|
| [`docs/implementation-status.md`](docs/implementation-status.md) | What is verified, mocked, unbuilt or missing |
| [`docs/security.md`](docs/security.md) | Threat model and safeguards |
| [`docs/mcp.md`](docs/mcp.md) | Adding MCP servers |
| [`CHANGELOG.md`](CHANGELOG.md) | What changed in each version |
| [`docs/integration-matrix.md`](docs/integration-matrix.md) | Supported engines and tools |
| [`docs/architecture-decisions/`](docs/architecture-decisions) | ADRs |

## iPhone app

`apps/ios` is a native iPhone companion (chats, model picker, voice mode with the Mac's Jarvis voice and photos you can ask about) that talks to the Remote access server on your Mac over your Wi-Fi or Tailscale, never through a cloud service. Install it from Xcode with a free Apple ID: see [`apps/ios/README.md`](apps/ios/README.md).

## Roadmap

Not built yet: notarized releases, the iPhone app in the App Store, editing or deleting calendar events from chat, and measured real-model quality for the newer agent features.

## License

[Apache-2.0](LICENSE). See [`NOTICE`](NOTICE) for third-party terms, including Piper's GPL.


## Computer use

A local model can operate the built-in browser and, if you switch it on, other Mac apps: it plans several steps at once, the app performs and verifies them, and it only asks the model again when something unexpected happens. Off by default; asks before anything consequential. See [docs/computer-use.md](docs/computer-use.md).

Manual checklist (needs a Mac; the Swift side has not been compiled or run by the author):

1. `swift build` and `swift test`; fix any compile errors in `Sources/JarvisOS/Computer/`.
2. Settings, Computer use: turn on, enable the desktop, grant Accessibility (and optionally Screen Recording). Rebuilding the ad-hoc signed app may reset the grant.
3. Composer, Computer, "Operate my Mac": "Open Finder, locate my Xcode projects, and show me the results". Expect an approval to control Finder, then the steps, then a summary.
4. Press Control-Option-Escape mid-task: the task must stop and the orange frame disappear.
5. Browser mode: "go to example.com and tell me the heading". Expect the private browser in the pane.
6. Try to make it open Terminal, type into a password field, or click Place order: each must be refused or ask.
