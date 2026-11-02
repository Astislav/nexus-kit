<!-- when: bootstrapping an app, running background work (loops, jobs), wiring DI, defining typed config, adding a service to the lifecycle, logging, or resolving PyInstaller-safe paths -->
# nexus-kit — AI Agent Guide

Context for AI assistants working in projects built with nexus-kit
(PyPI dist `nexus-kit`, import `nexus_kit`). Treat the guides in `.nexus-kit/` as
the framework's machine contract; they are generated — do not hand-edit them.

## What nexus-kit is

nexus-kit is a minimal Python application framework. It provides:

- Interfaces (abstract contracts) for bootstrapping an application
- `ContainerInjector` — a concrete DI container implementation (thin wrapper over the `injector` library)
- `ServiceInterface` / `ServiceRunner` — lifecycle: ordered start, guaranteed reverse-order stop of long-lived services (sync and async)
- `BackgroundService` — base class for async services whose work runs in background tasks (loops, on-demand jobs); owns start/stop
- `PeriodicService` — a `BackgroundService` that repeats one step on an interval and survives its failures
- `Root` — a path utility that works in dev and PyInstaller-bundled environments
  (and in tests: under any pytest run — CLI or IDE runner — and under
  `python -m unittest`, the anchor is the project directory holding `pyproject.toml`)
- A logging base (`NamedLogger` / `StdoutHandler` / `LogFormatter`), DI-injectable
- A scaffolding CLI: `nexus-kit new <app-name>`; packaging via `nexus-kit freeze`
  (generates `app.spec`: BUNDLED↔`Root.internal`) + `nexus-kit build` (clean
  cross-platform PyInstaller build; copies `resources/` and `.env.example` next
  to the binary↔`Root.external`; real `.env` ships only with `--env`)

Nexus does NOT contain domain logic, UI code, or data access. It is infrastructure only.

**Gotcha:** `@singleton`, `@inject` and `Injector` come from the third-party `injector`
package, **not** from Nexus — import them `from injector import inject, singleton`.
Nexus never re-exports them.

**Typed:** both packages ship `py.typed` and pass pyright in strict mode, so does the code
`nexus-kit new` generates. Keep app code clean the same way: no `pyright: ignore` is
needed to use the framework.

**Dependencies:** `injector` and `pydantic-settings` are core dependencies of nexus —
no extras, everything works out of the box.

## Package layout

```
nexus_kit/
├── interfaces/          # abstract contracts — always import from here first
│   ├── application.py   # ApplicationInterface
│   ├── container.py     # ContainerInterface
│   ├── environment.py   # EnvironmentInterface
│   └── service.py       # ServiceInterface
├── impl/                # concrete implementations — import explicitly
│   ├── background_service.py
│   ├── container_injector.py
│   ├── periodic_service.py
│   └── service_runner.py
├── logging/             # DI-injectable logging base
│   ├── named_logger.py  # NamedLogger
│   ├── stdout_handler.py# StdoutHandler
│   └── log_formatter.py # LogFormatter
├── cli.py               # `nexus-kit new` scaffolder
└── root.py              # Root utility
```

Import conventions:

```python
from nexus_kit.interfaces import ApplicationInterface, ContainerInterface, EnvironmentInterface
from nexus_kit.impl import ContainerInjector   # explicit — this is a concrete choice
from nexus_kit import Root
```

## Bootstrap pattern

Every nexus-based app follows this sequence in `main.py`:

```python
env = Environment.load(Root.external(".env")) # 1. load config
container = ContainerInjector(DI_CONFIG)      # 2. wire dependencies
Application(env, container).run()             # 3. start app
```

`Environment` extends `EnvironmentInterface`, `Application` extends `ApplicationInterface`.
`DI_CONFIG` lives in `app/config/di.py` — it is the composition root.

## How to extend ApplicationInterface

```python
from nexus_kit.interfaces import ApplicationInterface, ContainerInterface, EnvironmentInterface

class Application(ApplicationInterface):
    def __init__(self, environment: EnvironmentInterface, container: ContainerInterface) -> None:
        self._env = environment
        self._container = container
        # resolve top-level services here:
        # self._service = container.get(SomeServiceInterface)

    def run(self) -> None:
        ...  # start event loop, server, CLI, etc.
```

## How to extend EnvironmentInterface

```python
from injector import singleton
from nexus_kit.interfaces import EnvironmentInterface

@singleton
class Environment(EnvironmentInterface):   # fields only, no __init__
    DATABASE_URL: str
    DEBUG: bool = False
    MAX_WORKERS: int = 4
```

Pydantic BaseSettings rules apply: values come from environment variables and the `.env` file.

Two ways in, one per purpose:

- **`Environment.load(Root.external(".env"))`** — the app's startup path, in `main.py`. Reads
  the file. A bad config exits the process with the keys to fix and never their values.
- **`Environment(DATABASE_URL="...")`** — tests. Typed by the fields, reads no `.env`, and a
  bad value raises a plain `ValidationError` pytest can assert on.

Do NOT write `def __init__(self, path): super().__init__(_env_file=path)` in a subclass: type
checkers reject it, and `load()` replaces it. Do NOT print or log a `ValidationError` input:
the base config sets `hide_input_in_errors`, keep that if you override `model_config` values.

Do not resolve app files via `Path(__file__)` to work around Root in tests — Root gives the
same paths in tests as in `python main.py`.

## How to register services in DI

Composition root lives in `app/config/di.py`:

```python
from app.services.greeter import Greeter
from app.services.greeter_interface import GreeterInterface

DI_CONFIG = {
    GreeterInterface: Greeter,
    # Interface: ConcreteImplementation
}
```

Mark long-lived services with `@singleton`, use `@inject` for constructor injection:

```python
from injector import inject, singleton
from app.services.dep_interface import DepInterface

@singleton
class Greeter(GreeterInterface):
    @inject
    def __init__(self, dep: DepInterface) -> None:
        self._dep = dep
```

## Logging

Named logger channels are DI-injectable types, not `getLogger(str)` lookups. Subclass
`NamedLogger`, set a class-level `name`; inject the subclass by type. Change the line
format by rebinding `LogFormatter` in `DI_CONFIG` (independent of the destination handler).

```python
from injector import singleton
from nexus_kit.logging import NamedLogger, LogFormatter

@singleton
class MainLogger(NamedLogger):
    name = "app.main"

class JsonFormatter(LogFormatter):
    def format(self, record): ...   # rebind in DI_CONFIG: {LogFormatter: JsonFormatter}
```

**In tests:** channels do not propagate to the root logger, so pytest's `caplog` sees nothing
from them — and a test asserting a secret is NOT in the logs passes without checking anything.
Attach `caplog.handler` to the logger taken from the container first:

```python
def test_secret_is_not_logged(caplog, container):
    container.get(MainLogger).addHandler(caplog.handler)
    ...
    assert "secret" not in caplog.text
```

`logging.getLogger("app.main")` returns a different object: channels are not registered there.

## Lifecycle

Long-lived services implement `ServiceInterface` (`start()`/`stop()`, sync or async,
`stop()` idempotent). `Application` lists them in startup order and wraps the app body
in a `ServiceRunner` context:

```python
from nexus_kit.impl import ServiceRunner

SERVICES = [Database, Cache, HttpApiService]   # startup order

# async app:
async with ServiceRunner(self._container, SERVICES):
    await self._container.get(HttpApiService).wait()
# sync app (pygame, Qt):
with ServiceRunner(self._container, SERVICES):
    self._main_loop()
```

Guarantees: reverse-order stop on any exit; crash-safe startup (a failed `start()`
still gets its own best-effort `stop()`, then the already-started services roll back —
write `stop()` to tolerate partially initialized state); a failing `stop()` is logged
and teardown continues; async stops are bounded by `stop_grace` (10s default), sync
stops run inline unbounded. The runner installs no signal handlers — exit is triggered
by uvicorn, Qt `aboutToQuit`, or your own code.

### Background work: `BackgroundService`

Any service whose work goes on after `start()` returns — a queue consumer, a job
launched from an HTTP handler — subclasses `BackgroundService`
(`from nexus_kit.impl import BackgroundService`) and lists it in `SERVICES` like
any other. Write the work, never the lifecycle:

```python
@singleton
class Consumer(BackgroundService):
    @inject
    def __init__(self, source: SourceInterface) -> None:
        self._source = source               # super().__init__() is not required

    async def on_start(self) -> None: ...   # optional setup, before run()
    async def run(self) -> None:            # optional main work, started by start()
        while True:
            await self.handle(await self._source.next())
    async def on_stop(self) -> None: ...    # optional teardown, after every task stopped

@singleton
class Jobs(BackgroundService):              # no run(): work on demand
    def launch(self, request) -> None:
        self.spawn(self._work(request), name="job")
```

- Do NOT define `start()`/`stop()` in a subclass — it is a `TypeError` at class
  creation. Setup goes into `on_start()`, teardown into `on_stop()`.
- Do NOT call `asyncio.create_task` in a service — use `self.spawn(coro)`. Spawned
  tasks are owned: `stop()` cancels and awaits them; a raw task outlives the service.
- `stop()` honours the caller's cancellation (ServiceRunner's `stop_grace`), still
  runs `on_stop()`. A crashing task is logged with its traceback on the
  "nexus.services" logger; the service and its other tasks keep running.
- The work shares the event loop with the HTTP server: CPU-heavy or blocking calls
  (SQLite, file parsing, number crunching) go through `await asyncio.to_thread(...)`,
  or every request waits for them. A thread cannot be cancelled: `stop()` returns,
  but the process exit waits for the thread to finish.
- Async only: a sync app (`with ServiceRunner(...)`) rejects it; use a thread-owning
  `ServiceInterface` there.
- In tests, `spawn()` works only on a started service: `await service.start()` (or
  run it under `ServiceRunner`) before calling methods that launch work, and
  `await service.stop()` afterwards.
- Subclass fields are free to use any name (`_state`, `_tasks`, `_task`): the base
  class keeps its internals name-mangled and cannot be shadowed.

### Repeated work: `PeriodicService`

Work repeated on a schedule — polling, syncing, a periodic refresh — subclasses
`PeriodicService`, never `BackgroundService` with a hand-written `while True`. In `run()`
the first exception ends the loop for good: the service looks alive and the work has
silently stopped. Here a failed step is logged and the next one runs on schedule.

```python
@singleton
class Poller(PeriodicService):
    @inject
    def __init__(self, env: Environment, source: SourceInterface) -> None:
        self._env = env
        self._source = source

    @property
    def interval(self) -> float:            # required; the default pause
        return self._env.POLL_SECONDS

    async def tick(self) -> None:           # required; one step, no loop, no try/except
        await self._source.fetch()
```

- Do NOT define `run()` — a `TypeError` at class creation. Omitting `interval` or `tick()`
  makes the class impossible to instantiate.
- Steps never overlap: the pause counts from the end of the previous step.
- `interval` is a property, not a number: read it from config. It is the pause by default
  and always after a failed step.
- A step that knows better returns its own pause in seconds from `tick()` (a longer one after
  a rate limit). Do NOT keep the next pause in a field for `interval` to read.
- `service.wake()` runs the next step now (a "refresh" button). Call it from the event loop.
- Test a step with `await service.tick()`: no timers, no started service.

## Bridging into host frameworks (the satellite pattern)

The typed lookup `ContainerInterface.get(cls: type[T]) -> T` is the core's
integration surface. A satellite bridging nexus into a host framework
(FastAPI, Qt, a CLI runner) wraps that one call into the host's OWN
dependency idiom — it does not invent a new one and does not patch the
host. Reference implementation: `nexus_kit_fastapi.Injected(cls)` — a plain
FastAPI `Depends` whose declared return type mirrors `get`'s `type[T] -> T`,
so route signatures type-check as if they held the real object. Rules:
declarative at the call site (visible in the signature, never a lookup
buried in a function body); a narrow waist (one attach point, neither side
knows the other); process-lifetime objects come from the container,
request/short-lived ones stay native to the host.

## What nexus does NOT provide (you hand-roll these)

- No signal handling — `ServiceRunner` never grabs SIGINT/SIGTERM; wire the exit
  trigger yourself (uvicorn's handlers, Qt `aboutToQuit`, own handler).
- No scheduling by the clock (cron-like timetables) and no job queue —
  `BackgroundService` and `PeriodicService` work inside the process, nothing more.
- No repository / persistence / DB layer.
- No testing helpers or fixtures.
- No HTTP/server/routing, retries, or middleware.
- Config is stock `pydantic-settings`; logging is a stdout stream handler only.

## Key conventions

- Abstract contracts have the `Interface` suffix: `GreeterInterface`, `UserRepositoryInterface`
- Implementations have no special suffix: `Greeter`, `UserRepository`
- One class per file; file named after the class in snake_case
- `@singleton` for long-lived managers and services
- Dynamic objects (created at runtime) use Factories: `WidgetFactoryInterface` → `WidgetFactory`
- Do not import concrete implementations outside of `di.py` (exceptions: tests, and
  the `SERVICES` list in `Application` — both are part of the composition root)

## What NOT to do

- Do not put business logic in `Application.__init__` or `main.py`
- Do not make `ContainerInterface` globally accessible — pass it only to `Application`
- Do not register primitive types (str, int, bool) in DI unless they carry policy semantics
- Do not add `@inject` to `Application.__init__` — it is constructed manually in `main.py`
