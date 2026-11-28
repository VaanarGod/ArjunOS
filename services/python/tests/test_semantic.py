"""Semantic search: the local embeddings client, deferred memory vectors, hybrid BM25 + vector vault ranking, the background wiring and the API."""
import asyncio, json, httpx, pytest
from jarvis_bridge.inference.embeddings import Embedder, EmbeddingError, pick_model, is_embedding_model, normalise, dot
from jarvis_bridge.memory.store import MemoryStore
from jarvis_bridge.memory.semantic import SemanticSearch
from jarvis_bridge.obsidian.index import VaultIndex
from jarvis_bridge.obsidian.vault import Vault
from jarvis_bridge.security.netguard import NetPolicy
from jarvis_bridge.settings import SettingsStore
from mockservers import serve, fake_ollama, toy_embed


class Toy:
    """In-process embedder with the Embedder interface (embed / query / __call__ / ref / available)."""
    def __init__(self, ref="ep|toy-embed"): self.ref, self.model, self.available, self.calls, self.fail = ref, "toy-embed", True, 0, False
    def embed(self, texts):
        if self.fail: raise EmbeddingError("down")
        self.calls += len(texts); return [normalise(toy_embed(t)) for t in texts]
    def __call__(self, t): return self.embed([t])[0]
    def query(self, t):
        try: return self.embed([t])[0]
        except Exception: return None
    def close(self): pass


# ---------------------------------------------------------------- the client
def test_ollama_embed_batch_and_legacy_fallback():
    with serve(fake_ollama(models=("nomic-embed-text:latest",))) as p:
        e = Embedder(f"http://127.0.0.1:{p}", "nomic-embed-text:latest", endpoint_key=f"127.0.0.1:{p}")
        v = e.embed(["my cat", "my car"])
        assert len(v) == 2 and abs(dot(v[0], v[0]) - 1) < 1e-9 and dot(v[0], v[1]) < 0.1        # unit vectors; different concepts are far apart
        assert e.query("kitten") == e.query("kitten") and e.stats.requests == 2                 # the second query came from the cache
        assert e.ref == f"127.0.0.1:{p}|nomic-embed-text:latest"
    with serve(fake_ollama(models=("nomic-embed-text:latest",), legacy_embed=True)) as p:
        e = Embedder(f"http://127.0.0.1:{p}", "nomic-embed-text:latest")
        assert len(e.embed(["a", "b", "c"])) == 3 and e._legacy                                   # old Ollama: /api/embeddings, one text at a time


def test_missing_model_is_an_error_not_a_fallback():
    with serve(fake_ollama(models=("nomic-embed-text:latest",))) as p:
        e = Embedder(f"http://127.0.0.1:{p}", "ghost-embed")
        with pytest.raises(EmbeddingError): e.embed(["x"])
        assert not e._legacy and not e.available and e.query("x") is None                         # backs off; queries quietly return None


def test_openai_compatible_engine():
    seen = []
    def h(req):
        b = json.loads(req.content); seen.append((req.url.path, b))
        return httpx.Response(200, json={"data": [{"index": i, "embedding": toy_embed(t)} for i, t in reversed(list(enumerate(b["input"])))]})
    e = Embedder("http://127.0.0.1:1234/v1", "text-embedding-nomic", kind="openai_compat", transport=httpx.MockTransport(h))
    v = e.embed(["cat", "car"])
    assert seen[0][0] == "/v1/embeddings" and dot(v[0], normalise(toy_embed("cat"))) > 0.99           # answers re-ordered by index


def test_only_loopback_engines():
    with pytest.raises(EmbeddingError): Embedder("http://10.0.0.5:11434", "nomic-embed-text", policy=NetPolicy(allow_lan=True))
    with pytest.raises(EmbeddingError): Embedder("http://8.8.8.8:11434", "nomic-embed-text")


def test_model_picking_prefers_known_families_then_small():
    rows = [{"ref": "e|qwen3:4b", "id": "qwen3:4b", "size": 1}, {"ref": "e|hf.co/Qwen/Qwen3-Embedding-4B", "id": "hf.co/Qwen/Qwen3-Embedding-4B", "size": 2_500_000_000},
            {"ref": "e|nomic-embed-text", "id": "nomic-embed-text", "size": 270_000_000}, {"ref": "e|odd", "id": "odd", "size": 5, "embeddings": True}]
    assert pick_model(rows)["id"] == "nomic-embed-text"
    assert pick_model(rows[:2])["id"] == "hf.co/Qwen/Qwen3-Embedding-4B"                          # any installed embedding model beats none
    assert pick_model(rows[:1]) is None and is_embedding_model("odd", True) and not is_embedding_model("llama3.2:3b")


# ---------------------------------------------------------------- memory
def test_memory_deferred_vectors_and_meaning_only_hits():
    m, t = MemoryStore(), Toy()
    m.set_embedder(t, t.ref)
    a = m.add("My kitten is called Miso", category="knowledge"); m.add("I drive a blue automobile", category="knowledge")
    assert a.embedding_status == "pending" and t.calls == 0                                       # saving never waits for the model
    assert m.search("feline")  == []                                                                # nothing embedded yet: keywords only
    assert m.embed_pending() == 2 and m.embed_pending() == 0
    h = m.search("feline")
    assert [x.memory.content for x in h] == ["My kitten is called Miso"] and h[0].why["keyword"] is False and h[0].why["semantic"] > 0.9
    assert m.embedding_stats()["embedded"] == 2
    t2 = Toy("ep|other-model"); m.set_embedder(t2, t2.ref)                                           # another model: old vectors are not comparable
    assert m.embedding_stats()["pending"] == 2 and m.search("feline") == []
    t2.fail = True; assert m.embed_pending() == 0 and m.search("Miso")[0].memory.content.startswith("My kitten")   # a broken model never breaks search
    m.set_embedder(None); assert m.search("Miso")


# ---------------------------------------------------------------- the vault index
def _vault(tmp_path, notes):
    for rel, body in notes.items():
        p = tmp_path / rel; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(body)
    return Vault(tmp_path, "ArjunOS")


def test_vault_hybrid_ranking_incremental_and_fallback(tmp_path):
    v = _vault(tmp_path / "v", {"Pets.md": "# Pets\nMiso the kitten sleeps all day.", "Garage.md": "# Garage\nThe truck needs new tyres.",
                                 "Taxes.md": "# Taxes\nSalary slips and the yearly budget."})
    ix = VaultIndex(); ix.refresh(v)
    assert ix.search("feline companion") == []                                                     # BM25 alone: no shared word
    t = Toy(); ix.set_embedder(t, t.ref)
    assert ix.vector_stats()["pending"] == 3 and ix.embed_pending()["embedded"] == 3
    hits = ix.search("feline companion")
    assert hits[0].rel == "Pets.md" and hits[0].semantic > 0.9 and hits[0].matched == 0
    kw = ix.search("truck"); assert kw[0].rel == "Garage.md" and kw[0].semantic > 0.9              # keyword + meaning agree
    calls = t.calls
    (tmp_path / "v" / "Garage.md").write_text("# Garage\nThe vehicle and the bike."); import os; os.utime(tmp_path / "v" / "Garage.md", (1, 1))
    ix.refresh(v); assert ix.vector_stats()["pending"] == 1 and ix.embed_pending()["embedded"] == 1 and t.calls == calls + 1   # only the changed note
    (tmp_path / "v" / "Taxes.md").unlink(); ix.refresh(v); assert ix.vector_stats() == {"chunks": 2, "vectors": 2, "pending": 0}
    t.fail = True; assert ix.search("vehicle")[0].rel == "Garage.md" and ix.search("feline") == []   # a down model: BM25 still answers
    ix.set_embedder(None); assert ix.search("vehicle")[0].rel == "Garage.md" and ix.search("vehicle")[0].semantic == 0.0


def test_similar_note_pairs(tmp_path):
    v = _vault(tmp_path / "v", {"A.md": "kitten kitten", "B.md": "feline cat", "C.md": "budget salary"})
    ix = VaultIndex(); ix.refresh(v); ix.set_embedder(Toy(), "ep|toy"); ix.embed_pending()
    pairs = ix.similar_pairs()
    assert [(a, b) for a, b, _ in pairs] == [("A.md", "B.md")]
    from jarvis_bridge.knowledge.graph import similar_edges
    assert similar_edges([{"id": "A.md"}, {"id": "B.md"}], pairs) == [[0, 1, pairs[0][2]]]


# ---------------------------------------------------------------- wiring
async def test_semantic_service_off_auto_missing_and_background_pass(tmp_path):
    with serve(fake_ollama(models=("llama3.2:3b", "nomic-embed-text:latest"))) as p:
        base, key = f"http://127.0.0.1:{p}", f"127.0.0.1:{p}"
        async def cands():
            return [{"ref": f"{key}|{m}", "id": m, "size": 1, "embeddings": None, "kind": "ollama", "base_url": base, "key": key} for m in ("llama3.2:3b", "nomic-embed-text:latest")]
        st = SettingsStore(tmp_path / "s.json"); mem = MemoryStore(); ix = VaultIndex()
        sem = SemanticSearch(st, cands, mem, lambda: [ix, VaultIndex()])
        assert (await sem.configure())["state"] == "off" and mem.embedder is None                  # off by default
        st.update(semantic_search="auto")
        s = await sem.configure()
        assert s["state"] == "on" and s["model"] == f"{key}|nomic-embed-text:latest" and s["auto_picked"] and ix.embedder is mem.embedder
        mem.add("my kitten Miso", category="knowledge")
        out = await asyncio.to_thread(sem.pass_once)
        assert out["memory"] == 1 and mem.search("feline")[0].memory.content == "my kitten Miso"
        st.update(embedding_model=f"{key}|ghost-embed")
        s = await sem.configure(); assert s["state"] == "model_missing" and mem.embedder is None and ix.embedder is None
        st.update(semantic_search="off"); assert (await sem.configure())["state"] == "off"
        async def none(): return [{"ref": f"{key}|llama3.2:3b", "id": "llama3.2:3b", "kind": "ollama", "base_url": base, "key": key}]
        st.update(semantic_search="auto", embedding_model="")
        assert (await SemanticSearch(st, none, mem, lambda: []).configure())["state"] == "no_model"
        await sem.stop()


async def test_api_semantic_routes_and_settings(tmp_path):
    from test_api import Env
    with serve(fake_ollama(models=("llama3.2:3b", "nomic-embed-text:latest"))) as p:
        e = Env(tmp_path, p)
        async with e.client() as c:
            await c.post("/v1/providers/scan")
            assert (await c.get("/v1/semantic/status")).json()["state"] == "off"
            assert (await c.post("/v1/semantic/reindex")).status_code == 409
            ms = (await c.get("/v1/semantic/models")).json()["models"]
            assert [m["id"] for m in ms] == ["nomic-embed-text:latest"]                             # chat models are never offered
            r = await c.put("/v1/settings", json={"semantic_search": "auto"}); assert r.json()["semantic_search"] == "auto"
            s = (await c.get("/v1/semantic/status")).json(); assert s["state"] == "on" and s["model_name"] == "nomic-embed-text:latest"
            assert (await c.put("/v1/settings", json={"semantic_search": "maybe"})).status_code == 422
            assert (await c.put("/v1/settings", json={"embedding_model": "no-bar"})).status_code == 422
            await c.post("/v1/memory", json={"content": "my kitten Miso", "category": "knowledge"})
            await asyncio.to_thread(e.svc.semantic.pass_once)
            hits = (await c.get("/v1/memory/search", params={"q": "feline"})).json()
            assert hits and hits[0]["memory"]["content"] == "my kitten Miso"
            assert (await c.post("/v1/semantic/reindex")).status_code == 200 and e.svc.memory.embedding_stats()["pending"] == 1
            g = (await c.get("/v1/knowledge/graph", params={"similar": "true"})).json(); assert "edges" in g
        await e.svc.semantic.stop()
