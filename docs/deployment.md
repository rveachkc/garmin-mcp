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

## Running under uvicorn or Granian

`garmin-mcp --transport http` already runs uvicorn in-process with one worker. To use
your own ASGI server instead (for its process management, TLS or tuning flags), point
it at `garmin_mcp.asgi:app`:

```shell
uvicorn garmin_mcp.asgi:app --host 127.0.0.1 --port 8000
granian --interface asgi --host 127.0.0.1 --port 8000 garmin_mcp.asgi:app
```

Neither server is a dependency of this project; install the one you use (for
example `uv pip install granian`).

- **Use ASGI, not WSGI.** The app is ASGI (Starlette), so WSGI servers such as uWSGI
  and gunicorn's default sync workers can't run it. Granian defaults to its own RSGI
  interface, so pass `--interface asgi`.
- **Keep lifespan enabled.** FastMCP's session manager starts in the app's lifespan.
  Both servers run it by default; don't disable it (for example uvicorn's
  `--lifespan off`).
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
