import Section from '../components/ui/Section'
import Scene3D from '../components/three/Scene3DLazy'
import { Link } from 'react-router-dom'
import { GitBranch, CheckCircle2, Clock } from 'lucide-react'
import { APP_VERSION, REPO_URL, RELEASES_URL } from '../data/content'

const released030 = [
  'Morning brief by email: calendar, reminders, unread mail and weather with a local AI summary',
  'Knowledge → Ask with clickable sources, and an activity log of what scans kept or skipped',
  'Meeting follow-ups into Reminders; whole meetings transcribed',
  'Context bar in the composer and Compact conversation',
  'Connectors page: MCP servers, plugins and skills, with suggestions from the apps you use',
  'iPhone: chats sync both ways, photos from chat, same look as the Mac',
  'Floating assistant as a pet, a notch-style island, or both; True Black tint for the Dark design',
  'Performance pass: no more wake-phrase loop on the main thread, lighter page switches, Calendar loads in the background, a bridge freeze fixed',
]

const released020 = [
  'First-launch setup wizard: Python, Ollama and Qwen3.5 2B, optional voice, assistant naming, resume and a final check',
  'Run setup again from Settings → Diagnostics',
  'Answer speed (tok/s) and Read aloud next to Regenerate',
  'Edit and Copy under your own messages',
  'Update log and Check for updates via GitHub Releases (SHA-256 checked)',
  'Whisper on this Mac: every Whisper install found, with sizes',
  'Stable signing so macOS keeps permissions across reinstalls',
  'Faster Settings and Pets, sharper pixel-art pets, a pet position picker, mini chat follows Appearance',
  'Calendar and Apple Notes from chat, YouTube transcripts, Doc pane, Crew as a chat thread',
]

const released = [
  'Local chat — Ollama, LM Studio, llama.cpp, vLLM and any OpenAI-compatible server',
  'Crew — boss + worker orchestration with per-worker browser panels',
  'Built-in browser with page reading as primary source',
  'Web search (DuckDuckGo) with permission gating',
  'Memory — SQLite FTS5, undoable, no secrets stored',
  'Profile — name, answer style, standing instructions, live token meter',
  'MCP tools via one JSON file per server',
  'File reading — PDF, Word, Excel, PowerPoint, OpenDocument, RTF, EPUB, SQLite, archives, images',
  'Obsidian vault search and write-into-own-folder',
  'Floating assistant / pet on a global shortcut',
  'Sandboxed terminal with an allow-list and Seatbelt for node',
  'Create files in the workspace folder (never overwrites)',
  'Rich answers — Markdown, tables, Copy on code, KaTeX math',
  'Voice — push-to-talk, spoken replies, custom wake phrase and hands-free conversation (on-device)',
  'Routines and notifications, including specialist-agent routines and delivery to WhatsApp',
  'Specialist agents, Outputs gallery, “Built for you” suggestions, marketplace and import from other agents',
  'Coding panes — Claude Code, Codex, OpenCode, Aider or the built-in agent in git worktrees, local models supported',
  'Editable system prompt, project context files (AGENTS.md, CLAUDE.md) and a learned, correctable profile',
  'Search across every chat, and ShareGPT export for your own fine-tuning',
  'Pictures and scans go to models that can see; others get the text read on your Mac',
  'WhatsApp gateway (off by default) and a native iPhone companion app over Wi-Fi, with remote access in development',
  'Use your Claude / ChatGPT subscription through the Claude Code or Codex app',
  'Terminal backends: Docker and SSH; sandboxed multi-tool scripts',
]

const next = [
  'Notarized builds (today the app is signed for your own Mac, not notarized)',
  'iPhone app in the App Store (today: install it yourself from Xcode, free Apple ID)',
  'Remote access from the iPhone app away from your home network (in development; works on local Wi-Fi today)',
  'Real-model quality measurements for the new agent features',
]

export default function Changelog() {
  return (
    <>
      <div className="fixed inset-0 z-0"><Scene3D variant="timeline" /></div>
      <div className="pointer-events-none fixed inset-0 bg-changelog-glow z-0" />
      <div className="relative z-10">
      <Section>
        <div className="max-w-2xl">
          <p className="text-sm font-medium uppercase tracking-[0.2em] text-cyan">Changelog</p>
          <h1 className="mt-4 font-display text-4xl font-semibold tracking-tight text-white sm:text-5xl">
            Release history.
          </h1>
          <p className="mt-5 text-gray-400">
            Every entry below is drawn from the actual project state. Nothing is
            fabricated. See{' '}
            <a href={`${REPO_URL}/blob/main/docs/implementation-status.md`} target="_blank" rel="noreferrer" className="font-mono text-cyan/80 hover:text-cyan">
              docs/implementation-status.md
            </a>{' '}
            for the authoritative version.
          </p>
        </div>
      </Section>

      <Section className="pt-0">
        <div className="space-y-6">
          <div className="rounded-3xl border border-cyan/15 bg-white/[0.02] p-8 md:p-10">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex h-10 w-10 items-center justify-center rounded-xl border border-cyan/20 bg-cyan/5 text-cyan">
                <GitBranch size={18} />
              </div>
              <h2 className="font-display text-2xl font-semibold text-white">v{APP_VERSION}</h2>
              <span className="rounded-full bg-cyan/10 px-2.5 py-1 text-[11px] font-medium text-cyan">Early build</span>
            </div>

            <div className="mt-6 grid gap-8 md:grid-cols-2">
              <div>
                <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-white">
                  <CheckCircle2 size={15} className="text-cyan" /> New in {APP_VERSION}
                </div>
                <ul className="mb-4 space-y-2 text-sm text-gray-300">
                  {released030.map((item) => (
                    <li key={item} className="flex items-start gap-2">
                      <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan" />
                      {item}
                    </li>
                  ))}
                </ul>
                <Link to="/whats-new" className="mb-8 inline-block text-sm font-semibold text-cyan hover:text-ice">Read what's new →</Link>
                <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-white">
                  <CheckCircle2 size={15} className="text-gray-500" /> In 0.2.0
                </div>
                <ul className="mb-8 space-y-2 text-sm text-gray-400">
                  {released020.map((item) => (
                    <li key={item} className="flex items-start gap-2">
                      <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan" />
                      {item}
                    </li>
                  ))}
                </ul>
                <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-white">
                  <CheckCircle2 size={15} className="text-gray-500" /> Already in 0.1
                </div>
                <ul className="space-y-2 text-sm text-gray-400">
                  {released.map((item) => (
                    <li key={item} className="flex items-start gap-2">
                      <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-cyan" />
                      {item}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-white">
                  <Clock size={15} className="text-violet" /> Not built yet
                </div>
                <ul className="space-y-2 text-sm text-gray-400">
                  {next.map((item) => (
                    <li key={item} className="flex items-start gap-2">
                      <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-violet" />
                      {item}
                    </li>
                  ))}
                </ul>
              </div>
            </div>

            <div className="mt-8 flex flex-wrap gap-3">
              <a href={RELEASES_URL} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-xl border border-cyan/30 bg-cyan/10 px-4 py-2 text-sm font-semibold text-cyan transition-colors hover:bg-cyan/20">
                GitHub Releases
              </a>
              <a href={REPO_URL} target="_blank" rel="noreferrer" className="inline-flex items-center gap-2 rounded-xl border border-white/10 bg-white/5 px-4 py-2 text-sm font-semibold text-white transition-colors hover:border-cyan/30">
                Repository
              </a>
            </div>
          </div>

          <div className="rounded-3xl border border-dashed border-white/10 bg-white/[0.01] p-8 text-center">
            <p className="text-sm text-gray-500">0.1.0 was released on 2026-11-11. Every release is listed on GitHub Releases.</p>
          </div>
        </div>
      </Section>
    </div>
    </>
  )
}
