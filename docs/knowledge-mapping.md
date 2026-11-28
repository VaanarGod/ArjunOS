# Knowledge mapping (iMessage, WhatsApp, Apple Notes + documents -> a Markdown knowledge base)

ArjunOS can read the messages and folders **you choose**, summarize each item with a **local** model, and keep the result as a plain-Markdown
folder (default `~/ArjunOS Knowledge Base`). Chat then pulls in the notes that match what you ask.

**Provenance and license.** This feature is a Python port and adaptation of Sentient OS's ingestion design and sources
(https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only). `services/python/src/jarvis_bridge/knowledge/` is therefore AGPL-3.0-only; see `NOTICE`
and `LICENSES/AGPL-3.0.txt`. A distributed build that bundles the bridge (the .app / DMG) must be offered under AGPL-3.0 with its source.

## What came from where
| ArjunOS module | Follows Sentient OS | Notes |
|---|---|---|
| `imessage.py` | `Sources/iMessageSource.swift`, `MessageBody.swift` | typedstream decoder, tapback/system/filtered-chat rules, per-chat opt-in, group vs DM |
| `chatwindow.py` | `Sources/ChatWindowing.swift` | byte-budgeted windows, "Me sent N of M" header; smaller default budget for 8k-context local models |
| `contacts.py` | `Sources/AddressBookNames.swift` | last-10-digit phone matching |
| `sqlite_util.py` | `Sources/SQLiteDB.swift` | WAL-safe copy, deleted immediately after reading |
| `files.py` | `Sources/FilesSource.swift` | prune / reject / cap rules; date-added ordering. Images are not read (no vision path yet) |
| `triage.py`, `pii.py` | `Engine/Triage.swift`, `PIIScan.swift` | summary-first JSON, fail-closed decision, SSN/card/passport backstop. Prompts condensed for small models |
| `cyclestore.py`, `runner.py` | `Ingestion/CycleStore.swift`, `IterativeRun.swift` | high-water-mark + sinking-floor pointers, one atomic commit per item |
| `notes.py` | `Sources/NotesSource.swift` | Apple Notes: gzip + protobuf body decode, locked/deleted skipped in SQL, keyed on creation date (an edit is never re-summarised) |
| `whatsapp.py` | `Sources/WhatsAppSource.swift` | per-chat opt-in, DM/group/community filters with the NULL guards, opaque LID names never shown |
| `schedule.py` | `Ingestion/ProcessingCoordinator.swift` (behaviour) | nightly/interval runs, durable pause, no auto-started first analysis, battery/RAM gates, back-off |
| `kbvault.py` | `Vault/VaultGenerator.swift`, `CorpusSlicer.swift` | shape rules and corpus slicing; notes are assembled **deterministically** instead of by a frontier agent |

Deliberate differences: a model *outage* never advances the pointer (the same item is retried, then the run stops); notes are kept durably so the folder can
be rebuilt without reading any source; only local models are accepted; no raw text is ever stored (summaries only).

## Using it (API, all under `/v1/knowledge`, token required)
1. `PUT /settings` with `knowledge_enabled`, `knowledge_consented`, `knowledge_model` (`"endpoint|model"`, must run on this Mac), and sources:
   `knowledge_imessage` + `knowledge_imessage_chats` (chat GUIDs from `GET /knowledge/imessage/chats`, or `["*"]`), `knowledge_folders`
   (`"downloads" | "desktop" | "documents" | "/absolute/path"`).
2. `GET /knowledge/sources/check` (Full Disk Access is needed for Messages), then `POST /knowledge/run` (202; progress in `GET /knowledge/status`).
3. `POST /knowledge/cancel`, `POST /knowledge/build` (rebuild notes without reading sources), `GET /knowledge/search?q=`, `POST /knowledge/reset`.

Nothing is read until the feature is on, consent is given, and sources are chosen. Audit entries contain counts only.

## Sources, scheduling and feedback (second integration)
* **Sources:** `knowledge_whatsapp` + `knowledge_whatsapp_chats` (JIDs from `GET /knowledge/whatsapp/chats`, or `["*"]`), `knowledge_notes`. All need Full Disk Access. Off by default.
* **Schedule:** `knowledge_schedule` = `off` | `nightly` | `interval` (+ `knowledge_schedule_hour`, `_interval_hours`, `_ac_only`, `_min_free_mb`). It only continues an analysis **you** started, never overrides
  `POST /knowledge/pause` (durable across restarts), skips (never queues) a run on battery or under low memory, and backs off after a failure.
* **Agents:** the model can call `<kb>query</kb>`. It is **off while a web page is in context** (untrusted page text must not be able to search your messages).
* **Feedback:** `GET /knowledge/diagnostics` (plain-language health with a fix for each problem), `POST /knowledge/selftest` (synthetic data only), `GET /knowledge/schedule`, and per-source progress + lifetime counts in `GET /knowledge/status`.
  The Knowledge screen has a **Personal** tab showing all of it. `python -m jarvis_bridge.knowledge.selftest` runs the same self-test from a terminal.

## The 3D map (Knowledge -> Graph)

Your knowledge base as a graph you can explore, in the app: every note is a sphere, every `[[link]]` is a line, folders are colours. Read-only: it never writes a note
and never touches a source (messages, Notes, files); it only reads the knowledge folder through the same index the chat tool uses.

**Using it**
- Drag to rotate, scroll or pinch to zoom, Shift/Option/right-drag (or the arrow keys) to move, double-click a note to fly to it, `F` or the fit button to see everything.
- Hover lights a note and its neighbours; click opens the note in the reader beside the map (text, where its links lead, which notes link to it). Links in the reader
  open that note on the map. Drag a note to untangle the layout; the pin button freezes it.
- Search (Cmd-F or `/`) lights up every matching note and lists them with a snippet. The coloured chips are folders: click to hide, Option-click to show only that folder.
  Filters: notes made by ArjunOS or written by you, tags, notes with no links, and "focus": fade everything farther than N links from the selected note.
- It follows the folder: new, edited and deleted notes appear within seconds, new notes grow in beside the notes they link to, and nothing jumps.

**What it costs**
- Nothing is drawn while nothing moves (the layout settles in a few seconds, then the GPU and CPU go idle). It stops entirely when the window is hidden or you leave the tab.
- If frames get slow it lowers its own resolution. On 3,000 notes and 6,000 links a layout step is ~9 ms of CPU and a click-test is under 0.1 ms; the bridge builds a 3,000-note map in ~50 ms.
- While open it asks the bridge "anything new?" every 5 s (a ~30 ms answer); the folder itself is re-scanned at most every 5 s, less often for huge folders (about 2.5% of a core at most).
- A folder over 4,000 notes shows the 4,000 most connected ones and says so.

**What the generated README does:** it links to every note (it is the table of contents), which says nothing about how topics relate and would pull the whole map into a ball.
Those links are hidden by default (Filters -> "Contents page links").

**Under the hood:** `GET /v1/knowledge/graph?known=<version>` (nodes, edges, folders, tags; one-line "unchanged" answer when `known` is current), `GET /v1/knowledge/graph/search?q=`,
`GET /v1/knowledge/note?path=` (same path rules as the Obsidian reader: nothing outside the folder, no hidden files, no symlinks out; secrets removed from the text).
The map itself is `apps/macos/Web/graph.html`: a small WebGL 2 page with no network access and a strict content policy; note titles are only ever drawn onto a canvas, never inserted as markup.

## Remaining limitations
* Not ported from Sentient: Apple Mail, Apple Calendar, SiYuan, and every cloud/MCP connector (they need accounts or send data off the Mac).
* The Swift Personal tab has not been compiled by the author (no Swift toolchain was available); the installer builds it on your Mac and rolls it back if it fails.
* Never run against a real Notes or WhatsApp database; tests use synthetic databases that follow each app's schema. A decode-health warning appears if an app changes its format.
* Page-context caveat: automatic knowledge context (not the `<kb>` tool) is still added when a web page is also in context, as before.

## Not done / not verified (first integration)
- A Personal tab exists (health, progress, run/pause), and Settings → Knowledge sources now covers consent, the model, chat pickers, folders and the schedule (added 2026-11-27), so `PUT /settings` is no longer needed by hand.
- **Never run against a real `chat.db` or AddressBook.** Tests use synthetic databases that follow Apple's schema, and an `attributedBody` blob laid out the way Sentient
  documents it. The decoder reports its success rate (`decode_degraded`) so a macOS format change is visible.
- A run is a bounded batch (`knowledge_max_items_per_run`); scheduled nightly runs continue a backlog inside their window.
- Image files and scanned PDFs without text are skipped.
