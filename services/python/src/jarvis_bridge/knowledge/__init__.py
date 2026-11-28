# SPDX-License-Identifier: AGPL-3.0-only
"""Knowledge mapping: read the sources the user chose (iMessage, documents), triage each item with a LOCAL model, and publish a
plain-Markdown knowledge base.

Design and many rules are ported from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only); see NOTICE and
LICENSES/AGPL-3.0.txt. Each module names the Sentient source it follows and says what was changed for ArjunOS (Python, Ollama/LM Studio
models instead of the bundled LiteRT engine, deterministic note assembly instead of a frontier agent).

Pipeline:  sources (imessage, files)  ->  runner (resumable pointers, per-item atomic commit)  ->  triage (local model, fail-closed)
           ->  vault (deterministic Markdown tree + README portrait)  ->  service (status, search, chat context)
"""
