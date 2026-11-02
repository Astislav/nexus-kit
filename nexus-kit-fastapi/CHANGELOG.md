# Changelog

## [0.4.2] — 2026-11-02

- **Typed.** The package ships `py.typed` and passes pyright strict.
- **The access log is off by default, and so is the `server` header.** uvicorn's access
  log writes every URL with its query string, so tokens and sign-in codes in a URL landed
  in the logs. Set `access_log = True` / `server_header = True` on your subclass to get
  them back. They are applied in `start()` after `uvicorn_config`, so apps that override
  that method are covered too — **which means such an app stops seeing access lines**,
  including on a handler it put on `uvicorn.access`, until it sets `access_log = True`.
- Docs and docstrings use neutral example names.

## [0.4.1] — 2026-09-29

- **A malformed `root_path` fails `start()`** with a `ValueError` that names the
  fix. `apps/x` (no leading slash), `/apps/x/` (trailing slash) and a bare `/`
  used to start fine and break every generated link only once deployed. The
  check reads the uvicorn `Config`, so apps that override `uvicorn_config` and
  pass `root_path` themselves are covered too; nothing is bound when it fails.
- Docs name the conventional setting `URL_PREFIX` (what apps settled on) instead
  of `HTTP_ROOT_PATH`. The setting's name is still yours; `root_path` is unchanged.

## [0.4.0] — 2026-09-14

- **`HttpService.root_path`** — the ASGI mount prefix for apps published under a
  sub-path behind a prefix-stripping reverse proxy (`https://host/apps/x/`).
  Same rank as `host`/`port`: feed it from your Environment, default `""`.
  Routing stays prefix-free; `request.url_for`, redirects built from it and the
  OpenAPI/docs pages generate prefixed URLs. Guide and README gain a "Behind a
  reverse proxy at a sub-path" section covering what the app itself must stop
  hardcoding (`href="/x"`, `fetch("/api/x")`, `RedirectResponse("/")`).

## [0.3.1] — 2026-07-23

- **Dependency floor loosened to `nexus-kit >= 0.4.12, < 0.6`.** 0.3.0 required
  `>= 0.5`, forcing a kernel upgrade even on runtime users who don't want the AI
  guides. The runtime (`HttpService` / `Injected`) is unchanged and works on any
  0.4.12+ kernel; the `.nexus-kit` atlas is an optional 0.5+ feature, not a runtime
  dependency.

## [0.3.0] — 2026-07-22

- On the kernel's guide allowlist (0.5+), so `nexus-kit update-ai-guides` reads
  this package's guide and writes it into the app's `.nexus-kit/` atlas, with a
  `<!-- when: … -->` cue for the map. Requires **nexus-kit >= 0.5, < 0.6**. No
  change to `HttpService` / `Injected` runtime behaviour.

## [0.2.5] — 2026-07-21

- Dependency bound corrected to **nexus-kit >= 0.4.12, < 0.5**. 0.2.4 pinned an
  unbounded `>= 0.4.12`, which would let a future breaking 0.5 resolve in
  unnoticed (in 0.x, minors may break). No runtime change.

## [0.2.4] — 2026-07-20

- Requires **nexus-kit >= 0.4.12** — the kernel whose `sync-ai` mirrors this
  package's embedded guide correctly (app-venv scan, version pin from the
  app, explicit trust gate) and which excludes the yanked 0.4.10. The prior
  floor (`~=0.4.3`) allowed a kernel with no `sync-ai` at all. No runtime
  code change; the embedded guide is republished so the PyPI wheel matches
  the repository.

## [0.2.3] — 2026-07-18

- The AI guide (`.ai/guide.md`) now ships inside the wheel as
  `nexus_kit_fastapi/.ai/guide.md` — `nexus-kit sync-ai` (nexus-kit
  0.4.10+) discovers it there and mirrors it into the consumer app's
  `.ai/nexus-kit-fastapi.md`, version-matched to the installed package.

## [0.2.2] — 2026-07-18

External review round; both cancellation edges reproduced before fixing.

- **A cancelled `stop()` no longer strands the port.** The cancellation
  re-raise happened before `sock.close()` — after a ServiceRunner
  `stop_grace` timeout (which cancels exactly this path) the port stayed
  taken until GC. The socket now closes in a `finally`. Regression test:
  the port is rebindable immediately after a cancelled `stop()`.
- **A cancelled `start()` leaves nothing behind.** Cancelling `start()`
  while uvicorn was still starting (e.g. a hung lifespan) left the serve
  task, the bound socket and the installed signal handlers alive. The
  startup poll now tears all three down on cancellation and re-raises.
- **Double `start()` raises** instead of silently overwriting the first
  server's task/socket/handler state.

## [0.2.1] — 2026-07-18

External review round; both findings reproduced in code before fixing.

- **Failed startup no longer leaks the bound socket.** The failed-lifespan
  path dropped the socket reference without closing it — the port stayed
  taken until garbage collection, so an in-process retry on the same port
  got `EADDRINUSE` (and `stop()` had nothing left to close). The socket is
  now closed right in the failure path. Regression test: the port is
  rebindable immediately after a failed `start()`.
- **Pre-existing signal handlers are saved and restored.** The unix path
  used `loop.add_signal_handler`, which silently clobbers whatever the
  application installed and cannot be undone (asyncio has no API to read
  the current loop handler). The bridge now uses plain `signal.signal` on
  every platform — same reasoning as uvicorn's own capture — saving
  originals on install and restoring them on `stop()`. Regression test
  included.

## [0.2.0] — 2026-07-17

External review round; every finding verified against uvicorn 0.51 sources
before fixing.

- **SIGTERM no longer kills the teardown.** uvicorn's stock signal capture
  restores previous handlers after its shutdown and re-raises the captured
  signal — with default handlers the process died before ServiceRunner
  stopped the remaining services. The bridge now disables uvicorn's capture
  (`_QuietServer`) and owns the conversion: SIGINT/SIGTERM/SIGBREAK →
  graceful drain → full teardown → clean exit; a second signal forces a
  hard stop. Opt out with `handle_signals = False`. Covered by a subprocess
  test (SIGTERM on unix, CTRL_BREAK on Windows).
- **Failed FastAPI lifespan no longer blows through the rollback.** uvicorn
  0.50+ `sys.exit(3)`s inside the serve task; SystemExit from a task
  pierces the event loop past any `except`. The serve task now translates
  it into a `RuntimeError`, so `start()` fails normally and ServiceRunner
  rolls back. Regression test included.
- `stop()` honours a cancellation of its caller instead of swallowing it
  (the server task is cancelled alongside, then the cancellation re-raises).
- `Injected` resolver is now `async` — no more per-request threadpool hop
  for a container lookup — and takes Starlette's `HTTPConnection`, so it
  works in WebSocket dependencies too. For mounted sub-apps, attach the
  container to each sub-app (`request.app` is the innermost app).

## [0.1.0] — 2026-07-17

Initial release, extracted from a production messaging gateway.

- `HttpService(ServiceInterface)` — uvicorn as a nexus lifecycle service:
  subclass, implement `create_app()`, set host/port. `start()` returns only
  after the socket is bound (startup failures raise immediately, so
  `ServiceRunner` rolls back cleanly); graceful idempotent `stop()`;
  `wait()` blocks until the server exits; `port = 0` + `bound_port` for
  ephemeral ports.
- `Injected(cls)` — a plain FastAPI `Depends` resolving from the nexus
  container; kills the per-service `get_x()` dependency boilerplate.
- `attach_container` / `get_container` — the underlying bridge, usable
  directly in TestClient setups and hand-written dependencies.
