# SPDX-License-Identifier: AGPL-3.0-only
# Portions derived from Sentient OS (https://github.com/Sentient-OS-Labs/sentient-os, AGPL-3.0-only).
"""Value types shared by connectors and the runner. Ported from Sentient OS `Sources/DataSource.swift`, `Ingestion/ItemKey.swift`, `Connector.swift`.

A `Candidate` is a cheap, content-free work item (listing a source never reads content). An `Artifact` is a candidate plus its extracted text.
An `ItemKey` is a position in a connector's timeline: (order, tiebreak). Files use (date added, path), chats (row id, "").
A `Bucket` is the pointer namespace: one per folder root or chat. Items are listed NEWEST FIRST; all pointer logic lives in the runner, never in a connector.
"""
from __future__ import annotations
from dataclasses import dataclass, field

ItemKey = tuple            # (order: float, tiebreak: str); tuples compare the way Sentient's ItemKey does


@dataclass
class Candidate:
    id: str                 # "imessage:c12:340-355" / "file:/Users/me/Documents/x.pdf"
    kind: str               # imessage | file
    item_date: float        # unix seconds of the newest content (files: date added)
    metadata: dict = field(default_factory=dict)


@dataclass
class Artifact:
    candidate: Candidate
    text: str
    images: list = field(default_factory=list)     # [(page, base64 JPEG)] for a scanned PDF with no text; the runner may read them with a vision model


@dataclass
class Bucket:
    key: str
    items: list             # [(ItemKey, Candidate)], newest first


class Connector:
    """A connector is deliberately dumb: it lists its current work items per bucket (newest first) and loads one item's content."""
    kind = ""
    max_tokens = 4096       # context the model needs for this connector's prompts

    def buckets(self, since: dict | None = None) -> list: raise NotImplementedError          # -> [Bucket]
    def load(self, cand: Candidate) -> Artifact: raise NotImplementedError
