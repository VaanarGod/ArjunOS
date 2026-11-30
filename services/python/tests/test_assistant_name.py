"""The assistant's name chosen in setup reaches the system prompt; bad names are refused."""
import pytest
from jarvis_bridge.settings import BridgeSettings, SettingsStore
from jarvis_bridge.studio.prompt import PromptStore, PromptComposer


def test_name_goes_into_the_default_prompt(tmp_path):
    name = {"v": "Friday"}
    c = PromptComposer(PromptStore(tmp_path), None, None, name=lambda: name["v"])
    text = c.compose(personal=False).text
    assert text.startswith("You are Friday,") and "{name}" not in text
    name["v"] = "Nova"
    assert c.compose(personal=False).text.startswith("You are Nova,")
    assert PromptComposer(PromptStore(tmp_path / "b")).compose(personal=False).text.startswith("You are ArjunOS,")


def test_assistant_name_is_saved_trimmed_and_checked(tmp_path):
    s = SettingsStore(tmp_path / "settings.json")
    assert s.value.assistant_name == "ArjunOS"
    assert s.update(assistant_name="  Friday   Jr ").assistant_name == "Friday Jr"
    assert SettingsStore(tmp_path / "settings.json").value.assistant_name == "Friday Jr"
    for bad in ["", "   ", "x" * 41, "a{b}", "<script>"]:
        with pytest.raises(ValueError): s.update(assistant_name=bad)
    assert BridgeSettings().validate().assistant_name == "ArjunOS"
    assert s.update(assistant_name="a\nb").assistant_name == "a b"          # line breaks become spaces
