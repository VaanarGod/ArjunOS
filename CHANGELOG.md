# Changelog

All notable changes to ArjunOS. One version number covers the Mac app, the iPhone app and the bridge.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and versions follow
[Semantic Versioning](https://semver.org/). To release: add notes under **Unreleased**, run
`scripts/version.sh bump patch|minor|major`, commit, then `scripts/version.sh tag`.

## [Unreleased]

### Added
- Computer use with CUA, one approved step at a time, and browser reading.
- Agent studio: system prompt and project files, learned profile, coding panes in git worktrees, where commands run (this Mac, Docker or SSH), subscriptions through Claude Code or Codex, wake phrase.
- Vision fallback: pictures go to models that can see; others get on-device text from the picture.
- WhatsApp chat (off until set up).
- iPhone companion app that pairs with the Mac over home Wi-Fi or Tailscale.
- Marketing website.
- First-run setup wizard: permissions, Python and the bridge's packages, safe to run again from Settings → Diagnostics.
- One version number for every part of ArjunOS (`VERSION`, `scripts/version.sh`), this changelog, and Settings → About.

## [0.1.0] - 2026-11-11

First public build (GitHub release "ArjunOS 0.1.0").

### Added
- macOS app (SwiftUI) with a separate Settings window.
- Local Python bridge on loopback with a per-launch token: finds local models (Ollama and OpenAI-compatible servers), chat, memory, MCP and tools, with every tool call checked by the policy engine.

[Unreleased]: https://github.com/VaanarGod/ArjunOS/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/VaanarGod/ArjunOS/releases/tag/Latest
