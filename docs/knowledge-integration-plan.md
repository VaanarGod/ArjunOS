# Knowledge system: integration plan (Sentient OS -> ArjunOS)

Status: all four phases implemented. The plan (sections 1-7) was written before any code was changed; section 8 records what was built and verified.

## 1. What was inspected

* **Sentient OS** (`Archive.zip`, 83 files, ~12.5k lines of Swift): `Sources/` (readers for Files, Notes, WhatsApp, iMessage, Apple Mail, Apple Calendar,
  SiYuan, plus cloud/MCP connectors), `Ingestion/` (Connector -> IterativeRun -> CycleStore, ProcessingCoordinator, LifetimeStats, PipelineActivity),
  `Engine/` (Triage, PIIScan, on-device model download), `Vault/` (CorpusSlicer, VaultGenerator, validation, writing style, cloud copy), and 4 design docs.
* **ArjunOS** (`arjunos-full_tar.gz`): Python bridge (FastAPI, 1114 tests green at baseline), SwiftUI app (macOS 14+, never compiled in the sandbox), JS page scripts.

## 2. What already exists in ArjunOS (do not rebuild)

A previous port already implements the core of Sentient's pipeline in `services/python/src/jarvis_bridge/knowledge/` (1.7k lines, AGPL headers, tests):

| Sentient component | ArjunOS today |
|---|---|
| iMessage + Files readers, chat windowing, AddressBook names, WAL-safe copy | `imessage.py`, `files.py`, `chatwindow.py`, `contacts.py`, `sqlite_util.py` |
| Triage + PII backstop | `triage.py`, `pii.py` |
| CycleStore (high-water mark + sinking floor, atomic per-item commit) and IterativeRun | `cyclestore.py`, `runner.py` |
| Vault shape rules, corpus slicing | `kbvault.py` (deterministic assembly) |
| Retrieval into chat | `KnowledgeService.context_for()` -> `chat/orchestrator.py` (auto context, untrusted-wrapped) |
| API | `/v1/knowledge/*` (status, run, cancel, build, search, reset, sources/check, imessage/chats) |

## 3. Gaps (what this task adds)

| # | Gap | Sentient source | Decision |
|---|---|---|---|
| G1 | Apple Notes source | `NotesSource.swift`, `NotesConnector.swift` | **Port** (stdlib gzip + minimal protobuf walk) |
| G2 | WhatsApp source (per-chat opt-in) | `WhatsAppSource.swift`, `ChatConnectors.swift` | **Port**, reuse `chatwindow.py` |
| G3 | Background scheduling, pause/resume that survives restarts, "never auto-start over an explicit pause", activity guard | `ProcessingCoordinator.swift`, `PipelineActivity.swift` | **Port the behaviour**, written as an asyncio scheduler (no SwiftData) |
| G4 | Lifetime counters | `LifetimeStats.swift` | **Port** (counts only) |
| G5 | Progress monitoring | `RunProgress.swift` | Extend existing `Progress`/status with ETA-free counters, per-source breakdown |
| G6 | Knowledge retrieval available to agents/memory, not only auto-context | (ArjunOS-specific) | `<kb>query</kb>` tool like the existing `<vault>` tool; Crew workers get the same helper |
| G7 | Source management + Knowledge screen | (ArjunOS-specific) | New API endpoints + one new SwiftUI file that follows existing patterns |
| G8 | Docs, privacy/security verification, RAM check | | Phase 4 |

## 4. Deliberately NOT ported (and why)

* **Gmail, Google Calendar, Outlook, Slack, Notion, Granola, generic MCP readers, VaultCloud sync**: these send data off the Mac or need accounts. ArjunOS's rule is that
  nothing leaves the Mac except web searches the user allowed.
* **Apple Mail, Apple Calendar (EventKit), SiYuan**: large (Envelope Index generations, mutable snapshots, EventKit) and impossible to verify without a real Mac. Listed as remaining limitations.
* **On-device model download** (`ModelDownload.swift`): ArjunOS never downloads models; it uses engines the user already runs.
* **Frontier-agent vault generation, proactive cards, computer-use suggestions**: out of scope; ArjunOS assembles notes deterministically.
* **Writing-style profiling** (`WritingStyle*.swift`): needs outgoing-message corpora; out of scope.

## 5. Licensing and security requirements

* Sentient OS is **AGPL-3.0** (verified against its public README; the archive itself ships no project LICENSE, only a Unicode license for time-zone data, which is **not** used).
* Every new file derived from Sentient carries `SPDX-License-Identifier: AGPL-3.0-only` and names its Sentient source. `NOTICE` and `docs/knowledge-mapping.md` are updated.
  Consequence (already accepted in `NOTICE`): a distributed build bundling the bridge is offered under AGPL-3.0 with source. Original ArjunOS files (e.g. scheduler) stay Apache-2.0.
* Security rules every new piece must meet, each with a test: no source is read until enabled + consented + chosen; databases are only read through `wal_safe_copy` (copy deleted immediately);
  locked/deleted/password-protected notes skipped; only per-chat opted-in WhatsApp chats; audit logs hold counts only; model text never stored raw (summaries only); PII backstop applies to every new source;
  retrieved text stays wrapped as untrusted data; scheduler never runs without consent, never overrides a pause, and refuses to start under low RAM; all paths stay inside the user-chosen KB folder.

## 6. Phases and gates

1. **Phase 1**: this plan. Gate: plan committed; baseline 1114 tests green.
2. **Phase 2** (core): G1, G2, wiring into `service.connectors/check_sources` and settings. Gate: new tests + full suite green.
3. **Phase 3** (integration): G3, G4, G5, G6, G7. Gate: full suite green; Swift statically checked (compiler unavailable here).
4. **Phase 4**: end-to-end test, privacy/security tests, RAM measurement, regression run of every existing suite, documentation.

## 7. Constraint carried through every phase

No Swift toolchain exists in the sandbox, so Swift changes cannot be compiled here. They are kept to one new file plus minimal, pattern-matching hooks, and are reported as **unverified**.

## 8. Results (verified in the author's sandbox)
* **Phase 2:** Apple Notes and WhatsApp sources added and wired through runner, knowledge-base builder, service, settings and API. 32 new tests; the safety rules (NULL guards, locked notes, LID names, opt-in gate) were each broken on purpose and the tests caught every break. One real bug found and fixed by those tests (single-column COALESCE in the Notes query).
* **Phase 3:** scheduler with durable pause, lifetime counters, per-source progress, `<kb>` tool (off while a page is in context), self-test and diagnostics, Swift Personal tab. 23 + 14 new tests; scheduler/tool rules mutation-checked. One real design flaw found and fixed by the tests (a failed night was not retried).
* **Phase 4:** full Python suite 1183 passed / 2 skipped (baseline 1114); Node suites and contract fixtures green; installer verified end to end on a clean extraction (see the package README). Swift was **not** compiled here.
* **RAM:** runs are bounded batches (default 150 items); one model call at a time; windows are byte-budgeted; the scheduler waits for free memory and AC power. A measured peak is reported by the installer's check on the user's own Mac.
