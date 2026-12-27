import pytest

from openspec_ui.cli import _parser, main


def test_only_serve_ui_and_migrate_remain(capsys):
    commands = _parser()._subparsers._group_actions[0].choices
    assert sorted(commands) == ["migrate", "serve", "ui"]  # the retired workflow commands stay gone; `migrate` makes the database
    assert _parser().parse_args(["serve", "--demo"]).demo is True
    for gone in ("runs", "new", "advance", "decide", "answer", "trace", "status", "reindex"):
        with pytest.raises(SystemExit):
            main([gone])
    assert "invalid choice" in capsys.readouterr().err


@pytest.fixture
def started(tmp_path, monkeypatch):
    """The addresses `serve` listened on, with a current database."""
    import uvicorn

    hosts = []
    monkeypatch.setattr(uvicorn, "run", lambda app, host, port: hosts.append(host))
    monkeypatch.setenv("OPENSPEC_UI_DATABASE_URL", f"sqlite:///{tmp_path / 'c.sqlite3'}")
    monkeypatch.setenv("OPENSPEC_UI_SETTINGS_FILE", str(tmp_path / "settings.yaml"))
    assert main(["migrate"]) == 0
    return hosts


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", "example.org", ""])
def test_serve_refuses_an_address_others_can_reach(started, monkeypatch, capsys, host):
    monkeypatch.setenv("OPENSPEC_UI_BIND_HOST", host)
    assert main(["serve", "--demo"]) == 1 and started == []
    err = capsys.readouterr().err
    assert "OPENSPEC_UI_BIND_HOST" in err and "private network" in err


@pytest.mark.parametrize("host", [None, "localhost", "127.0.0.1", "::1"])
def test_serve_starts_on_loopback(started, monkeypatch, host):
    if host:
        monkeypatch.setenv("OPENSPEC_UI_BIND_HOST", host)
    assert main(["serve", "--demo"]) == 0 and started == [host or "127.0.0.1"]


def test_the_api_url_of_an_ipv6_address_is_bracketed():
    from openspec_ui.config import load_settings

    assert load_settings({"OPENSPEC_UI_BIND_HOST": "::1"}).api_url == "http://[::1]:8001"
