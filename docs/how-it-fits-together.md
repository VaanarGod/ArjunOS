# How jarvis-os (ArjunOS) fits together

Nov 27, 2026 · @Sigma

## Summary

ArjunOS (code name JARVIS OS) is a local-first AI assistant for macOS: a native SwiftUI app that launches and talks to a private Python bridge, which in turn talks to local model servers such as Ollama. The Python side is solid: I ran its full suite on a copy and got 1,208 passed, 1 failed, 2 skipped. The Swift app builds on your Mac, but its unit tests do not compile, and the packaged `dist/ArjunOS.app` is five days older than the source, so it is missing the Knowledge Graph feature.

I read the project in `~/Downloads/jarvis-os` on your Mac and changed nothing there. The folder is not a git repository. The copy synced to the project's shared files has no `services/`, `scripts/` or `docs/` folders, so I read those parts from your Mac.

## Main components

The project has five parts. The Swift app is the face; nearly all logic and safety rules live in the Python bridge.

| Part | Where | What it does |
| --- | --- | --- |
| Swift app (JarvisOS target) | `apps/macos/Sources/JarvisOS` | The UI: chat, Crew workspace, built-in browser, computer use (Accessibility, OCR, screen capture), floating pet assistant, Vault and Knowledge Graph screens, MCP screen, Settings pages |
| Swift core (JarvisCore library) | `apps/macos/Sources/JarvisCore` | Models, `BridgeClient` (HTTP + server-sent events), `BridgeSupervisor` (starts and stops the bridge), conversation store, Keychain wrapper, chat reducer |
| Python bridge (`jarvis_bridge`) | `services/python/src` | FastAPI server with about 90 `/v1` routes; about 15,000 lines across modules for discovery, inference, chat orchestration, memory, MCP, Crew, files, knowledge, Obsidian, computer use, security |
| Web renderer | `apps/macos/Web` | Offline HTML/JS shown in WebKit: `chat.html` (marked + KaTeX for markdown and math) and `graph.html` (the WebGL 3D knowledge map) |
| Scripts | `scripts/` | `doctor.sh`, `setup.sh`, `build.sh`, `test.sh`, `package.sh`, `gen_fixtures.py`, `make_icon.py` |

Inside the bridge, the main modules are:

- **discovery, inference**: find local engines (Ollama on port 11434, LM Studio on 1234, any OpenAI-compatible server) and stream from them.
- **chat**: the orchestrator that runs a turn, decides on web search, memory recall, MCP tool calls, attached files and page context.
- **memory**: SQLite with FTS5 full-text search.
- **orchestration**: Crew, where a boss model splits a job between worker models, gated by free RAM.
- **knowledge**: reads iMessage, WhatsApp, Apple Notes and chosen folders, summarizes with a local model, writes a Markdown knowledge base, and serves the graph. This folder is AGPL-3.0, ported from Sentient OS.
- **obsidian, mcp, tools, files, computer**: vault search and notes, MCP servers, web search and a sandboxed shell, file text extraction, and the plan/act/verify loop for computer use.
- **security**: secret redaction, audit log, network guard (offline mode), approval policy, path and shell guards.

## How they connect

&#91;embedded content: ArjunOS architecture · app, bridge, outside services\]

On launch, `BridgeSupervisor` picks a free loopback port and a random 32-byte token, then starts `python -m jarvis_bridge.api.server` with a minimal environment and its own PID, so the bridge exits if the app dies. It waits up to 15 seconds for `/v1/health`, retrying three times. Every later call goes over that port with the token; chat replies stream back as server-sent events.

The bridge alone talks to the outside: local model servers, MCP servers and DuckDuckGo. Offline mode makes it refuse anything that is not loopback. Its state lives in `~/Library/Application Support/JarvisOS/state`; chats are saved by the app in `.../JarvisOS/conversations`; the knowledge base defaults to `~/ArjunOS Knowledge Base`.

## How to run it

You need macOS 14 or later, Xcode 15 or later (or a Swift 5.9 toolchain), Python 3.11 or later, and optionally Ollama with a model pulled. From the project folder:

1. `scripts/doctor.sh` prints a read-only report of Swift, Python, Ollama and LM Studio.
2. `scripts/setup.sh` creates the bridge's virtualenv at `~/Library/Application Support/JarvisOS/venv` and installs the bridge into it, editable.
3. `ollama pull llama3.2:3b` (or any model). The app never downloads weights itself.
4. `scripts/package.sh --open` builds `dist/ArjunOS.app` and the DMG, ad-hoc signs them, and launches the app. The README prefers this over `cd apps/macos && swift run JarvisOS`, because a bare executable can make keyboard input unreliable.

To test: `scripts/test.sh` runs the Python tests, checks the API contract fixtures, runs the Node renderer and page-script tests, then `swift test`. You can also run `cd services/python && python -m pytest -q` alone.

Two things to know. The packaged app copies the bridge source into the bundle but still uses the Python from step 2, so `setup.sh` must have run on that Mac. There is also a second virtualenv at `services/python/.venv` that the graph patch installer uses, separate from the app's.

## Unfinished or broken

> **Update 2026-11-29:** this section is a snapshot from 27 Nov. Since then the Swift tests compile and pass (223), the app has been repackaged, and voice, routines, a setup wizard, a Knowledge sources settings page and cloud models exist. See [`implementation-status.md`](implementation-status.md).

The biggest problems are the Swift tests not compiling and a stale packaged app. Sorted by how much they matter:

| Issue | Evidence | Effect |
| --- | --- | --- |
| Swift test target does not compile | Last run in `graph_update.log` (Nov 27, 09:50) failed compiling `CodexPetTests.swift` (batched with `ClientTests.swift`). The log cut off the actual error line. | `swift test` and `scripts/test.sh` stop there; none of the Swift tests run. The app itself builds. |
| Packaged app is out of date | `dist/ArjunOS.app` was built Nov 22. Its bridge has no `/knowledge/graph` or `/knowledge/note` routes and no `knowledge/graph.py`; the Graph web files are missing from its bundle. | Opening the .app gives no working Knowledge Graph. Rerun `scripts/package.sh`. |
| One Python test fails | `test_obsidian.py::test_api_memory_sync_roundtrip`, every run. I checked: the memory file does appear in the vault, about 0.3 s later. The test checks too soon. | A timing bug in the test, not in the feature. |
| Licence statement is inconsistent | README and `pyproject.toml` say Apache-2.0; `NOTICE` says the `knowledge/` package is AGPL-3.0-only and the .app/DMG must be offered under AGPL with full source. | Matters only if you share the DMG. |
| Most Swift code never verified at runtime | `docs/implementation-status.md` says the UI, computer use and the Personal tab were only syntax-checked by the author. | Expect bugs on first real use, especially in computer use. |
| Shared-files copy is incomplete | The project's synced `jarvis-os/` has no `services/`, `scripts/`, `docs/` or Web source. | Another thread working only from that copy would miss the bridge. |

Not built yet, per the README and the app's own placeholder screens: voice (speech to text and text to speech), scheduled jobs, plugins and skills, a setup wizard, CPU/GPU and token-cost metrics, and cloud providers. The knowledge feature also lacks a settings screen for consent and choosing sources (today that is done through `PUT /v1/settings`) and has never run against a real Messages, Notes or WhatsApp database.

Smaller notes: one deprecation warning in `DesktopDriver.swift:239` (`activateIgnoringOtherApps`); the build uses Xcode beta with the macOS 27 SDK, which may be why the test code no longer compiles; `docs/implementation-status.md` is stale (it says 343 Python tests and lists computer use as missing).

## Graph patch 2 tarball

`arjunos-graph-patch-2.tar.gz` is a one-line fix to a Swift test file, and it is already installed on your Mac. I unpacked it in a scratch folder and did not run it.

- **Contents**: `README.txt`, `CHANGES.patch`, `manifest.json` (file checksums), `install.py` (installer, checker and rollback, standard library only) and one payload file, `apps/macos/Tests/JarvisCoreTests/ReducerTests.swift`.
- **The change**: line 102 of `ReducerTests.swift` wrapped JSON containing `# Hi` in a `#"..."#` raw string, and `"#` ends such a string early, so the test target could not parse. The patch switches that one line to `##"..."##`.
- **Status**: the payload is byte-identical to the file in your project (SHA-256 `8662f886…`). `graph_update.log` shows it was installed Nov 27 at 09:49, with a backup in `.graph_update_backup/20261127-094950`.
- **Did it work**: partly. That parse error is gone, but the same run then failed compiling `CodexPetTests.swift`, so Swift tests still do not build (see the table above).
- **Relation to patch 1**: patch 1 (Nov 26, 25 files) added the Knowledge Graph: `knowledge/graph.py`, three bridge routes, the `graph.html` map and the Swift Graph tab. Patch 2 only fixes a test that patch 1's test run exposed; that bug was older than patch 1.
- **Safety read**: `install.py` writes only inside the project folder, backs up what it replaces, refuses to overwrite files you changed unless you pass `--force`, and only makes network calls to a bridge it starts on 127.0.0.1. I saw nothing harmful. When run with `--tests` it also runs `swift build`, pytest and Node tests.
