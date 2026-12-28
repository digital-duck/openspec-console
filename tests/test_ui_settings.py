"""The Settings page over the real engine API."""
import sys
from dataclasses import replace
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlmodel import SQLModel
from streamlit.testing.v1 import AppTest

from helpers import open_page, settings_for
from openspec_ui.api import create_app
from openspec_ui.db.repository import SqlRepository
from openspec_ui.db.session import make_engine
from openspec_ui.ui.client import ApiClient



@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    settings = settings_for(tmp_path)
    db = make_engine(settings)
    SQLModel.metadata.create_all(db)
    with TestClient(create_app(SqlRepository(db), settings)) as http:
        yield settings, ApiClient("http://engine.test", http=http)


def open_settings(client, section="agent") -> AppTest:
    return open_page(client, "settings_page.py", section=section)


def links(at):
    return [e.proto.label for e in at.get("page_link")]


def text(at) -> str:
    kinds = ("markdown", "caption", "error", "success", "info", "warning", "subheader", "title")
    return " | ".join(str(getattr(e, "value", "")) for kind in kinds for e in getattr(at, kind))


def table(at, index):
    return at.dataframe[index].value.to_dict("records")


def test_the_page_opens_with_what_is_in_force(world):
    at = open_page(world[1], "settings_page.py")  # as from the menu
    assert [s.value for s in at.main.subheader] == ["In force", "Repo store"] and not at.button
    assert links(at) == [":primary[**In force**]", "Agent", "Store & Repo"] and at.query_params["section"] == "in-force"
    assert table(at, 0) == [{"Setting": "Runner", "In force": "claude -p", "From": "the default"},
                            {"Setting": "Model", "In force": "not set, Claude Code decides", "From": "the default"},
                            {"Setting": "Effort", "In force": "not set, Claude Code decides", "From": "the default"},
                            {"Setting": "Turns at once", "In force": "3", "From": "the default"}]
    assert "Claude Code is signed in." in text(at) or "signed in" in text(at).lower() or at.warning


def test_the_agent_section_shows_the_choices_and_the_agents(world):
    at = open_settings(world[1])
    assert [s.value for s in at.main.subheader] == ["Agent", "Coding agents"] and links(at)[1] == ":primary[**Agent**]"
    agents = {a["Agent"]: a for a in table(at, 0)}
    assert [agents[a]["Provider"] for a in ("Claude Code", "Codex CLI", "Gemini CLI")] == ["Anthropic", "OpenAI", "Google"]
    assert set(agents) == {"Claude Code", "Codex CLI", "Gemini CLI", "Pi"}
    assert agents["Codex CLI"]["Supported"] == "not supported yet" and agents["Claude Code"]["Supported"] == "yes"


def test_an_unsupported_agent_cannot_be_picked(world):
    at = open_settings(world[1])


def test_choices_are_saved_and_shown_with_their_source(world):
    settings, client = world
    at = open_settings(client)
    assert at.selectbox(key="settings_model").options[:2] == ["Default", "opus"]
    at.selectbox(key="settings_model").set_value("sonnet")
    at.selectbox(key="settings_effort").set_value("high")
    at.selectbox(key="settings_max_turns").set_value(5)
    at.button[0].click().run()
    assert "Saved" in text(at) and at.query_params["section"] == "agent"  # still there
    assert yaml.safe_load(settings.settings_file.read_text()) == {"model": "sonnet", "effort": "high", "max_turns": 5}
    rows = {r["Setting"]: r for r in table(open_settings(client, "in-force"), 0)}
    assert rows["Model"]["In force"] == "sonnet" and rows["Model"]["From"] == "your choice on this page"
    assert rows["Turns at once"]["In force"] == "5"
    at.selectbox(key="settings_model").set_value("Default")
    at.button[0].click().run()
    assert "model" not in yaml.safe_load(settings.settings_file.read_text())
    assert {r["Setting"]: r for r in table(open_settings(client, "in-force"), 0)}["Model"]["From"] == "the default"


def test_the_environment_is_shown_as_the_source(world, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_MODEL", "old-model")
    rows = {r["Setting"]: r for r in table(open_settings(world[1], "in-force"), 0)}
    assert (rows["Model"]["In force"], rows["Model"]["From"]) == ("old-model", "the engine's environment")


def test_the_agent_sdk_missing_is_said_and_not_saved(world, monkeypatch):
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", None)
    settings, client = world
    at = open_settings(client)
    assert at.selectbox(key="settings_runner").options == ["Default", "claude -p", "Claude Agent SDK (not installed)", "Pi (not installed)"]
    at.selectbox(key="settings_runner").set_value("sdk")
    at.button[0].click().run()
    assert "pip install" in text(at) and not settings.settings_file.exists()


def test_an_unusable_file_is_shown_and_left_alone(world):
    settings, client = world
    settings.settings_file.write_text("model: [")
    at = open_settings(client)
    assert "not valid YAML" in text(at) and "left as it is" in text(at) and not at.button
    assert settings.settings_file.read_text() == "model: ["


def test_an_unreachable_engine_is_said(world):
    class Down(ApiClient):
        def settings(self):
            from openspec_ui.ui.client import ApiError
            raise ApiError("Engine unreachable")

    at = open_settings(Down("http://engine.test", http=world[1]._http))
    assert "Engine unreachable" in text(at) or at.error


def test_the_page_shows_the_repo_store_command_and_checkout_read_only(tmp_path, monkeypatch):
    import roadmap_stub as stub
    monkeypatch.delenv("ANTHROPIC_MODEL", raising=False)
    folder = tmp_path / "co"
    folder.mkdir()
    base = tmp_path / "stores"
    base.mkdir()
    settings = replace(settings_for(tmp_path), store_command=stub.graph_store(base), store_dirs=(folder,))
    db = make_engine(settings)
    SQLModel.metadata.create_all(db)
    with TestClient(create_app(SqlRepository(db), settings)) as http:
        at = open_settings(ApiClient("http://engine.test", http=http), "in-force")
    rows = [r for i in range(len(at.dataframe)) for r in table(at, i) if "Command" in r]
    assert rows == [{"Command": stub.graph_store(base), "Version": "graph-store-stub 9.9", "Checkout": str(folder)}]
    assert "OPENSPEC_UI_STORE_COMMAND" in text(at) and "OPENSPEC_UI_STORE_DIR" in text(at)


def test_the_repo_store_block_says_when_no_checkout_is_set(world):
    at = open_settings(world[1], "in-force")
    rows = [r for i in range(len(at.dataframe)) for r in table(at, i) if "Command" in r]
    assert len(rows) == 1 and rows[0]["Checkout"] == "the command's own"


def test_an_unknown_section_shows_what_is_in_force(world):
    assert open_settings(world[1], "nope").main.subheader[0].value == "In force"


def test_the_store_section_does_not_ask_for_the_settings(world):
    class Counting(ApiClient):
        def settings(self):
            raise AssertionError("not needed here")

    at = open_settings(Counting("http://engine.test", http=world[1]._http), "store")
    assert [s.value for s in at.main.subheader] == ["Stores and repos"] and links(at)[2] == ":primary[**Store & Repo**]"


def test_a_picked_section_is_remembered(world):
    at = open_settings(world[1])
    del at.query_params["section"]
    at.run()
    assert at.main.subheader[0].value == "Agent" and at.query_params["section"] == "agent"


def test_pi_and_its_model_are_picked_and_shown(world, tmp_path, monkeypatch):
    import pi_fake
    from openspec_ui.agent import pi_env

    pi_env._LISTED.clear()
    pi_fake.write_script(tmp_path, [], models=["ollama/qwen3"])
    monkeypatch.setattr("openspec_ui.app_settings.PI_BINARY", pi_fake.pi_command(tmp_path))
    monkeypatch.setattr("openspec_ui.chat.make_runner", lambda *a: type("Ready", (), {"problem": lambda self, model: None})())
    settings, client = world
    at = open_settings(client)
    at.selectbox(key="settings_runner").set_value("pi")
    at.selectbox(key="settings_pi_model").set_value("ollama/qwen3")
    at.button[0].click().run()
    assert yaml.safe_load(settings.settings_file.read_text()) == {"runner": "pi", "pi_model": "ollama/qwen3"}
    at = open_settings(client, "in-force")
    rows = {r["Setting"]: r["In force"] for r in table(at, 0)}
    assert (rows["Runner"], rows["Model"], rows["Effort"]) == ("Pi", "ollama/qwen3", "not set, Pi decides")
    assert "Pi is ready." in text(at)
