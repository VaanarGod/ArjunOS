export const APP_NAME = 'ArjunOS'
export const APP_VERSION = '0.3.1'
export const APP_STATUS = 'Early build'
export const MIN_MACOS = 'macOS 14 (Sonoma) or later'
export const LICENSE = 'Apache-2.0'

export const REPO_URL = 'https://github.com/VaanarGod/ArjunOS'
export const API_URL = 'https://api.github.com/repos/VaanarGod/ArjunOS'
export const RELEASES_URL = `${REPO_URL}/releases`
export const DOCS_URL = `${REPO_URL}/tree/main/docs`
export const LICENSE_URL = `${REPO_URL}/blob/main/LICENSE`
export const DOWNLOAD_URL = `${REPO_URL}/releases/latest/download/ArjunOS-${APP_VERSION}.dmg`

export const techStack = [
  { label: 'macOS 14+', value: 'Native SwiftUI app' },
  { label: 'Swift 5.9', value: 'JarvisCore · JarvisOS' },
  { label: 'Python 3.11+', value: 'FastAPI bridge' },
  { label: 'Apache-2.0', value: 'Open source' },
] as const

export const features = [
  { id: 'local-chat', title: 'Local chat', description: 'Streams from models you already run: Ollama, LM Studio, llama.cpp, vLLM, or any OpenAI-compatible server. Models are discovered automatically and a default is chosen for you.', status: 'Implemented', icon: 'MessageSquare' },
  { id: 'crew', title: 'Crew', description: 'A boss model splits a job between small worker models, each with its own browser panel. Free RAM decides who is awake.', status: 'Implemented', icon: 'Users' },
  { id: 'browser', title: 'Built-in browser', description: 'Tabs, downloads, popups, camera/mic prompts. Ask about the page you have open; it is read as the primary source.', status: 'Implemented', icon: 'Globe' },
  { id: 'web-search', title: 'Web search', description: 'DuckDuckGo, no key required. Asks permission first; only a short query is ever sent.', status: 'Implemented', icon: 'Search' },
  { id: 'memory', title: 'Memory', description: 'Say "remember …". Notes live in local SQLite (FTS5), are all listed when you open the screen, can be undone, and never store secrets.', status: 'Implemented', icon: 'Database' },
  { id: 'profile', title: 'Profile', description: 'Tell it what to call you, set how you like answers, and write your own standing instructions.', status: 'Implemented', icon: 'UserRound' },
  { id: 'mcp', title: 'MCP tools', description: 'The Connectors page: MCP servers, plugins and skills in one place, with suggestions based on the apps you use (counted on your Mac). Servers start on first use.', status: 'Implemented', icon: 'Plug' },
  { id: 'files', title: 'Any file', description: 'Attach a file, or just write its path in a message. Reads PDF, Word, Excel, PowerPoint, SQLite, archives, images.', status: 'Implemented', icon: 'FileText' },
  { id: 'obsidian', title: 'Obsidian', description: 'Connect a vault so the model can search it and add notes to its own folder.', status: 'Implemented', icon: 'BookOpen' },
  { id: 'floating', title: 'Floating assistant', description: 'A pet, a notch-style island, or both, with a mini chat above your other windows on a global shortcut. The chat tucks under the island and follows your Appearance.', status: 'Implemented', icon: 'Sparkles' },
  { id: 'terminal', title: 'Sandboxed terminal', description: 'A short allow-list of commands, each run only after you approve it.', status: 'Implemented', icon: 'Terminal' },
  { id: 'create-files', title: 'Create files', description: 'Ask it to write a file and it does so in the workspace folder, never overwriting.', status: 'Implemented', icon: 'FolderPlus' },
  { id: 'rich-answers', title: 'Rich answers', description: 'Markdown, tables, code with Copy, and math (KaTeX), all rendered offline.', status: 'Implemented', icon: 'Palette' },
  { id: 'voice', title: 'Voice & wake phrase', description: 'Push-to-talk with Whisper or Parakeet on this Mac, spoken replies, your own wake phrase and hands-free conversation, all on-device.', status: 'Implemented', icon: 'Mic' },
  { id: 'vision', title: 'Sees or reads', description: 'Pictures and scanned pages go straight to a model that can see them; any other model gets the text read on your Mac. Never an error.', status: 'Implemented', icon: 'Eye' },
  { id: 'agents', title: 'Specialist agents', description: 'Long-lived agents (researcher, writer, …) with their own chat, instructions, routines and saved outputs, plus an Outputs gallery.', status: 'Implemented', icon: 'Bot' },
  { id: 'coding', title: 'Coding panes', description: 'Claude Code, Codex, OpenCode, Aider or the built-in agent side by side, each in its own git worktree, on a local model if you like. Review, then Apply or open a PR.', status: 'Implemented', icon: 'Code' },
  { id: 'system-prompt', title: 'Your system prompt', description: 'A strong default you can edit, project files (AGENTS.md, CLAUDE.md) that shape the chat, and a learned profile you can correct.', status: 'Implemented', icon: 'Quote' },
  { id: 'built-for-you', title: 'Built for you', description: 'Notices what you ask again and again and offers a skill, routine or agent. Nothing is built until you say so; every change can be undone.', status: 'Implemented', icon: 'Wand2' },
  { id: 'marketplace', title: 'Marketplace & import', description: 'Install community skills, agents and MCP plugins after a full preview, and bring over settings from Claude Code, Codex, Cursor, OpenClaw and Hermes.', status: 'Implemented', icon: 'Store' },
  { id: 'search-chats', title: 'Search every chat', description: 'Full-text search across all past conversations with an optional local summary, and export for your own fine-tuning.', status: 'Implemented', icon: 'History' },
  { id: 'whatsapp', title: 'WhatsApp', description: 'Chat with ArjunOS from WhatsApp with the same memory: QR pairing, only your own numbers, risky actions still approved on the Mac. Off by default.', status: 'Implemented', icon: 'MessageCircle' },
  { id: 'iphone', title: 'iPhone app', description: 'A native iPhone companion: chats that sync both ways with the Mac, photos, voice in the Mac\'s Jarvis voice, and the same look as your Mac. Works over Wi-Fi on your own network; remote access away from home is in development.', status: 'In development', icon: 'Smartphone' },
  { id: 'subscriptions', title: 'Your subscriptions', description: 'Use the Claude Code or Codex app you are already signed in to as a model; their login is never read.', status: 'Implemented', icon: 'KeyRound' },
  { id: 'backends', title: 'Docker & SSH', description: 'Run approved commands in a locked-down Docker container or on another computer, and let the model run one approved multi-tool script.', status: 'Implemented', icon: 'Container' },
  { id: 'setup-wizard', title: 'Setup wizard', description: 'First launch installs Python, Ollama and a small model, optional voice, and names your assistant. Resumes after a quit; run it again from Diagnostics.', status: 'Implemented', icon: 'Wand2' },
  { id: 'updates', title: 'Update log & updates', description: 'See every change in Settings → About, and check GitHub Releases for a new version, downloaded with a SHA-256 check. Auto-check is off by default.', status: 'Implemented', icon: 'History' },
  { id: 'calendar-notes', title: 'Calendar & Apple Notes', description: 'Add events, list what is on, and create, add to or read notes from chat. Works on small models without tool calling.', status: 'Implemented', icon: 'BookOpen' },
  { id: 'youtube', title: 'YouTube transcripts', description: 'Paste a link and the transcript is attached to your message. Asks once before contacting YouTube.', status: 'Implemented', icon: 'Globe' },
  { id: 'doc-pane', title: 'Doc pane', description: 'A document beside the chat that you and the model write together. Opens .md, .txt, .docx and .rtf and saves Word files back in place.', status: 'Implemented', icon: 'FileText' },
  { id: 'knowledge', title: 'Personal knowledge', description: 'Your messages, Apple Notes, folders and (if you allow it) Photos, sorted into topics on your Mac. Ask a question and get an answer with clickable sources, and see what was kept or skipped and why.', status: 'Implemented', icon: 'Database' },
  { id: 'meetings', title: 'Meetings', description: 'Notices calls (off by default), transcribes the whole meeting on your Mac, writes notes with a local model and turns ticked action items into Reminders.', status: 'Implemented', icon: 'Mic' },
  { id: 'morning-brief', title: 'Morning brief', description: 'An email each morning with today\'s calendar, reminders, unread mail and the weather, summed up by a local model.', status: 'Implemented', icon: 'History' },
  { id: 'context-bar', title: 'Context bar', description: 'See how much of the model\'s context window a chat uses, and compact earlier turns into a short summary when it fills up.', status: 'Implemented', icon: 'MessageSquare' },
  { id: 'security', title: 'Local-first security', description: 'Loopback only, per-launch bearer token, one approval per action.', status: 'Design principle', icon: 'Shield' },
] as const

export const screenshots = [
  { file: 'screenshot-chat.png', title: 'Chat', description: 'The main conversation surface, streaming from your local model. Markdown, tables, code and math render offline.' },
  { file: 'screenshot-crew.png', title: 'Crew', description: 'A boss model orchestrates workers, each with its own browser panel. Free RAM decides how many run at once.' },
  { file: 'screenshot-browser.png', title: 'Built-in browser', description: 'Ask about the page you have open — it is read as the primary source, with page text fenced as untrusted data.' },
  { file: 'screenshot-memory.png', title: 'Memory', description: 'Local SQLite with full-text search. Memories are listed, undoable, and never store credentials.' },
  { file: 'screenshot-profile.png', title: 'Profile', description: 'Name, answer style dropdowns, standing instructions, and a live token meter showing exactly what is sent.' },
  { file: 'screenshot-settings.png', title: 'Settings', description: 'One page per feature — Profile, General, Floating assistant, Web search, Browser, Files, Terminal, Memory, Obsidian, Privacy, Diagnostics.' },
  { file: 'screenshot-floating.png', title: 'Floating assistant', description: 'A pet and mini chat above your other windows, opened with a global shortcut. Supports Codex-format pets.' },
] as const

export const documentationSections = [
  { title: 'Getting started', description: 'Open the .dmg, drag ArjunOS to Applications and follow the setup wizard. From source: scripts/setup.sh, then swift run JarvisOS.', href: '#getting-started' },
  { title: 'Installation', description: 'Requirements: macOS 14+, Xcode 15+, Python 3.11+.', href: '#installation' },
  { title: 'Build the .app and .dmg', description: 'Run scripts/package.sh to produce dist/ArjunOS.app.', href: '#build' },
  { title: 'Connecting local models', description: 'ArjunOS checks 127.0.0.1:11434 every few seconds.', href: '#local-models' },
  { title: 'Security model', description: 'Loopback only with a per-launch bearer token.', href: '#security' },
] as const

export const integrations = [
  { id: 'ollama', name: 'Ollama', category: 'Local Inference', status: 'Implemented', desc: 'Streams from local Ollama models automatically.', icon: 'Cpu' },
  { id: 'llamacpp', name: 'llama.cpp', category: 'Local Inference', status: 'Implemented', desc: 'Supports direct connections to llama.cpp servers.', icon: 'Terminal' },
  { id: 'lmstudio', name: 'LM Studio', category: 'Local Inference', status: 'Implemented', desc: 'Connects to LM Studio local server.', icon: 'Monitor' },
  { id: 'vllm', name: 'vLLM', category: 'Local Inference', status: 'Implemented', desc: 'High-throughput local model serving.', icon: 'Zap' },
  { id: 'openai', name: 'OpenAI', category: 'Cloud AI', status: 'Implemented', desc: 'Support for OpenAI-compatible APIs (optional).', icon: 'Cloud' },
  { id: 'mcp', name: 'MCP', category: 'Tools', status: 'Implemented', desc: 'Model Context Protocol servers via JSON.', icon: 'Plug' },
  { id: 'browser', name: 'Playwright', category: 'Tools', status: 'Planned', desc: 'Advanced browser automation for agents.', icon: 'Globe' },
  { id: 'whisper', name: 'Whisper', category: 'Speech', status: 'Implemented', desc: 'Local speech-to-text (whisper.cpp or sherpa-onnx), downloaded only with consent.', icon: 'Mic' },
  { id: 'piper', name: 'Piper', category: 'Speech', status: 'Implemented', desc: 'Local speech synthesis through sherpa-onnx, downloaded only with consent.', icon: 'Volume2' },
  { id: 'claude-code', name: 'Claude Code / Codex', category: 'Coding agents', status: 'Implemented', desc: 'Coding panes and subscription models through the CLIs you already use.', icon: 'Terminal' },
  { id: 'opencode', name: 'OpenCode / Aider', category: 'Coding agents', status: 'Implemented', desc: 'Coding panes pointed at a model running on your Mac.', icon: 'Cpu' },
  { id: 'whatsapp', name: 'WhatsApp', category: 'Messaging', status: 'Implemented', desc: 'Optional gateway through an unofficial WhatsApp-Web bridge (Baileys).', icon: 'MessageSquare' },
  { id: 'tailscale', name: 'Tailscale', category: 'Remote access', status: 'In development', desc: 'Remote access from the iPhone app is in development: reach your Mac from your phone anywhere, without a cloud relay.', icon: 'Globe' },
  { id: 'docker', name: 'Docker / SSH', category: 'Tools', status: 'Implemented', desc: 'Optional places for approved terminal commands to run.', icon: 'Plug' },
  { id: 'obsidian', name: 'Obsidian', category: 'Automation', status: 'Implemented', desc: 'Search vaults and write to a specific folder.', icon: 'BookOpen' },
  { id: 'gh', name: 'GitHub', category: 'Automation', status: 'Implemented', desc: 'Coding panes push a branch and open a pull request with gh, after your approval.', icon: 'Github' },
  { id: 'homekit', name: 'Home Assistant', category: 'Automation', status: 'Planned', desc: 'Control smart home devices locally.', icon: 'Home' },
] as const

/** What's new in 0.2.0. Drawn from CHANGELOG.md; keep the two in step. */
export const whatsNew = [
  {
    id: 'brief',
    title: 'Your morning, in one email',
    icon: 'History',
    summary: 'A morning brief routine sends you the day at a glance.',
    points: [
      'Today\'s calendar and reminders, unread mail (Apple Mail accounts too) and the weather for your town.',
      'A short summary written by a local model; promotional and mass mail are left out.',
      'Set it up in Routines; it arrives at the Mail account\'s own address.',
    ],
  },
  {
    id: 'knowledge',
    title: 'Ask your knowledge',
    icon: 'Sparkles',
    summary: 'Answers from your own notes and messages, with sources you can click.',
    points: [
      'Knowledge → Ask answers only from your knowledge base and Obsidian vault.',
      'An activity log shows what each scan kept or skipped and why, never the message text, with "Keep it anyway".',
      'Meetings are transcribed start to finish, and ticked action items go to Reminders.',
    ],
  },
  {
    id: 'chat030',
    title: 'Room to keep talking',
    icon: 'MessageSquare',
    summary: 'A context bar in the composer shows how full the model\'s memory of the chat is.',
    points: [
      'Compact conversation folds earlier turns into a short summary and keeps your latest question and answer.',
      'Connectors brings MCP servers, plugins and skills onto one page, with suggestions from the apps you use.',
    ],
  },
  {
    id: 'phone030',
    title: 'iPhone and Mac in step',
    icon: 'Mic',
    summary: 'Chats sync both ways, and the phone follows the Mac\'s look.',
    points: [
      'Send photos from the phone\'s chat screen; models that can\'t see get the text read instead.',
      'The floating assistant can be a pet, a notch-style island, or both.',
    ],
  },
  {
    id: 'speed030',
    title: 'Faster everywhere',
    icon: 'Shield',
    summary: 'A profiling pass found and fixed what made pages lag.',
    points: [
      'The wake phrase no longer keeps the app busy: idle, the app now spends about 90% of its time waiting instead of 0%.',
      'Settings, page switches and the Calendar respond quicker; lists load as you scroll and decorations pause in the background.',
      'A bridge freeze caused by some repeating notes is fixed.',
    ],
  },
  {
    id: 'setup',
    title: 'Set up in a few clicks',
    icon: 'Wand2',
    summary: 'A first-launch wizard gets a fresh Mac from nothing to a working local assistant.',
    points: [
      'Installs Python and the bridge packages, then Ollama and the Qwen3.5 2B model, with progress, pause and resume.',
      'Optional voice step: Whisper for speech input and Kokoro for spoken replies, sizes shown before anything downloads.',
      'Pick a name for your assistant; it introduces itself by that name everywhere in the app.',
      'A final check runs everything for real before saying you are done. Run it again any time from Settings → Diagnostics.',
    ],
    link: { to: '/setup', label: 'Walk through setup' },
  },
  {
    id: 'chat',
    title: 'Better chat',
    icon: 'MessageSquare',
    summary: 'Small things you notice in every conversation.',
    points: [
      'Answer speed in tokens per second next to Regenerate.',
      'Read aloud on any reply.',
      'Edit and Copy under your own messages, so you can fix a question and ask again.',
    ],
  },
  {
    id: 'updates',
    title: 'Updates you can see',
    icon: 'History',
    summary: 'Know what changed and get new versions without hunting for them.',
    points: [
      'Settings → About → Update log shows every change, right in the app.',
      'Check for updates looks at GitHub Releases, by hand or once a day if you switch it on (off by default).',
      'Downloads the new disk image to your Downloads folder and checks its SHA-256 before opening it.',
    ],
  },
  {
    id: 'voice',
    title: 'Whisper, found',
    icon: 'Mic',
    summary: 'See every Whisper you already have before downloading another.',
    points: [
      'Settings → Voice → Whisper on this Mac lists programs, models, Python packages and apps.',
      'Sizes for each, plus Show in Finder.',
    ],
  },
  {
    id: 'signing',
    title: 'Permissions that stick',
    icon: 'Shield',
    summary: 'The app is signed with a stable certificate when one is available.',
    points: [
      'macOS remembers Accessibility, Automation, microphone and other permissions across reinstalls and updates.',
      'No more granting the same permission again after every new build.',
    ],
  },
  {
    id: 'pets',
    title: 'Faster pets, sharper pets',
    icon: 'Sparkles',
    summary: 'The floating assistant got quicker and crisper.',
    points: [
      'The Pets page opens in about half a second instead of many seconds; Settings no longer stutters.',
      'Pixel-art pets are redrawn at their exact on-screen size, so they stay sharp when large.',
      'A new position picker: click a corner on a mini screen, or anywhere, to place your pet.',
      'The mini chat follows Settings → Appearance, including the Dark design.',
    ],
  },
] as const

/** The setup wizard's pages, in order. */
export const setupSteps = [
  { title: 'Welcome', body: 'Explains what will be set up and that nothing leaves your Mac. If you quit halfway, setup resumes where you stopped.' },
  { title: 'Name', body: 'Choose what to call your assistant. The name is used across the app and in its system prompt. The app in Applications keeps its own name and icon.' },
  { title: 'Permissions', body: 'Asks only for what features need (such as Local network, Automation, microphone), each with a plain reason. Skipping is fine; features ask again when you use them.' },
  { title: 'Python', body: 'Uses the bundled Python and installs the bridge packages into a private environment in Application Support.' },
  { title: 'AI model', body: 'Downloads Ollama and the Qwen3.5 2B model with progress, pause and resume. Already have Ollama or other models? They are found and used.' },
  { title: 'Voice (optional)', body: 'Speech input with Whisper and spoken replies with Kokoro. Download sizes are shown first; pause, resume or skip.' },
  { title: 'Final check', body: 'Starts the bridge, talks to the model and checks each part really works. A setup log is kept if anything needs a second look.' },
  { title: 'Ready', body: 'You land in chat. Settings → Diagnostics → Run setup again repeats the whole thing and skips what is already done.' },
] as const
