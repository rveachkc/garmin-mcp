# garmin-mcp

An [MCP](https://modelcontextprotocol.io) server, built with
[FastMCP](https://gofastmcp.com), that exposes your Garmin Connect data through
Garmin's official
[Personal API client](https://github.com/garmin/connect-personal-api-python).
All tools are read-only.

## Setup

1. Create a Personal API key at
   <https://connect.garmin.com/app/settings/personalApiToken>.
2. Save it to a file (for example `garmin_key.txt`, which is gitignored) and
   `chmod 600` it.
3. `uv sync`

## API key lookup

The server checks these sources in order:

1. The file named by `GARMIN_MCP_KEY_FILE`
2. The `GARMIN_PERSONAL_API_KEY` environment variable
3. `~/.config/garmin/connect-personal-api-key`

Bearer tokens are cached in `~/.config/garmin/connect-personal-api-bearer-token.json`
and refreshed automatically.

## Usage

Claude Code:

```shell
claude mcp add garmin -e GARMIN_MCP_KEY_FILE=$PWD/garmin_key.txt -- uv run --directory $PWD garmin-mcp
```

Claude Desktop / other clients (`mcpServers` config):

```json
{
  "garmin": {
    "command": "uv",
    "args": ["run", "--directory", "/path/to/garmin-mcp", "garmin-mcp"],
    "env": { "GARMIN_MCP_KEY_FILE": "/path/to/garmin-mcp/garmin_key.txt" }
  }
}
```

## Multi-user HTTP

One instance can serve several people, each with their own Garmin data:

```shell
uv run garmin-mcp --transport http --host 127.0.0.1 --port 8000
```

Each user sends their own Garmin Personal API key as the bearer token. A key is
accepted if Garmin exchanges it for a bearer token; requests without a valid key
get HTTP 401. The server stores no user list: to revoke access, delete the key in
Garmin Connect.

```shell
claude mcp add --transport http garmin https://garmin.example.com/mcp \
  --header "Authorization: Bearer <garmin-personal-api-key>"
```

Each user's bearer token is cached in its own file under `GARMIN_MCP_TOKEN_DIR`
(default `~/.cache/garmin-mcp/tokens`). Clients that sit idle for an hour are dropped
from memory.

Keys travel with every request, so always put the server behind a TLS-terminating
reverse proxy. See [docs/deployment.md](docs/deployment.md) for nginx and Traefik
examples, running under uvicorn, OpenTelemetry tracing, and notes on running
multiple replicas.

## Development

```shell
uv run ruff format && uv run ruff check
uv run pytest
```

To run these automatically on every commit, install the git hooks with
[prek](https://github.com/j178/prek) (or `pre-commit`, which reads the same
`.pre-commit-config.yaml`):

```shell
prek install
```

The version is derived from git tags by `hatch-vcs`. To release, tag the commit:

```shell
git tag v0.1.0
```
