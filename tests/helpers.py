"""Shared test scaffolding."""

from pathlib import Path

from streamlit.testing.v1 import AppTest

from openspec_ui.config import Settings

APP = str(Path(__file__).parents[1] / "src" / "openspec_ui" / "ui" / "app.py")


def settings_for(tmp_path: Path) -> Settings:
    return Settings(database_url=f"sqlite:///{tmp_path / 'db.sqlite'}", worktree_dir=tmp_path / "wts",
                    settings_file=tmp_path / "settings.yaml")


def open_page(client, page: str | None = "console_page.py", timeout: float = 30, **query) -> AppTest:
    """The app on one of its pages; None: at the plain address. The board, which refreshes roadmaps, is not run on the way."""
    at = AppTest.from_file(APP, default_timeout=timeout)
    at.session_state["_client"] = client
    if page:
        at.switch_page(page)
    at.query_params.update(query)
    at.run()
    assert not at.exception, at.exception
    return at
