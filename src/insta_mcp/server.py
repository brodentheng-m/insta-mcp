"""Console entry point for the ``insta-mcp`` command.

Kept separate from the server module so the packaging metadata points at a
function, not at import side effects. Everything the server needs to publish
(stdio transport, clean logging) lives in ``insta_mcp.insta_mcp.main``.
"""

from __future__ import annotations


def main() -> None:
    from .insta_mcp import main as _main

    _main()


if __name__ == "__main__":  # pragma: no cover
    main()
