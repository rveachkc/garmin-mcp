"""ASGI entry point for running under an external server, e.g. ``uvicorn garmin_mcp.asgi:app``."""

from .server import mcp

app = mcp.http_app()
