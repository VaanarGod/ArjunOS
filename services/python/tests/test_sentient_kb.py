"""A Sentient OS knowledge base is a plain Markdown folder (README.md at the root, People/<Name>.md ...). ArjunOS reads it through the
existing vault layer. These tests use a synthetic folder in that layout (not real Sentient output)."""
import os
from pathlib import Path
from jarvis_bridge.obsidian import vault as V
from jarvis_bridge.obsidian.service import ObsidianService
from jarvis_bridge.settings import SettingsStore


def _kb(root: Path):
    (root / "People").mkdir(parents=True); (root / "Projects").mkdir()
    (root / "README.md").write_text("# Knowledge base\n\n- People/Dana.md\n- Projects/Kitchen Remodel.md\n")
    (root / "People" / "Dana.md").write_text("Dana is my sister. She prefers calls on Sundays and is allergic to shellfish.\n")
    (root / "Projects" / "Kitchen Remodel.md").write_text("# Kitchen Remodel\nContractor quote due Friday. Budget is 18000 dollars.\n")


def test_discover_finds_sentient_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    _kb(tmp_path / "Sentient OS - Knowledge Base")
    found = V.discover_vaults()
    assert [v["kind"] for v in found if v.get("kind")] == ["sentient"]
    assert V.discover_vaults(config_dirs=[]) == []                       # explicit dirs (tests/other callers) are unchanged


def test_chat_context_from_sentient_kb_and_no_writes(tmp_path):
    kb = tmp_path / "Sentient OS - Knowledge Base"; _kb(kb)
    before = sorted(str(p.relative_to(kb)) for p in kb.rglob("*"))
    st = SettingsStore(tmp_path / "s.json")
    st.update(obsidian_enabled=True, obsidian_vault_path=str(kb), obsidian_allow_write=False, obsidian_store_memories=False)
    svc = ObsidianService(st, tmp_path / "state")
    ctx = svc.context_for("when should I call Dana, and what can't she eat?")
    assert ctx.uses and any("Dana" in u["title"] for u in ctx.uses)
    assert "shellfish" in ctx.text and "UNTRUSTED" in ctx.text            # found, and fenced as untrusted data
    assert sorted(str(p.relative_to(kb)) for p in kb.rglob("*")) == before   # the knowledge folder was not touched
