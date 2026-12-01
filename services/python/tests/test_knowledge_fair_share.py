"""ArjunOS fixes: every source gets a share of a run (folders listed after busy chats are not starved), and a chosen folder inside
another chosen folder is read once."""
from pathlib import Path
from test_knowledge_pipeline import FakeConn, Gen, opts
from jarvis_bridge.knowledge.cyclestore import CycleStore
from jarvis_bridge.knowledge.files import build_sources
from jarvis_bridge.knowledge.models import Bucket, Candidate
from jarvis_bridge.knowledge.runner import run


class Conn(FakeConn):
    """FakeConn with item ids of its own, so two sources never share an item."""
    def buckets(self, since=None):
        return [Bucket(self.key, [(k, Candidate(c.id.replace("/x/", f"/{self.key[5:]}/"), c.kind, c.item_date, c.metadata)) for k, c in b.items])
                for b in super().buckets(since)]


async def test_later_sources_get_a_share_of_the_run():
    st, gen = CycleStore(), Gen()
    chats, folder = Conn(50, key="file:chats"), Conn(50, key="file:folder")
    r = await run([chats, folder], st, gen, opts(max_items=20))
    assert r.capped and r.progress.done == 20
    assert {n.bucket for n in st.notes()} == {"file:chats", "file:folder"}
    assert sum(1 for n in st.notes() if n.bucket == "file:folder") == 10


async def test_unused_share_moves_to_the_next_source():
    st, gen = CycleStore(), Gen()
    r = await run([Conn(3, key="file:a"), Conn(50, key="file:b")], st, gen, opts(max_items=20))
    assert r.progress.done == 20 and sum(1 for n in st.notes() if n.bucket == "file:b") == 17


def test_a_folder_inside_another_chosen_folder_is_read_once(tmp_path):
    (tmp_path / "Downloads").mkdir(); (tmp_path / "Downloads" / "a.txt").write_text("hello there")
    (tmp_path / "Other").mkdir(); (tmp_path / "Other" / "b.txt").write_text("hello again")
    srcs = build_sources(["downloads", str(tmp_path)], home=tmp_path)
    home = next(s for s in srcs if s.root == tmp_path)
    assert "b.txt" in str(home.eligible_files()) and "a.txt" not in str(home.eligible_files())
