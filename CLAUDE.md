# ArjunOS: instructions for Claude

Local-first personal AI assistant for macOS: a SwiftUI app (`apps/macos`), a Python FastAPI bridge on loopback
(`services/python/src/jarvis_bridge`), an iPhone companion (`apps/ios`) and a website (`website`).

## Context discipline
* At the start of a session, read `.claude/SESSION_STATE.md` if it exists, and nothing else until needed.
* Don't explore the codebase broadly. Search with grep/glob first, then read only the specific files or line ranges you need.
* Never read `node_modules`, build output, lockfiles, generated files, large data/fixture files, or logs in full.
* Keep command output short: use quiet/silent flags, `head`/`tail`, `grep -l`, and run only the tests relevant to the change.
* Use subagents for broad research or multi-file investigation, and return only a concise summary.
* Don't re-read files already read this session unless they changed.
* Keep replies short. Don't repeat code back unless asked.
* Update `.claude/SESSION_STATE.md` after finishing each meaningful step.

## Architecture (short)
- The app owns one child process, the bridge, reached at `http://127.0.0.1:<random port>/v1/...` with a per-launch bearer token.
- Bridge: discovery → providers → chat orchestrator → tools; every tool call goes through `security/policy.py` (PolicyEngine).
- Swift: `JarvisCore` (models, `BridgeClient*`, also builds for iOS) and `JarvisOS` (UI). Both window designs route screens through `SectionContent` in `RootView.swift`.
- Settings is a separate window (`Settings/SettingsWindow.swift`), one page per feature (`SettingsSection` in `Settings/SettingsView.swift`).

## Where to look
- Full folder map, feature wiring and history: `docs/BUILD_NOTES.md` (local only, git-ignored). Read it before reading code.
- What is verified vs mocked: `docs/implementation-status.md`. Security model: `docs/security.md`. MCP: `docs/mcp.md`.
- Agent studio (system prompt, agents, coding panes, WhatsApp, marketplace…): `services/python/src/jarvis_bridge/studio/` and `apps/macos/Sources/JarvisOS/Studio/`; see BUILD_NOTES "Agent studio". The coding-pane screen and Crew's Group chat are kept in code but not shown.
- Knowledge: `knowledge/` (runner fair share, `topics.py`, `photos.py`, `kbvault.py`); app `Vault/` (PhotosExport) and `Settings/KnowledgeSourcesPage.swift`. Meetings: bridge `meetings/`, app `JarvisOS/Meetings/`.
- MCP: lazy start/idle stop in `mcp/manager.py`; per-server guides (Open-Meteo weather) in `mcp/guides.py`.
- Voice: `voice/kokoro.py` (Jarvis blend, speed), `voice/engines.py`; iPhone voice in `apps/ios/Sources/ArjunPhone/VoiceController.swift`. Redeploy button: `Settings/IPhoneRedeploy.swift`.
- Chat extras: Calendar/Apple Notes `tools/apple.py`; YouTube transcripts `chat/youtube.py` + `JarvisOS/YouTubeAttach.swift`; Doc pane `JarvisOS/Doc/`; Crew page `Crew/CrewThread.swift`.
- iPhone app: `apps/ios/README.md`. Crew: `docs/crew-splitting.md`. Computer use: `docs/computer-use.md`.

## Commands
```bash
cd services/python && "$HOME/Library/Application Support/JarvisOS/venv/bin/python3" -m pytest -q -p no:cacheprovider --basetemp=../../.borrowed-src/scratch/pytest tests/<file>.py
cd apps/macos && swift build          # and: swift test
scripts/install-iphone.sh --launch   # build + install on the paired iPhone (needs the user's typed OK)
xcodebuild -project apps/ios/ArjunPhone.xcodeproj -scheme ArjunOS -destination 'generic/platform=iOS Simulator' build   # compile only
"$HOME/Library/Application Support/JarvisOS/venv/bin/python3" scripts/gen_fixtures.py --check
cd website && npm run build
```
Known failure: `test_http_chats_picker_and_source_check_report_problems_plainly` (macOS blocks AddressBook; environmental).
Set `TMPDIR=<repo>/.borrowed-src/scratch/tmp` so nothing is written outside the repo.

## Conventions
- New UI in new files; keep existing public names stable. Use `Theme` tokens and `.liquidGlass(in:)` (it turns flat in the Dark design).
- Lightweight: no new always-running timers or animations; lazy lists; optional subsystems load on first use and stay off until switched on.
- Anything network-facing is off by default and asks for consent; outside text (pages, files, messages, tool output) is fenced with `wrap_untrusted`.
- New tools register a risk tier with PolicyEngine; risky actions need a per-action approval.
- Tests: Python in `services/python/tests`, Swift in `apps/macos/Tests/JarvisCoreTests` (decode real bridge JSON from `Fixtures/`).
- Copied/adapted third-party code gets an SPDX header and a "Copied/adapted from <project> <path>" line, plus NOTICE and `LICENSES/`.

## Never
- Never commit, push, reinstall the Mac app (`scripts/package.sh --install`) or install on a phone without the user's typed OK in the thread.
- Never launch ArjunOS, the iOS Simulator or the iPhone app without being asked.
- Never use cloud services or write outside `jarvis-os` (scratch: `.borrowed-src/scratch/`).
- Never edit an existing file without a backup in `.borrowed-backups/<round>-<timestamp>/<same path>` (`.borrowed-src/scratch/bk.sh`).
- Never force-push; never import or log secrets; never add image generation.
