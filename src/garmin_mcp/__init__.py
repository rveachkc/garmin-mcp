"""MCP server for the Garmin Connect Personal API."""

from ._version import __version__

__all__ = ["__version__", "main"]


def main() -> None:
    from .server import mcp

    mcp.run()
