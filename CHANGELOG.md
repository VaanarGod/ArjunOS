# Changelog

All notable changes to ArjunOS. One version number covers the Mac app, the iPhone app and the bridge.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/). To release: add notes under **Unreleased**, run
`scripts/version.sh bump patch|minor|major`, commit, then `scripts/version.sh tag`.

## [Unreleased]

## [0.3.1] - 2026-12-03

### Fixed
- Morning brief email: a mail server that can't be reached is tried again (after 30 s, 2 min and 5 min), a stalled SSL/STARTTLS connection falls back to the other port, and the retries run in the background so the brief is saved right away.
- iMessage chat picker no longer fails when macOS blocks the Contacts folder; names are simply left out.
- Questions about your own data ("my calendar", "my notes", "am I free…") are answered by local tools and never sent to web search automatically.
- "Show my most recent notes" lists the newest Apple Notes instead of searching for the words "recent notes".

## [0.3.0] - 2026-12-02

### Added
- Connectors page (replaces "MCP Servers"): MCP servers, plugins and skills in one place, with suggestions from a local tally of the apps you use (switch it off on the page).
- iPhone: chat history syncs both ways with the Mac, the phone's look follows the Mac's Appearance (design and black tint), and photos can be sent from the chat screen.
- Floating assistant: choose Pet, Island (a notch-style bar the chat tucks under) or both; the island has a close button and "Keep Open".
- Knowledge activity log: "See what was kept and skipped" shows each item's source, date and reason (never message content), with "Keep it anyway".
- Morning brief: a routine that emails you each morning a summary of today's calendar, reminders, unread mail (Apple Mail accounts too) and the weather, with a short AI summary written by a local model.
- Knowledge → Ask: ask a question and get an answer drawn only from your knowledge base and Obsidian vault, with clickable sources.
- Meeting follow-ups: a finished meeting shows its action items; the ones you tick are added to Reminders when you press Add. Whole meetings are transcribed, long silences included.
- Chat context bar: the composer shows how much of the model's context window the chat uses, and "Compact conversation" folds earlier turns into a short summary.
- Settings → Appearance: a True Black tint for the Dark design.
- Work → Meetings: notices calls (off until you switch it on), records your mic and the other side, transcribes on the Mac with Whisper and writes notes with a local model only. Recordings are deleted once the transcript is made.
- Knowledge is organised by topic: a local model names a topic for each item and folds small topics into the nearest big one (with the nomic-embed-text embedding model when installed). Each file gets its own note, topics replace the old timeline, and every note links to its topics.
- Photos in Knowledge (off by default): the app reads your Photos library on the Mac (no cloud), and each day's photos are described by the knowledge model (qwen3.5:2b can see), with Apple's on-device labels and text as a fallback. Screenshots are skipped.
- Chat shows "Used N notes from Knowledge" when an answer drew on your knowledge base.
- Images in voice mode on the iPhone: take or pick up to 4 photos and ask about them.
- iPhone replies are spoken with the Mac's Kokoro "Jarvis" voice by default, sentence by sentence, so speech starts sooner.
- Kokoro "Jarvis" voice (a mix of two British voices), a speed slider, and an optional faster voice model (about 350 MB).
- Settings → Remote access → Redeploy to iPhone, shown only on the owner's Mac where the source folder and `scripts/install-iphone.sh` exist.

### Changed
- "Seeing screen" captures the whole display the chat is on, leaving out ArjunOS's own windows.
- Dark design: the right-hand inspector is gone (approvals show as a banner in the chat), and the composer no longer covers the last reply.
- Mail AI actions retry twice on a busy or unavailable model and explain failures plainly.
- Switching pages uses a shorter, lighter fade; the Calendar page loads events in the background and reuses one Calendar connection.
- Fewer redraws: background checks only update the screen when something changed, decorative animations pause when ArjunOS isn't frontmost, the pet face runs at a lower frame rate, and the Memory and Crew lists load lazily.
- Documents, Learning and Knowledge builds no longer hold up other requests while they read files.
- Knowledge scans cover up to 400 items per run (was 150) and look back 2 years of messages and photos by default, and every source gets a fair share of each run so folders are no longer crowded out by chats.
- MCP servers start on first use and stop after 5 minutes idle (set `"keep_running": true` to keep one always on); their tool lists are cached so models still see them.
- WhatsApp's connection runs only during knowledge scans unless you choose "Stay connected all the time".

### Fixed
- Squashed Tailscale and pairing buttons in Settings → Remote access.
- Pictures sent without text, and pasted images for models that can't see (read as text instead).
- The whole app could lag (Settings especially) while the wake phrase was on: a cancelled listener restarted the microphone in an endless loop on the main thread.
- A repeating monthly or yearly note dated on day 1–27 could freeze the bridge; the Notes list also rewrote its file on every load.
- Deleted notes stayed in Knowledge search after a forced refresh.
- Calendar/Notes scripts that timed out were left running.
- Morning brief fixes: Apple Mail timeout, promotional and mass-mail senders, "City ST" weather places, calendar accounts added after launch, and a laggy Routines page.
- Weather answers: small models no longer make up a forecast. ArjunOS now has a built-in guide for the Open-Meteo server that fills in the place's coordinates and turns the forecast into plain dated lines.
- When a model went silent after using a tool, the chat now asks it once more for an answer instead of showing nothing.
- A macOS 27.3 crash in the text-input cursor indicator (ArjunOS turns that indicator off for itself only).

## [0.2.0] - 2026-11-30

### Added
- Setup asks what to call your assistant; the name is used across the app and the assistant introduces itself by it (the app in Applications keeps its name and icon).
- Optional Voice step in setup: speech input (Whisper) and spoken replies (Kokoro), with sizes shown first, pause, resume and skip.
- Settings → Diagnostics → Run setup again goes through the whole setup; finished steps are skipped.
- Answer speed (tokens per second) and a Read aloud button next to Regenerate.
- Edit and Copy under your own messages in the Dark design (and a visible edit pencil in the Classic design).
- Settings → Voice → Whisper on this Mac: lists every Whisper program, model, Python package and app found, with sizes and Show in Finder.
- Settings → About → Update log.
- Settings → About → Updates: check GitHub Releases for a newer version (by hand, or daily if you switch it on), download it with a SHA-256 check and open the disk image.
- Calendar and Apple Notes from chat: add events, list what's on, create, add to and read notes. The model only fills a short form, so it works on small models without tool calling (such as gemma3:4b). Switch in Settings → Files. Events can't be edited or deleted yet.
- YouTube transcripts in chat: paste a link (or + → YouTube video…) and the transcript is attached as a chip; asks once before contacting YouTube. Switch in Settings → Web search.
- Doc pane: a document beside the chat that you and the model write together; opens .md, .txt, .docx and .rtf and saves Word/RTF back in place.
- Whisper size picker on the Voice screen (Base to Large v3).
- Mail renders real messages (MIME, quoted-printable, HTML with remote images off until you ask).
- Marketing website.
- First-run setup wizard: permissions, Python and the bridge's packages, safe to run again from Settings → Diagnostics.
- One version number for every part of ArjunOS (`VERSION`, `scripts/version.sh`), this changelog, and Settings → About.
- Setup wizard: resumes after a quit, downloads Ollama and the Qwen3.5 2B model with progress and pause, checks that everything really runs before finishing, keeps a setup log, and asks for Local network.
- Computer use with CUA, one approved step at a time, and browser reading.
- Agent studio: system prompt and project files, learned profile, coding panes in git worktrees, where commands run (this Mac, Docker or SSH), subscriptions through Claude Code or Codex, wake phrase.
- Vision fallback: pictures go to models that can see; others get on-device text from the picture.
- WhatsApp chat (off until set up).
- iPhone companion app that pairs with the Mac over home Wi-Fi or Tailscale.
- iPhone app upgrade: dashboard (connection, active model and agent, Mac services, activity, recent chats), Mac-style Dark design,
  automatic reconnection, voice mode with an animated orb (push-to-talk, hands-free conversation, interrupt, Mac Whisper/Piper or
  iPhone speech and voices), shared agents (instructions only, no tools), connection and Tailscale diagnostics.
- Tailscale on the Mac: Settings → Tailscale shows status and tailnet devices, starts the Tailscale app when ArjunOS opens (never twice),
  and runs a fixed set of commands that are shown first; connect, disconnect and quit ask for approval each time.
- Remote access: "Show my agents and activity on paired phones" (off by default).

### Fixed
- The Dark design's "Go to or ask…" (⌘K) palette crashed the app when opened.

### Changed
- Setup buttons use the same glass style as the rest of the app.
- The app is signed with a stable certificate when one is available, so macOS remembers its permissions across reinstalls.
- Crew page redesigned as a chat thread: job, boss plan, worker report cards, questions and the final answer, with the composer at the bottom. Crew chats open as a slide-over; the graph and agent panels open in a sheet.
- Short background jobs (Mail summaries, triage, research, calendar parsing, documents) turn off model "thinking" and cap the reply length, and Mail allows longer timeouts.
- The app waits up to 180 s for the bridge (was 30 s) and says "still working" instead of "cannot reach".
- Piper voices use sherpa-onnx v1.13.8 (2.x dropped what Piper needs); the app offers the runtime again.

### Removed
- Personas (sidebar entry, routes and persona picker).
- Group and Coding tabs in Crew (the code is kept but not shown).
- Browser row from the Work group in the Dark sidebar (the Classic sidebar keeps its Browser row).

### Fixed
- Mail "Summarize" failing with a 502 on thinking models.
- Doubled disclosure arrows on Work and More in the Classic sidebar.
- Spoken replies silently falling back to the Apple voice.

## [0.1.0] - 2026-11-11

First public build (GitHub release "ArjunOS 0.1.0").

### Added
- macOS app (SwiftUI) with a separate Settings window.
- Local Python bridge on loopback with a per-launch token: finds local models (Ollama and OpenAI-compatible servers), chat, memory, MCP and tools, with every tool call checked by the policy engine.

[Unreleased]: https://github.com/VaanarGod/ArjunOS/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/VaanarGod/ArjunOS/releases/tag/Latest
