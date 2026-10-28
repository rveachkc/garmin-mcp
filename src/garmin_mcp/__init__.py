"""MCP server for the Garmin Connect Personal API."""

from ._version import __version__

__all__ = ["__version__", "main"]


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        help="Transport to serve (default: $FASTMCP_TRANSPORT or stdio)",
    )
    parser.add_argument("--host", help="HTTP bind address (default: $FASTMCP_HOST or 127.0.0.1)")
    parser.add_argument("--port", type=int, help="HTTP port (default: $FASTMCP_PORT or 8000)")
    args = parser.parse_args()

    from .server import mcp

    options = {name: value for name in ("host", "port") if (value := getattr(args, name))}
    mcp.run(args.transport, **options)
