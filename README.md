# garmin-mcp

An [MCP](https://modelcontextprotocol.io) server, built with
[FastMCP](https://gofastmcp.com), that exposes your Garmin Connect data through
Garmin's official
[Personal API client](https://github.com/garmin/connect-personal-api-python).
All tools are read-only.

This is an unofficial project, not made or endorsed by Garmin.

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

### From PyPI

The package is published as `rv-garmin-mcp` (`garmin-mcp` on PyPI is a different
project). With [uv](https://docs.astral.sh/uv/) there is nothing to clone:

```shell
claude mcp add garmin -e GARMIN_MCP_KEY_FILE=/path/to/garmin_key.txt -- uvx rv-garmin-mcp
```

## Skills

The server ships [agent skills](https://gofastmcp.com/servers/providers/skills) as
MCP resources, read from `src/garmin_mcp/skills/`. Its instructions point clients at
them.

| Skill | Resource | What it does |
|---|---|---|
| garmin-recap | `skill://garmin-recap/SKILL.md` | Builds a Garmin Recap, a slide deck of your year |

It is powered by the `get_year_in_review` tool, which fetches a whole year in
API-sized chunks and returns one compact summary: activity totals, sports, months,
weekdays, records, steps, sleep, resting heart rate and fitness age. Weight and
body composition are left out.

To use it, ask your client for something like "make my Garmin Recap 2026". It also
responds to other names for the same thing, such as "my 2026 wrapped", "year in
review", "year of sport" or "summarize my year".

It first asks which style you want: high energy (bright backgrounds and giant numbers,
the default) or comic book (inked panels, halftone dots and sound effects). You can also
name one up front, as in "make my comic book Garmin Recap". The deck is titled Garmin Recap by
default; when it is done, you can keep that, pick one of three titles based on your
main activities, or type your own.

## Devices

Garmin's activity data names only the manufacturer. The device model (for the
"Garmin [device model]" attribution that Garmin's
[API brand guidelines](https://developer.garmin.com/brand-guidelines/api-brand-guidelines/)
ask for) comes from each activity's original FIT file, decoded with Garmin's
[FIT SDK](https://github.com/garmin/fit-python-sdk):

- `get_activity_device`: the device that recorded one activity, e.g. `Garmin Edge 530`.
- `get_activity_devices`: activities per device over a date range.
- `get_year_in_review` with `include_devices: true`: the same, inside the year summary.

Each lookup downloads one file, and results are cached per session.

## Server info

The `garmin://server/info` resource reports the installed versions of this server,
FastMCP, both Garmin SDKs and Python. They are the versions the server loaded when it
started, so they show whether a running server needs a restart to pick up changes.

## Rate limits

Garmin allows about 100 requests a minute per user. The server spaces each user's
requests at least 0.6 s apart (`REQUEST_INTERVAL`), which keeps long jobs under that
limit, and if Garmin still answers HTTP 429 it waits the time Garmin gives (up to
90 s) and retries, up to 3 times. A full year summary with devices is a few hundred
requests, so it takes a few minutes; the Garmin Recap skill fetches it in stages and tells
the user to expect that.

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

## Docker

Images for amd64 and arm64 are published as `ghcr.io/rveachkc/garmin-mcp`, tagged with
the version (for example `0.2.0`) and `latest`. They serve
[multi-user HTTP](#multi-user-http) on port 8000 by default. With this repository's
`compose.yaml`:

```shell
docker compose up -d           # use the published image
docker compose up -d --build   # or build it from source
```

This publishes the port on loopback only and keeps the token cache in memory (tmpfs). See
[docs/deployment.md](docs/deployment.md#docker) for the reverse proxy and
OpenTelemetry.

To use it as a local stdio server instead, pass your key in the environment:

```shell
export GARMIN_PERSONAL_API_KEY="$(cat garmin_key.txt)"
claude mcp add garmin -- docker run -i --rm -e GARMIN_PERSONAL_API_KEY ghcr.io/rveachkc/garmin-mcp --transport stdio
```

The variable must be set in the shell that starts your client.

### Verifying the image

Each image has a signed attestation that it was built by this repository's release
workflow. Check it with the [GitHub CLI](https://cli.github.com):

```shell
gh attestation verify oci://ghcr.io/rveachkc/garmin-mcp:latest \
  --repo rveachkc/garmin-mcp \
  --signer-workflow rveachkc/garmin-mcp/.github/workflows/publish.yml
```

An SBOM listing the image's packages is attached too (unsigned):

```shell
docker buildx imagetools inspect ghcr.io/rveachkc/garmin-mcp:latest --format '{{ json .SBOM }}'
```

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

### Releasing

The version comes from the git tag (`hatch-vcs`). Publishing a GitHub release runs
`.github/workflows/publish.yml`, which tests, builds and uploads the package with
[trusted publishing](https://docs.pypi.org/trusted-publishers/). It also pushes the
Docker image to GHCR; pre-releases don't move its `latest` tag:

```shell
gh release create v0.1.0rc1 --target main --prerelease --generate-notes # TestPyPI
gh release create v0.1.0 --target main --generate-notes                 # PyPI
```

A version can be uploaded only once, so fix a bad release with a new version.

## License

[BSD 3-Clause](LICENSE)
