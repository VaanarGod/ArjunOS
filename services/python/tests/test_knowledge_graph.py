"""The 3D knowledge map's backend: the graph builder, the service methods and the HTTP routes. The folder is built by the REAL planner from
synthetic summaries, so the notes have exactly the shape the app will see. Everything is read-only; one test proves the folder is untouched."""
import hashlib, json, os, time
from pathlib import Path
import httpx, pytest
from jarvis_bridge.knowledge import graph as G, kbvault as KB
from jarvis_bridge.knowledge.cyclestore import NoteDraft
from jarvis_bridge.knowledge.service import KnowledgeError, KnowledgeService
from jarvis_bridge.obsidian.index import VaultIndex
from jarvis_bridge.settings import SettingsStore

DAY = 86400.0
T0 = time.mktime((2026, 3, 10, 12, 0, 0, 0, 0, -1))


def drafts():
    def d(i, bucket, kind, folder, title, summary, days, group=False, src=None):
        return NoteDraft(f"i{i}", bucket, kind, folder, src or f"{bucket}/{i}", title, summary, T0 - days * DAY, is_group=group)
    return [
        d(1, "imessage:a", "imessage", "Alex Rivera", "Moving plans", "Alex is helping move on Saturday.", 3),
        d(2, "imessage:a", "imessage", "Alex Rivera", "Birthday", "Alex's birthday dinner is on the 14th.", 40),
        d(3, "imessage:b", "imessage", "Priya Shah", "Thesis", "Priya asked for feedback on the thesis.", 5),
        d(4, "whatsapp:g", "whatsapp", "Hiking Club", "Trip", "The club plans a hike in April.", 8, group=True),
        d(5, "file:/Docs/Taxes", "file", "Taxes", "Return 2025", "The 2025 tax return was filed.", 70, src="/Docs/Taxes/return.txt"),
        d(6, "notes:Work", "note", "Work", "Roadmap", "Roadmap draft for the quarter.", 2),
    ]


@pytest.fixture
def kb(tmp_path):
    st = SettingsStore(tmp_path / "s.json")
    st.update(knowledge_path=str(tmp_path / "kb"))
    kn = KnowledgeService(st, tmp_path / "state", clock=lambda: T0, home=tmp_path)
    KB.publish(kn.kb_root(), KB.plan(drafts(), portrait="A test portrait of the folder that is long enough.", now=T0))
    kn.refresh(force=True)
    yield kn
    kn.close()


def by_id(g):
    return {n["id"]: n for n in g["nodes"]}


def edge_set(g):
    ids = [n["id"] for n in g["nodes"]]
    return {(min(ids[a], ids[b]), max(ids[a], ids[b]), k) for a, b, k in g["edges"]}


# ============================================================ the builder, on the real planner's output
def test_nodes_are_the_notes_with_folder_categories_and_stable_colours(kb):
    g = kb.graph()
    n = by_id(g)
    assert g["exists"] and not g["truncated"] and g["total"] == len(g["nodes"]) == len(KB.plan(drafts()))
    assert n["People/Alex Rivera.md"]["category"] == "People" and n["Groups/Hiking Club.md"]["category"] == "Groups"
    assert n["README.md"]["category"] == "Overview" and n["README.md"]["role"] == "index"
    assert [c["name"] for c in g["categories"]][:3] == ["Overview", "Topics", "People"]
    assert {c["name"]: c["count"] for c in g["categories"]}["People"] == 2
    assert all(c["color"].startswith("#") and len(c["color"]) == 7 for c in g["categories"])
    assert G.color_for("Recipes") == G.color_for("Recipes") != G.color_for("Travel")        # an unknown folder: the same colour every run
    assert all(x["origin"] == "arjunos" for x in g["nodes"])


def test_topic_links_connect_topics_to_the_notes_they_mention(kb):
    g = kb.graph(); n = by_id(g); e = edge_set(g)
    assert [i for i in n if i.startswith("Topics/")] and not [i for i in n if i.startswith("Timeline/")]
    linked = {pair for pair in e if pair[2] == 0}
    assert any("Topics/" in a + b and "People/Alex Rivera.md" in (a, b) for a, b, _ in linked)
    assert n["People/Alex Rivera.md"]["degree"] >= 1 and n["People/Priya Shah.md"]["degree"] >= 1


def test_the_readme_table_of_contents_is_flagged_not_dropped(kb):
    g = kb.graph(); n = by_id(g); ids = [x["id"] for x in g["nodes"]]
    readme = ids.index("README.md")
    kinds = [k for a, b, k in g["edges"] if readme in (a, b)]
    assert kinds and set(kinds) == {1}                                                    # every README edge is an index edge
    assert n["README.md"]["degree"] == 0                                                  # so it does not inflate the README's size
    assert g["stats"]["orphans"] == 0                                                     # and the overview is never reported as an orphan


def test_user_notes_join_the_graph_with_their_links_and_dangling_links_are_only_counted(kb):
    root = kb.kb_root()
    (root / "Projects").mkdir()
    (root / "Projects" / "Mine.md").write_text("# Mine\n\nTalk to [[Alex Rivera]] and [[priya shah]] about [[Does Not Exist]] #idea\n", encoding="utf-8")
    kb.refresh()
    g = kb.graph(); n = by_id(g); e = edge_set(g)
    assert n["Projects/Mine.md"]["origin"] == "yours" and n["Projects/Mine.md"]["category"] == "Projects" and n["Projects/Mine.md"]["tags"] == ["idea"]
    assert ("People/Alex Rivera.md", "Projects/Mine.md", 0) in e and ("People/Priya Shah.md", "Projects/Mine.md", 0) in e      # case-insensitive, like the vault
    assert g["stats"]["unresolved"] == 1 and n["Projects/Mine.md"]["degree"] == 2
    assert {t["tag"] for t in g["tags"]} == {"idea"}


def test_self_links_and_two_way_links_make_one_edge(kb):
    root = kb.kb_root()
    (root / "A.md").write_text("# A\n[[A]] [[B]] [[B]]\n", encoding="utf-8"); (root / "B.md").write_text("# B\n[[A]]\n", encoding="utf-8")
    kb.refresh(); g = kb.graph(); e = edge_set(g)
    assert [x for x in e if "A.md" in x and "B.md" in x] == [("A.md", "B.md", 0)]
    assert by_id(g)["A.md"]["degree"] == 1


def test_resolution_matches_the_vault_index_for_every_link(kb):
    """The map and a click inside a note must lead to the same note: compare with VaultIndex.resolve on every stored link, with awkward names."""
    root = kb.kb_root()
    (root / "x" / "deep").mkdir(parents=True); (root / "y").mkdir()
    (root / "x" / "Same.md").write_text("# Same\n", encoding="utf-8"); (root / "y" / "Same.md").write_text("# Same\n", encoding="utf-8")
    (root / "x" / "deep" / "Same.md").write_text("# Same\n", encoding="utf-8")
    (root / "Al.md").write_text("---\naliases: [Nickname]\n---\n# Al\n", encoding="utf-8")
    (root / "L.md").write_text("# L\n[[Same]] [[x/Same]] [[y/Same]] [[nickname]] [[Al]] [[zz/Al]] [[People/Alex Rivera#Heading]] [[Missing]]\n", encoding="utf-8")
    kb.refresh()
    notes, links = kb.index.snapshot()
    r = G.Resolver(notes)
    assert links
    for src, dst in links: assert r.resolve(dst) == kb.index.resolve(dst), (src, dst)


def test_unchanged_short_circuit_and_live_updates(kb):
    g = kb.graph(); v = g["version"]
    assert kb.graph(known=v) == {"version": v, "unchanged": True}
    (kb.kb_root() / "New.md").write_text("# New\n[[Alex Rivera]]\n", encoding="utf-8")
    kb._last_refresh = 0.0                                                                  # the folder is re-checked on the next ask
    g2 = kb.graph(known=v)
    assert not g2["unchanged"] and g2["version"] != v and "New.md" in by_id(g2)
    (kb.kb_root() / "New.md").unlink(); kb._last_refresh = 0.0
    assert "New.md" not in by_id(kb.graph())


def test_version_follows_content_changes_even_at_equal_size(kb):
    v = kb.graph()["version"]
    p = kb.kb_root() / "People" / "Priya Shah.md"
    text = p.read_text(encoding="utf-8"); p.write_text(text.replace("thesis", "THESIS"), encoding="utf-8")
    os.utime(p, (T0 + 100, T0 + 100)); kb._last_refresh = 0.0
    assert kb.graph()["version"] != v


def test_truncation_keeps_the_index_and_the_most_connected_notes(kb):
    root = kb.kb_root()
    (root / "Hub").mkdir()
    (root / "Hub" / "Hub.md").write_text("# Hub\n" + " ".join(f"[[Leaf {i}]]" for i in range(30)), encoding="utf-8")
    for i in range(30): (root / "Hub" / f"Leaf {i}.md").write_text(f"# Leaf {i}\n", encoding="utf-8")
    kb.refresh(); full = kb.graph()
    g = kb.graph(max_nodes=12); n = by_id(g)
    assert g["truncated"] and g["total"] == full["total"] and len(g["nodes"]) == 12
    assert "README.md" in n and "Hub/Hub.md" in n                                           # the overview and the best-connected note survive
    assert all(a < 12 and b < 12 for a, b, _ in g["edges"])                                  # no edge points at a dropped note
    assert n["Hub/Hub.md"]["degree"] == sum(1 for a, b, k in g["edges"] if k == 0 and "Hub/Hub.md" == g["nodes"][a]["id"] or k == 0 and "Hub/Hub.md" == g["nodes"][b]["id"])


def test_missing_or_empty_folder_gives_an_honest_empty_map(tmp_path):
    st = SettingsStore(tmp_path / "s.json"); st.update(knowledge_path=str(tmp_path / "nowhere"))
    kn = KnowledgeService(st, tmp_path / "state", home=tmp_path)
    g = kn.graph()
    assert g["exists"] is False and g["nodes"] == [] and g["version"] == "empty" and g["root"].endswith("nowhere")
    (tmp_path / "nowhere").mkdir(); g = kn.graph()
    assert g["exists"] is True and g["nodes"] == [] and g["stats"]["notes"] == 0
    kn.close()


def test_building_the_map_never_changes_the_folder(kb):
    def snap():
        return {str(p.relative_to(kb.kb_root())): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in kb.kb_root().rglob("*") if p.is_file()}
    before = snap()
    kb.graph(); kb.graph_search("Alex"); kb.read_note("People/Alex Rivera.md")
    assert snap() == before


# ============================================================ reading a note
def test_read_note_returns_text_links_and_backlinks(kb):
    n = kb.read_note("People/Alex Rivera.md")
    assert n["title"] == "Alex Rivera" and n["category"] == "People" and n["origin"] == "arjunos" and "Moving plans" in n["body"]
    assert [b["title"] for b in n["backlinks"]] and any(b["path"].startswith("Topics/") for b in n["backlinks"])
    t = kb.read_note(next(b["path"] for b in n["backlinks"] if b["path"].startswith("Topics/")))
    assert {"name": "Alex Rivera", "path": "People/Alex Rivera.md"} in t["links"]
    r = kb.read_note("README.md")
    assert r["links"] and all(l["path"] for l in r["links"])


def test_read_note_dedupes_links_and_shortens_very_long_notes(kb):
    root = kb.kb_root()
    (root / "Long.md").write_text("# Long\n[[Alex Rivera]] [[alex rivera]]\n\n" + "\n".join("line %d" % i for i in range(20_000)), encoding="utf-8"); kb.refresh()
    n = kb.read_note("Long.md", max_chars=1000)
    assert n["truncated"] and len(n["body"]) < 1200 and "longer" in n["body"]
    assert len(kb.read_note("Long.md")["links"]) == 1


def test_read_note_redacts_secrets(kb):
    (kb.kb_root() / "Keys.md").write_text("# Keys\nthe key is sk-ant-api03-" + "A" * 40 + "\n", encoding="utf-8"); kb.refresh()
    assert "sk-ant-api03-" + "A" * 40 not in kb.read_note("Keys.md")["body"]


@pytest.mark.parametrize("bad,status", [("../etc/passwd", 400), ("/etc/passwd", 400), ("People/../../x.md", 400), (".arjunos-knowledge.json", 400), ("People/Alex Rivera.txt", 400),
                                        ("", 400), ("People/Nobody.md", 404)])
def test_read_note_refuses_escapes_hidden_files_and_missing_notes(kb, bad, status):
    with pytest.raises(KnowledgeError) as e: kb.read_note(bad)
    assert e.value.status == status


def test_read_note_will_not_follow_a_symlink_out_of_the_folder(kb, tmp_path):
    outside = tmp_path / "secret.md"; outside.write_text("# secret\nprivate\n", encoding="utf-8")
    link = kb.kb_root() / "Escape.md"
    try: link.symlink_to(outside)
    except OSError: pytest.skip("symlinks unavailable")
    with pytest.raises(KnowledgeError): kb.read_note("Escape.md")
    kb.refresh(); assert "Escape.md" not in by_id(kb.graph())                               # and it is not on the map either


# ============================================================ search
def test_graph_search_finds_notes_with_short_excerpts(kb):
    hits = kb.graph_search("thesis")
    assert hits and hits[0]["path"] == "People/Priya Shah.md" and "thesis" in hits[0]["excerpt"].lower() and len(hits[0]["excerpt"]) <= G.EXCERPT + 2
    assert kb.graph_search("Priya")[0]["title_match"] is True
    assert kb.graph_search("   ") == [] and kb.graph_search("zzzzqqqq") == []


def test_excerpt_centres_on_the_match_and_removes_secrets():
    text = "word " * 60 + "NEEDLE here " + "tail " * 60
    ex = G.excerpt(text, ["needle"])
    assert "NEEDLE" in ex and ex.startswith("…") and ex.endswith("…") and len(ex) <= G.EXCERPT + 4
    assert G.excerpt("short note", ["x"]) == "short note"
    assert "sk-ant-api03-" + "B" * 40 not in G.excerpt("key sk-ant-api03-" + "B" * 40, ["key"])


# ============================================================ HTTP
async def test_routes_serve_graph_note_and_search(tmp_path):
    from jarvis_bridge.api.server import create_app
    app = create_app(tmp_path / "st", "t" * 40, offline=True)
    h = {"Authorization": "Bearer " + "t" * 40}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:1", headers={**h, "Host": "127.0.0.1:1"}) as c:
        await c.put("/v1/settings", json={"knowledge_path": str(tmp_path / "kb")})
        r = await c.get("/v1/knowledge/graph"); assert r.status_code == 200 and r.json()["nodes"] == [] and r.json()["exists"] is False
        KB.publish(tmp_path / "kb", KB.plan(drafts(), portrait="A test portrait of the folder that is long enough.", now=T0))
        g = (await c.get("/v1/knowledge/graph")).json()
        assert g["exists"] and len(g["nodes"]) >= 8 and g["edges"] and g["stats"]["links"] > 0
        assert (await c.get("/v1/knowledge/graph", params={"known": g["version"]})).json() == {"version": g["version"], "unchanged": True}
        n = await c.get("/v1/knowledge/note", params={"path": "People/Alex Rivera.md"}); assert n.status_code == 200 and n.json()["title"] == "Alex Rivera"
        assert (await c.get("/v1/knowledge/note", params={"path": "../x.md"})).status_code == 400
        assert (await c.get("/v1/knowledge/note", params={"path": "Nope.md"})).status_code == 404
        s = (await c.get("/v1/knowledge/graph/search", params={"q": "hike"})).json()["results"]; assert s and s[0]["path"].startswith("Groups/")
        assert (await c.get("/v1/knowledge/graph", params={"max_nodes": 1})).json()["total"] == g["total"]      # a silly limit is clamped, not an error
    bare = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:1", headers={"Host": "127.0.0.1:1"})
    async with bare:
        assert (await bare.get("/v1/knowledge/graph")).status_code in (401, 403)                      # the map is behind the same token as everything else


# ============================================================ keeping the open map cheap
def test_an_expensive_folder_is_rechecked_less_often_so_the_open_map_stays_cheap(kb):
    assert kb.graph_refresh_interval() == 5.0                           # a small folder: the floor
    kb._scan_cost = 0.2; assert kb.graph_refresh_interval() == 8.0      # 0.2 s per scan -> at most ~2.5% of a core
    kb._scan_cost = 10.0; assert kb.graph_refresh_interval() == 60.0    # capped: edits still show up within a minute
    t = [1000.0]; kb._clock = lambda: t[0]; kb._last_refresh = t[0]; kb._scan_cost = 0.2
    v1 = kb.graph()["version"]
    (kb.kb_root() / "Notes").mkdir(exist_ok=True); (kb.kb_root() / "Notes" / "Later.md").write_text("# Later\n", encoding="utf-8")
    t[0] += 6; assert kb.graph()["version"] == v1                       # 6 s < 8 s: not re-scanned yet
    t[0] += 3; assert "Notes/Later.md" in by_id(kb.graph())             # 9 s: now it is
