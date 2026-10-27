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

## Development

```shell
uv run ruff format && uv run ruff check
uv run pytest
```

The version is derived from git tags by `hatch-vcs`. To release, tag the commit:

```shell
git tag v0.1.0
```
