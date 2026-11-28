"""Import smoke tests: the package must import without a session or network."""

import importlib

TOOLS = {
    "whoami",
    "profile",
    "user_posts",
    "media_info",
    "media_download",
    "threads",
    "thread_read",
    "thread_send",
    "thread_media",
    "followers",
    "following",
    "not_following_back",
    "search",
}


def test_package_imports_with_version():
    pkg = importlib.import_module("insta_mcp")
    assert pkg.__version__


def test_console_entrypoints_exist():
    from insta_mcp.server import main as serve
    from insta_mcp.session import login, logout

    assert callable(serve)
    assert callable(login)
    assert callable(logout)


def test_tool_surface_and_no_bulk_actions():
    """The package is a server: 13 tools, and no follow/unfollow/comment."""
    mod = importlib.import_module("insta_mcp.insta_mcp")
    for name in TOOLS:
        assert callable(getattr(mod, name)), f"missing tool: {name}"
    for banned in ("follow", "unfollow", "comment", "upload_photo"):
        assert not hasattr(mod, banned), f"unexpected tool: {banned}"


def test_cli_modules_are_gone():
    for gone in ("insta_mcp.insta_cli", "insta_mcp.insta_tools"):
        try:
            importlib.import_module(gone)
        except ModuleNotFoundError:
            continue
        raise AssertionError(f"{gone} should not ship")


def test_helpers_translate_types_without_side_effects():
    helpers = importlib.import_module("insta_mcp.helpers")
    assert helpers.human_media_type(1) == "photo"
    assert helpers.human_media_type(8) == "album"
    assert helpers.human_media_type(99) == "99"
    assert helpers.session_path().name == "session.json"


def test_missing_session_is_a_tool_error_not_a_crash(monkeypatch, tmp_path):
    monkeypatch.setenv("INSTA_CLI_CONFIG", str(tmp_path / "no-such-dir"))
    helpers = importlib.import_module("insta_mcp.helpers")
    mod = importlib.import_module("insta_mcp.insta_mcp")
    importlib.reload(helpers)
    importlib.reload(mod)
    try:
        mod._client()
    except Exception as exc:  # noqa: BLE001 - ToolError
        assert "session" in str(exc).lower()
        assert "insta-mcp-login" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected a ToolError for a missing session")


def test_sessionid_cleaning():
    from insta_mcp.session import clean_sessionid

    assert clean_sessionid("  12345abc  ") == "12345abc"
    assert clean_sessionid('"12345abc"') == "12345abc"
    assert clean_sessionid("sessionid=12345abc") == "12345abc"
    assert clean_sessionid("SESSIONID=12345abc") == "12345abc"
