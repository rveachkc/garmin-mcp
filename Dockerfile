# syntax=docker/dockerfile:1

# The full (not slim) image has git, which hatch-vcs needs to derive the version.
FROM ghcr.io/astral-sh/uv:0.13-python3.14-trixie AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first, so source changes don't reinstall them.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra otel --no-install-project

COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --extra otel --no-editable


FROM python:3.14-slim-trixie
RUN useradd --uid 1000 --create-home app \
    && install -d -m 700 -o app -g app /data
COPY --from=build /app/.venv /app/.venv

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    FASTMCP_TRANSPORT=http \
    FASTMCP_HOST=0.0.0.0 \
    FASTMCP_PORT=8000 \
    GARMIN_MCP_TOKEN_DIR=/data
USER app
WORKDIR /home/app
EXPOSE 8000
ENTRYPOINT ["garmin-mcp"]
