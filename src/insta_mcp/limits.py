"""Adaptive pacing and write budgets.

Instagram blocks accounts for *action* bursts (likes, follows, comments, sends)
far more readily than for reads. Two independent guards live here:

1. ``Throttle`` — a minimum gap between write actions, jittered so the timing
   doesn't look mechanical, with exponential backoff that a caller can trigger
   after a rate-limit response.
2. ``WriteBudget`` — a hard ceiling on how many writes a single server *session*
   may perform. This is the backstop against an agent looping; it cannot be
   raised from inside a tool call.

Both are process-local. Restarting the server resets the budget — that is
deliberate: a session ceiling, not a lifetime account limit.

Reads are not throttled here; instagrapi's own ``request_timeout`` and the
per-tool pacing already keep list endpoints reasonable.
"""

from __future__ import annotations

import os
import random
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


MIN_GAP = _env_float("INSTA_MCP_MIN_WRITE_GAP", 6.0)        # seconds between writes
MAX_GAP = _env_float("INSTA_MCP_MAX_WRITE_GAP", 18.0)       # jitter ceiling
MAX_WRITE_BACKOFF = _env_float("INSTA_MCP_MAX_BACKOFF", 600.0)
DEFAULT_BUDGET = _env_int("INSTA_MCP_WRITE_BUDGET", 120)    # writes per server session
BUDGET_WINDOW = _env_float("INSTA_MCP_WRITE_BUDGET_WINDOW", 3600.0)  # rolling seconds


class RateLimited(RuntimeError):
    """Raised when a write would exceed the session budget."""


class Throttle:
    """Minimum-gap pacing with jitter and backoff for write actions."""

    def __init__(self, min_gap: float = MIN_GAP, max_gap: float = MAX_GAP) -> None:
        self.min_gap = max(0.0, min_gap)
        self.max_gap = max(self.min_gap, max_gap)
        self._last = 0.0
        self._extra_backoff = 0.0
        self._lock = threading.Lock()

    def wait(self) -> float:
        """Sleep until the next write is allowed. Returns seconds slept."""
        with self._lock:
            now = time.monotonic()
            gap = random.uniform(self.min_gap, self.max_gap) + self._extra_backoff
            target = self._last + gap
            slept = 0.0
            if target > now:
                slept = target - now
                time.sleep(slept)
            self._last = time.monotonic()
            return round(slept, 2)

    def penalize(self, seconds: Optional[float] = None) -> float:
        """Add backoff after a rate-limit response. Doubles each call, capped."""
        with self._lock:
            self._extra_backoff = min(
                max(self._extra_backoff * 2, seconds or self.min_gap * 2),
                MAX_WRITE_BACKOFF,
            )
            return round(self._extra_backoff, 1)

    def relax(self) -> None:
        """Clear accumulated backoff after a run of successes."""
        with self._lock:
            self._extra_backoff = 0.0

    def status(self) -> Dict[str, Any]:
        return {
            "min_gap_s": self.min_gap,
            "max_gap_s": self.max_gap,
            "extra_backoff_s": round(self._extra_backoff, 1),
        }


class WriteBudget:
    """Rolling-window cap on how many writes this server process may perform."""

    def __init__(self, limit: int = DEFAULT_BUDGET, window: float = BUDGET_WINDOW) -> None:
        self.limit = max(0, limit)
        self.window = max(1.0, window)
        self._stamps: list[float] = []
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window
        self._stamps = [t for t in self._stamps if t >= cutoff]

    def spend(self, label: str = "") -> int:
        """Reserve one write. Raises RateLimited when the window is exhausted."""
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if self.limit and len(self._stamps) >= self.limit:
                retry = round(self.window - (now - self._stamps[0]), 1)
                raise RateLimited(
                    "write budget exhausted: %d writes in the last %ds. "
                    "Wait %ss, or raise INSTA_MCP_WRITE_BUDGET if you mean it. "
                    "Last blocked action: %s"
                    % (len(self._stamps), int(self.window), retry, label or "?")
                )
            self._stamps.append(now)
            return self.limit - len(self._stamps)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            self._prune(time.monotonic())
            return {
                "limit": self.limit,
                "window_s": int(self.window),
                "used": len(self._stamps),
                "remaining": max(0, self.limit - len(self._stamps)),
            }


throttle = Throttle()
budget = WriteBudget()


def write_action(label: str) -> Dict[str, Any]:
    """Pace + budget-gate one write action. Returns telemetry for the response.

    Call this FIRST inside every write tool, before touching the client.
    """
    remaining = budget.spend(label)
    slept = throttle.wait()
    return {"throttle_slept_s": slept, "writes_remaining": remaining}


def rate_limit_hint(exc: BaseException) -> Optional[str]:
    """Detect an Instagram rate-limit/feedback error and back off accordingly."""
    name = type(exc).__name__.lower()
    text = str(exc).lower()
    if "ratelimit" in name or "rate limit" in text or "please wait" in text:
        wait = throttle.penalize()
        return (
            "Instagram rate-limited this action; the server is now backing off "
            "%.0fs between writes. Stop calling write tools for a while."
            % wait
        )
    return None


def state_path() -> Path:
    """Where optional persisted state would live (reserved)."""
    return Path(
        os.environ.get(
            "INSTA_MCP_STATE",
            str(Path.home() / "insta-mcp" / "state.json"),
        )
    )
