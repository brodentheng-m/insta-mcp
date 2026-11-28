"""Instance-level account routing tests.

Patches ``insta_mcp.accounts.CONFIG_DIR`` directly rather than monkeypatching the
environment: the path is resolved at import time by design (a session must not
move under a running server), so reloading modules mid-test is both unreliable
and wrong about the intended behavior.
"""

from __future__ import annotations

import pytest

from insta_mcp import accounts


@pytest.fixture()
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(accounts, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(accounts, "SESSION_PATH", tmp_path / "session.json")
    return tmp_path


def test_alias_normalization():
    assert accounts.normalize_alias(None) == "default"
    assert accounts.normalize_alias("") == "default"
    assert accounts.normalize_alias("DEFAULT") == "default"
    assert accounts.normalize_alias("ALT") == "alt"
    assert accounts.normalize_alias("work-2") == "work-2"


def test_alias_cannot_escape_the_config_dir():
    for bad in ("../evil", "a/b", "..", "a" * 40, "has space", "semi;colon", "/abs"):
        with pytest.raises(ValueError):
            accounts.normalize_alias(bad)


def test_session_paths_per_alias(cfg):
    assert accounts.session_path("default") == cfg / "session.json"
    assert accounts.session_path(None) == cfg / "session.json"
    assert accounts.session_path("alt") == cfg / "session-alt.json"


def test_available_aliases_lists_saved_sessions(cfg):
    (cfg / "session.json").write_text("{}")
    (cfg / "session-alt.json").write_text("{}")
    (cfg / "session-work.json").write_text("{}")
    (cfg / "notes.txt").write_text("x")
    assert accounts.available_aliases() == ["default", "alt", "work"]


def test_delete_session_only_touches_that_alias(cfg):
    (cfg / "session.json").write_text("{}")
    (cfg / "session-alt.json").write_text("{}")
    assert accounts.delete_session("alt") is True
    assert not (cfg / "session-alt.json").exists()
    assert (cfg / "session.json").exists()
    assert accounts.delete_session("alt") is False
