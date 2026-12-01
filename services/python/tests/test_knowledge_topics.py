"""Topics for the knowledge base: the local model names one topic per item, answers are cached, months and junk are refused, misses fall back."""
import json
from jarvis_bridge.knowledge import topics as T
from jarvis_bridge.knowledge.cyclestore import NoteDraft


def n(i, kind="file", folder="Downloads", title="GIS notes", src=None):
    return NoteDraft(f"i{i}", f"b{i}", kind, folder, src or f"/Users/me/Downloads/f{i}.pdf", title, f"Summary {i}.", 1.79e9 + i, False)


def test_parse_reads_json_and_refuses_dates():
    got = T.parse('Sure! {"topics": [{"i": 1, "topic": "gis"}, {"i": 2, "topic": "2026-11"}, {"i": 3, "topic": "November 2026"}, {"i": 9, "topic": "X"}, {"i": 4, "topic": "AP exams"}]}', 4)
    assert got == {1: "Gis", 4: "AP Exams"}
    assert T.parse("not json", 3) == {} and T.tidy("  family  ") == "Family" and T.tidy("GIS") == "GIS"


async def test_assign_batches_caches_and_reuses_existing_names():
    prompts = []
    async def gen(prompt, json=True):
        prompts.append(prompt)
        k = prompt.count("\n1. ") and len([l for l in prompt.splitlines() if l[:1].isdigit() and ". [" in l])
        return __import__("json").dumps({"topics": [{"i": i, "topic": "gis" if i % 2 else "Family"} for i in range(1, k + 1)]})
    notes = [n(i) for i in range(30)] + [n(99, kind="imessage", folder="Mom", title="Dinner")]
    all_, learned = await T.assign(notes, {"i0": "GIS"}, gen)
    assert len(prompts) == 2 and "existing: GIS" in prompts[0]                # 30 new items in batches of 25; cached i0 not asked
    assert all_["i0"] == "GIS" and set(all_.values()) == {"GIS", "Family"}      # "gis" reuses the existing spelling
    assert set(learned) == {x.item_id for x in notes}
    again, _ = await T.assign(notes, learned, gen); assert len(prompts) == 2 and again == all_   # nothing new: no model call


async def test_without_a_model_or_on_failure_it_falls_back():
    notes = [n(1, src="/Users/me/Documents/Taxes/a.pdf"), n(2, kind="whatsapp", folder="Sam"), n(3, kind="note", folder="Work")]
    all_, learned = await T.assign(notes, {}, None)
    assert all_ == {"i1": "Taxes", "i2": "Conversations", "i3": "Work"} and learned == {}
    async def broken(prompt, json=True): raise RuntimeError("model down")
    all_, learned = await T.assign(notes, {}, broken)
    assert all_["i1"] == "Taxes" and set(learned) == {"i1", "i2", "i3"}


async def test_one_off_topics_are_folded_into_the_big_ones():
    async def gen(prompt, json=True):
        k = len([l for l in prompt.splitlines() if l[:1].isdigit() and ". " in l])
        if prompt.startswith("Put each item"):                      # the fold-in pass: only names from the list count
            return __import__("json").dumps({"topics": [{"i": i, "topic": "family" if i == 1 else "Made Up"} for i in range(1, k + 1)]})
        return __import__("json").dumps({"topics": [{"i": i, "topic": ["Family", "School", "Travel"][i % 3] if i <= 9 else f"Odd {i}"} for i in range(1, k + 1)]})
    notes = [n(i) for i in range(20)]
    all_, _ = await T.assign(notes, {}, gen)
    names = set(all_.values())
    assert {"Family", "School", "Travel"} <= names and "Made Up" not in names
    assert sum(1 for t in all_.values() if t.startswith("Odd")) == 10          # one stray folded into Family, the rest fit nothing and keep theirs


async def test_embeddings_fold_one_off_topics_by_meaning():
    notes = [n(i, title=f"t{i}") for i in range(9)]
    have = {"i0": "Family", "i1": "Family", "i2": "School", "i3": "School", "i4": "Travel", "i5": "Travel", "i6": "Mom chat", "i7": "Exam 3", "i8": "Lego"}
    near = {"t0": 0, "t1": 0, "t6": 0, "t2": 1, "t3": 1, "t7": 1, "t4": 2, "t5": 2, "t8": 3}
    def embed(texts):
        out = []
        for t in texts:
            v = [0.0, 0.0, 0.0, 0.0]; v[near[t.split(".")[0]]] = 1.0; out.append(v)
        return out
    got = await T._refold_by_meaning(notes, have, embed)
    assert got["i6"] == "Family" and got["i7"] == "School" and got["i8"] == "Lego"        # Lego is close to nothing: keeps its own
    def broken(texts): raise RuntimeError("embedding model down")
    assert await T._refold_by_meaning(notes, have, broken) is None
    assert T.tidy("AP Physics Units &") == "AP Physics Units"
