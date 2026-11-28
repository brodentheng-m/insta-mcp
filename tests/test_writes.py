"""Behavior tests that must hold without a session or network.

The safety properties here are the reason the write tools exist at all:
dry-run by default, one target per call, and a hard session budget.
"""

import importlib

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from insta_mcp import limits

# --- write budget / pacing -------------------------------------------------


def test_write_budget_blocks_after_limit():
    b = limits.WriteBudget(limit=2, window=3600)
    b.spend("a")
    b.spend("b")
    with pytest.raises(limits.RateLimited) as exc:
        b.spend("c")
    assert "write budget exhausted" in str(exc.value)


def test_write_budget_zero_means_unlimited():
    b = limits.WriteBudget(limit=0, window=3600)
    for _ in range(50):
        b.spend("x")
    assert b.status()["remaining"] == 0


def test_throttle_penalize_doubles_and_caps():
    t = limits.Throttle(min_gap=1, max_gap=1)
    first = t.penalize()
    second = t.penalize()
    assert second > first
    for _ in range(20):
        last = t.penalize()
    assert last <= limits.MAX_WRITE_BACKOFF


def test_rate_limit_detection_backs_off():
    t = limits.Throttle(min_gap=1, max_gap=1)
    limits.throttle = t
    class RateLimitError(Exception):
        pass
    hint = limits.rate_limit_hint(RateLimitError("Please wait a few minutes"))
    assert hint and "backing off" in hint
    assert limits.rate_limit_hint(ValueError("unrelated")) is None


# --- dry-run is the default for every write tool ---------------------------


def test_every_write_tool_defaults_to_dry_run():
    """A tool that changes Instagram state must default to dry_run=True."""
    writes = importlib.import_module("insta_mcp.writes")
    write_tools = [
        writes.publish,
        writes.media_delete,
        writes.interact,
        writes.follow,
        writes.follow_requests,
        writes.thread_action,
        writes.thread_send_media,
        writes.account,
    ]
    import inspect

    for fn in write_tools:
        sig = inspect.signature(fn)
        if "dry_run" in sig.parameters:
            assert sig.parameters["dry_run"].default is True, fn.__name__
        else:  # pragma: no cover
            raise AssertionError("%s has no dry_run parameter" % fn.__name__)


def test_media_delete_requires_confirm():
    writes = importlib.import_module("insta_mcp.writes")
    with pytest.raises(ToolError) as exc:
        writes.media_delete("https://www.instagram.com/p/abc/", confirm=False)
    assert "confirm=true" in str(exc.value)


def test_publish_rejects_bad_kind_and_paths(tmp_path):
    writes = importlib.import_module("insta_mcp.writes")
    with pytest.raises((ToolError, ValueError)):
        writes.publish(kind="nonsense", paths=["/tmp/x.jpg"])
    with pytest.raises(ToolError):
        writes.publish(kind="photo", paths=[str(tmp_path / "missing.jpg")])
    # a real file, dry run: validates and returns without a session/network
    img = tmp_path / "a.jpg"
    img.write_bytes(b"x")
    out = writes.publish(kind="photo", paths=[str(img)], caption="hi")
    assert out["dry_run"] is True
    assert out["result"].startswith("validated only")


def test_publish_enforces_caption_limit(tmp_path):
    writes = importlib.import_module("insta_mcp.writes")
    img = tmp_path / "a.jpg"
    img.write_bytes(b"x")
    with pytest.raises(ToolError) as exc:
        writes.publish(kind="photo", paths=[str(img)], caption="x" * 2300)
    assert "2200" in str(exc.value)


def test_follow_rejects_bulk_shapes():
    """follow() takes ONE username; there is no list form to loop over."""
    import inspect

    writes = importlib.import_module("insta_mcp.writes")
    params = inspect.signature(writes.follow).parameters
    assert "username" in params
    assert "usernames" not in params


def test_interact_rejects_unknown_action():
    writes = importlib.import_module("insta_mcp.writes")
    with pytest.raises(ToolError) as exc:
        writes.interact(action="superlike", url_or_code="x")
    assert "action must be" in str(exc.value)
