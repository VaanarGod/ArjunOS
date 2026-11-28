# SPDX-License-Identifier: AGPL-3.0-only
"""Documents with AI edits (ported from Odysseus): exact-match edits, suggestions, rewrites, versions, stale saves."""
import json
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jarvis_bridge.inference.base import ChatChunk
from jarvis_bridge.workspace.documents import protocol
from jarvis_bridge.workspace.documents.store import DocStore, DocError
from jarvis_bridge.workspace.documents import routes as droutes


def test_edits_need_exact_unique_matches():
    t = "The cat sat.\nThe cat ran.\nconcatenate\n"
    assert not protocol.apply_edits(t, [{"find": "The cat", "replace": "A dog"}])["ok"]                       # ambiguous
    assert protocol.apply_edits(t, [{"find": "The cat", "replace": "A dog", "replace_all": True}])["content"].count("A dog") == 2
    assert not protocol.apply_edits("cat concatenate", [{"find": "cat", "replace": "dog", "replace_all": True}])["ok"]   # part of a word
    assert protocol.apply_edits(t, [{"find": "2\tThe cat ran.", "replace": "It ran."}])["content"] == "The cat sat.\nIt ran.\nconcatenate\n"
    bad = protocol.apply_edits(t, [{"find": "The cat sat.", "replace": "X"}, {"find": "missing", "replace": "Y"}])
    assert not bad["ok"] and bad["applied"] == 0 and bad["invalid"][0]["number"] == 2                        # all or nothing


def test_store_versions_and_stale_saves(tmp_path):
    s = DocStore(tmp_path)
    d = s.create("Plan", "v1")
    with pytest.raises(DocError) as e: s.save(d["id"], content="v2", base_version=0)
    assert e.value.status == 409 and e.value.doc["content"] == "v1"
    d2 = s.save(d["id"], content="v2", base_version=1)
    assert d2["version"] == 2 and [v["n"] for v in s.versions(d["id"])] == [2, 1]
    assert s.restore(d["id"], 1)["content"] == "v1"
    with pytest.raises(DocError): s.get("../etc/passwd")


class FakeProv:
    def __init__(self, reply): self.reply, self.seen = reply, None
    async def chat_stream(self, model, msgs, **opts):
        self.seen = msgs
        for part in (self.reply[: len(self.reply) // 2], self.reply[len(self.reply) // 2:]): yield ChatChunk(delta=part)
        yield ChatChunk(done=True)


def client(tmp_path, reply):
    prov = FakeProv(reply)
    class Svc:
        def provider_for(self, key): return prov
    class WS: svc = Svc()
    docs = DocStore(tmp_path)
    app = FastAPI(); app.include_router(droutes.router(WS(), docs))
    return TestClient(app), docs, prov


def events(resp):
    return [json.loads(l[6:]) for l in resp.text.splitlines() if l.startswith("data: ")]


def test_ai_edit_applies_and_versions(tmp_path):
    c, docs, prov = client(tmp_path, "```edit_document\n<<<FIND>>>\nThe cat sat.\n<<<REPLACE>>>\nThe dog sat.\n<<<END>>>\n```")
    d = docs.create("Story", "The cat sat.\nThe end.")
    ev = events(c.post(f"/v1/documents/{d['id']}/ai", json={"model": "local|m", "instruction": "make it a dog", "base_version": 1}))
    final = ev[-1]
    assert final["action"] == "edit" and final["document"]["content"] == "The dog sat.\nThe end." and final["document"]["version"] == 2
    assert "1\tThe cat sat." in prov.seen[1].content and prov.seen[0].role == "system"                     # numbered, fenced document


def test_ai_suggest_then_accept(tmp_path):
    c, docs, _ = client(tmp_path, "```suggest_document\n<<<FIND>>>\nThe end.\n<<<SUGGEST>>>\nFin.\n<<<REASON>>>\nshorter\n<<<END>>>\n```")
    d = docs.create("Story", "The cat sat.\nThe end.")
    final = events(c.post(f"/v1/documents/{d['id']}/ai", json={"model": "local|m", "instruction": "review", "mode": "suggest", "base_version": 1}))[-1]
    assert final["action"] == "suggest" and docs.get(d["id"])["version"] == 1                                # nothing applied yet
    s = final["suggestions"][0]
    ok = c.post(f"/v1/documents/{d['id']}/apply", json={"find": s["find"], "replace": s["replace"], "base_version": 1})
    assert ok.status_code == 200 and ok.json()["content"] == "The cat sat.\nFin."
    stale = c.post(f"/v1/documents/{d['id']}/apply", json={"find": "The cat", "replace": "A", "base_version": 1})
    assert stale.status_code == 409


def test_ai_failed_match_changes_nothing(tmp_path):
    c, docs, _ = client(tmp_path, "<<<FIND>>>\nnot there\n<<<REPLACE>>>\nX\n<<<END>>>")
    d = docs.create("Story", "Hello")
    final = events(c.post(f"/v1/documents/{d['id']}/ai", json={"model": "local|m", "instruction": "x", "base_version": 1}))[-1]
    assert final["action"] == "failed" and docs.get(d["id"])["content"] == "Hello"
