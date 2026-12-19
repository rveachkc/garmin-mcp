# Deploying behind a reverse proxy

In HTTP mode every request carries a user's Garmin Personal API key, so the server
must only be reachable over TLS. Run it bound to loopback and put a reverse proxy in
front of it:

```shell
uv run garmin-mcp --transport http --host 127.0.0.1 --port 8000
```

Whatever proxy you use, it must:

- **Pass the `Authorization` header through.** nginx and Traefik do by default; do not
  strip it in a middleware.
- **Not buffer responses.** Streamable HTTP can answer with a long-lived SSE stream,
  which buffering breaks.
- **Allow long read timeouts** for the same reason.
- **Not log request headers.** Neither proxy logs them by default; don't enable it.

FastMCP's host/origin protection is off by default, so the public `Host` header is
accepted as-is.

## nginx

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name garmin.example.com;

    ssl_certificate     /etc/letsencrypt/live/garmin.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/garmin.example.com/privkey.pem;

    location /mcp {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Connection "";

        # Streamable HTTP / SSE
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 1h;
    }
}
```

## Traefik

Dynamic configuration for the file provider (`traefik.yml` must define a
`websecure` entrypoint on `:443` and a `letsencrypt` certificate resolver):

```yaml
http:
  routers:
    garmin-mcp:
      rule: Host(`garmin.example.com`) && PathPrefix(`/mcp`)
      entryPoints: [websecure]
      service: garmin-mcp
      tls:
        certResolver: letsencrypt

  services:
    garmin-mcp:
      loadBalancer:
        servers:
          - url: http://127.0.0.1:8000
```

Traefik streams responses without buffering by default. If you have a short
`respondingTimeouts.readTimeout` set on the entrypoint, raise it.

## Docker

`docker compose up -d` runs the server on `127.0.0.1:8000`, ready for the
nginx or Traefik configuration above when the proxy runs on the host. If the proxy is
itself a container, put both on one Docker network, remove `ports`, and proxy to
`http://garmin-mcp:8000`.

The container runs as UID 1000 and caches bearer tokens, in plaintext, in `/data`.
`compose.yaml` mounts a tmpfs there so they stay off the disk (though the host may
swap them out). Restarting the container clears the cache, which costs each user one
token exchange and checks their key with Garmin again. With plain `docker run`, add
the mount yourself:

```shell
docker run -d -p 127.0.0.1:8000:8000 \
  --tmpfs /data:uid=1000,gid=1000,mode=0700,size=16m ghcr.io/rveachkc/garmin-mcp
```

The image includes the `otel` dependencies. To turn [tracing](#opentelemetry) on, add
this to the service in `compose.yaml`:

```yaml
    entrypoint: [opentelemetry-instrument, garmin-mcp]
    environment:
      OTEL_SERVICE_NAME: garmin-mcp
      OTEL_EXPORTER_OTLP_ENDPOINT: http://collector.example.com:4317
```

## Running under uvicorn

`garmin-mcp --transport http` already runs uvicorn in-process with one worker. To run
uvicorn yourself instead (for its process management, TLS or tuning flags), point it
at `garmin_mcp.asgi:app`:

```shell
uvicorn garmin_mcp.asgi:app --host 127.0.0.1 --port 8000
```

uvicorn is the supported ASGI server, because it is the one
[OpenTelemetry](#opentelemetry) is tested with. Other ASGI servers such as Granian
(`--interface asgi`) can serve the app, but zero-code instrumentation is not
supported under them.

- **Use ASGI, not WSGI.** The app is ASGI (Starlette), so WSGI servers such as uWSGI
  and gunicorn's default sync workers can't run it.
- **Keep lifespan enabled.** FastMCP's session manager starts in the app's lifespan.
  uvicorn runs it by default; don't pass `--lifespan off`.
- **Use one worker.** Each worker process has its own MCP session table and per-user
  client cache, and the OS spreads connections across workers with no stickiness, so
  a client's next request can land on a worker that never saw its `Mcp-Session-Id`.
  If you do want several workers, set `FASTMCP_STATELESS_HTTP=true`. Expect each
  worker to exchange each user's key once. The tools spend their time waiting on
  Garmin, so more workers rarely help.
- **Threads are fine.** Synchronous tools run on a thread pool, and the per-user cache
  is protected by locks.

Set the server's options (`GARMIN_MCP_TOKEN_DIR`, `FASTMCP_STATELESS_HTTP`, ...) as
environment variables. The `--transport/--host/--port` flags belong to `garmin-mcp`
and don't apply here.

## OpenTelemetry

The server emits traces through OpenTelemetry's zero-code instrumentation. Install
the optional `otel` dependencies and launch through `opentelemetry-instrument`:

```shell
uv sync --extra otel

export OTEL_SERVICE_NAME=garmin-mcp
export OTEL_EXPORTER_OTLP_ENDPOINT=http://collector.example.com:4317

uv run opentelemetry-instrument garmin-mcp --transport http --host 127.0.0.1 --port 8000
# or
uv run opentelemetry-instrument uvicorn garmin_mcp.asgi:app --host 127.0.0.1 --port 8000
```

The exporter speaks OTLP over gRPC (port 4317) by default. For OTLP over HTTP, set
`OTEL_EXPORTER_OTLP_PROTOCOL=http/protobuf` and use port 4318. Every other option is
a standard `OTEL_*` environment variable (`OTEL_RESOURCE_ATTRIBUTES`,
`OTEL_TRACES_SAMPLER`, ...). Set `OTEL_METRICS_EXPORTER=none` or
`OTEL_LOGS_EXPORTER=none` to send traces only.

A request produces:

| Span | Source | Notes |
|---|---|---|
| `POST /mcp` | Starlette instrumentation | HTTP server span with status code, plus HTTP server duration metrics |
| `tools/call <tool>`, `tools/list`, ... | FastMCP | One per MCP request; tool name, `mcp.session.id`, `enduser.id`, errors |
| `POST`, `GET` | `requests` instrumentation | Each call to Garmin, including token exchanges and 401 retries |

If the MCP client sends trace context, FastMCP joins the client's trace.

To also export Python log records, set
`OTEL_PYTHON_LOGGING_AUTO_INSTRUMENTATION_ENABLED=true`.

### Keys stay out of telemetry

- `enduser.id` is the first 16 hex digits of the SHA-256 hash of the user's Garmin
  key. It tells users apart without revealing the key. A test checks that no span
  contains the key.
- Garmin request spans record URLs, which carry dates and activity IDs but no
  credentials.
- Don't set `OTEL_INSTRUMENTATION_HTTP_CAPTURE_HEADERS_SERVER_REQUEST` or
  `..._CLIENT_REQUEST` to anything that matches `Authorization`; those would put
  Garmin keys and bearer tokens into spans.

### Stdio mode

`opentelemetry-instrument garmin-mcp` works for stdio too, but only with an OTLP
exporter. Never use `OTEL_TRACES_EXPORTER=console` there: stdout carries the MCP
protocol, and printed spans corrupt it.

## Multiple replicas

A single instance is enough for a small group. If you do run several:

- **MCP sessions are stateful by default.** A client's `Mcp-Session-Id` is only known
  to the replica that issued it. Either enable sticky sessions on the proxy, or run
  every replica with `FASTMCP_STATELESS_HTTP=true`. This server has no streaming or
  server-initiated requests, so stateless mode loses nothing.
- **Each replica builds its own per-user client cache.** This is only an
  optimization: a user's first request to each replica costs one Garmin token
  exchange.
- **Give each replica its own `GARMIN_MCP_TOKEN_DIR`.** The token cache files are not
  written atomically, and replicas refreshing a shared token could keep invalidating
  each other's.

Sticky sessions in nginx, pinned by client IP (and `proxy_pass http://garmin_mcp;`
in the `location` block):

```nginx
upstream garmin_mcp {
    ip_hash;
    server 10.0.0.11:8000;
    server 10.0.0.12:8000;
}
```

Don't hash on `$http_mcp_session_id`: the first request has no session ID, so the
replica that issues one is usually not the one its ID later hashes to.

and in Traefik:

```yaml
http:
  services:
    garmin-mcp:
      loadBalancer:
        sticky:
          cookie:
            name: garmin_mcp
            secure: true
            httpOnly: true
        servers:
          - url: http://10.0.0.11:8000
          - url: http://10.0.0.12:8000
```

Cookie stickiness only works for clients that keep cookies; if yours do not, use
stateless mode instead.
