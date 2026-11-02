import asyncio
import logging
import socket

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from injector import singleton

from nexus_kit.impl import ContainerInjector, ServiceRunner
from nexus_kit.interfaces import ServiceInterface
from nexus_kit_fastapi import HttpService, Injected


@singleton
class Greeter:
    def greet(self) -> str:
        return "hello from the container"


@singleton
class PingService(HttpService):
    port = 0  # ephemeral — parallel-safe tests
    log_level = "warning"

    def create_app(self) -> FastAPI:
        app = FastAPI()

        @app.get("/ping")
        def ping(greeter: Greeter = Injected(Greeter)):
            return {"pong": greeter.greet()}

        return app


def test_full_lifecycle_serves_and_stops_cleanly():
    async def scenario():
        container = ContainerInjector({})
        service = container.get(PingService)

        await service.start()
        try:
            url = f"http://127.0.0.1:{service.bound_port}/ping"
            async with httpx.AsyncClient() as client:
                response = await client.get(url)
            assert response.status_code == 200
            assert response.json() == {"pong": "hello from the container"}
        finally:
            await service.stop()
            await service.stop()  # idempotent

    asyncio.run(scenario())


def test_root_path_prefixes_generated_urls_but_not_routing():
    """Behind a prefix-stripping proxy the app receives bare paths and must
    emit prefixed ones. That is the ASGI root_path contract, so plain
    Starlette URL generation honours it with no app-side string surgery."""

    @singleton
    class PrefixedService(HttpService):
        port = 0
        root_path = "/apps/probe"
        log_level = "warning"

        def create_app(self) -> FastAPI:
            app = FastAPI()

            @app.get("/where", name="where")
            def where(request: Request):
                return {
                    "root_path": request.scope["root_path"],
                    "url_for": request.url_for("where").path,
                }

            @app.get("/go")
            def go(request: Request):
                return RedirectResponse(request.url_for("where"), status_code=308)

            return app

    async def scenario():
        container = ContainerInjector({})
        service = container.get(PrefixedService)
        await service.start()
        try:
            base = f"http://127.0.0.1:{service.bound_port}"
            async with httpx.AsyncClient() as client:
                where = await client.get(f"{base}/where")
                prefixed = await client.get(f"{base}/apps/probe/where")
                go = await client.get(f"{base}/go")
                openapi = await client.get(f"{base}/openapi.json")
            assert where.status_code == 200
            assert where.json() == {"root_path": "/apps/probe", "url_for": "/apps/probe/where"}
            assert prefixed.status_code == 404  # the proxy strips the prefix; routing never sees it
            assert go.status_code == 308
            assert go.headers["location"].endswith("/apps/probe/where")
            assert openapi.json()["servers"] == [{"url": "/apps/probe"}]
        finally:
            await service.stop()

    asyncio.run(scenario())


@pytest.mark.parametrize("bad", ["apps/probe", "/apps/probe/", "/"])
def test_malformed_root_path_fails_start_before_binding(bad):
    """A malformed prefix breaks every link only once deployed — refuse it at
    start, leaving nothing bound, so the corrected service starts cleanly."""

    @singleton
    class Misprefixed(HttpService):
        port = 0
        log_level = "warning"

        def create_app(self) -> FastAPI:
            return FastAPI()

    async def scenario():
        container = ContainerInjector({})
        service = container.get(Misprefixed)
        service.root_path = bad
        with pytest.raises(ValueError, match="root_path"):
            await service.start()
        with pytest.raises(RuntimeError):
            _ = service.bound_port  # nothing was bound

        service.root_path = "/apps/probe"  # the fix; the same instance now starts
        await service.start()
        await service.stop()

    asyncio.run(scenario())


def test_root_path_is_checked_on_an_overridden_uvicorn_config():
    """Apps override uvicorn_config (TLS, logging) and pass root_path themselves;
    the check reads the Config, not the attribute, so it cannot be bypassed."""

    @singleton
    class OwnConfig(HttpService):
        port = 0
        log_level = "warning"

        def create_app(self) -> FastAPI:
            return FastAPI()

        def uvicorn_config(self, app: FastAPI) -> uvicorn.Config:
            return uvicorn.Config(app, host=self.host, port=self.port, root_path="/apps/x/", log_level="warning")

    async def scenario():
        service = ContainerInjector({}).get(OwnConfig)
        with pytest.raises(ValueError, match="did you mean '/apps/x'"):
            await service.start()

    asyncio.run(scenario())


def test_runs_under_service_runner():
    async def scenario():
        container = ContainerInjector({})
        async with ServiceRunner(container, [PingService]):
            service = container.get(PingService)
            async with httpx.AsyncClient() as client:
                response = await client.get(f"http://127.0.0.1:{service.bound_port}/ping")
            assert response.status_code == 200
        # leaving the block stopped uvicorn; the port is released
        with pytest.raises(RuntimeError):
            _ = service.bound_port

    asyncio.run(scenario())


def test_failed_lifespan_raises_cleanly_and_rolls_back():
    """Regression: uvicorn 0.50+ sys.exit(3)s inside the serve task when the
    FastAPI lifespan fails — SystemExit from a task blows through the event
    loop past the rollback. The bridge translates it into a RuntimeError."""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def broken_lifespan(app):
        raise RuntimeError("lifespan boom")
        yield  # pragma: no cover

    journal = []

    @singleton
    class First(ServiceInterface):
        def start(self):
            journal.append("+first")

        def stop(self):
            journal.append("-first")

    @singleton
    class BrokenApp(HttpService):
        port = 0
        log_level = "critical"
        handle_signals = False

        def create_app(self) -> FastAPI:
            return FastAPI(lifespan=broken_lifespan)

    async def scenario():
        container = ContainerInjector({})
        with pytest.raises(RuntimeError, match="uvicorn exited"):
            async with ServiceRunner(container, [First, BrokenApp]):
                pass

    asyncio.run(scenario())
    assert journal == ["+first", "-first"]  # rollback ran; no SystemExit blast


def test_failed_lifespan_releases_the_port_immediately():
    """Regression: the failed-startup path dropped the bound socket without
    closing it — the port lingered until GC and an in-process retry got
    EADDRINUSE."""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def broken_lifespan(app):
        raise RuntimeError("lifespan boom")
        yield  # pragma: no cover

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free_port = probe.getsockname()[1]
    probe.close()

    @singleton
    class BrokenOnPort(HttpService):
        port = free_port
        log_level = "critical"
        handle_signals = False

        def create_app(self) -> FastAPI:
            return FastAPI(lifespan=broken_lifespan)

    async def scenario():
        service = ContainerInjector({}).get(BrokenOnPort)
        with pytest.raises(RuntimeError):
            await service.start()
        rebind = socket.socket()  # must succeed at once — no lingering socket
        try:
            rebind.bind(("127.0.0.1", free_port))
        finally:
            rebind.close()

    asyncio.run(scenario())


def test_cancelled_stop_still_releases_the_port():
    """Regression: cancelling stop() mid-drain re-raised the CancelledError
    before sock.close() — the port stayed taken until GC. This is exactly the
    path a ServiceRunner stop_grace timeout takes."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free_port = probe.getsockname()[1]
    probe.close()

    @singleton
    class Draining(HttpService):
        port = free_port
        log_level = "critical"
        handle_signals = False

        def create_app(self) -> FastAPI:
            return FastAPI()

    async def scenario():
        service = ContainerInjector({}).get(Draining)
        await service.start()
        stopper = asyncio.create_task(service.stop())
        await asyncio.sleep(0)  # stop() reaches its `await task` (the drain)
        stopper.cancel()
        with pytest.raises(asyncio.CancelledError):
            await stopper
        rebind = socket.socket()  # the port must be free NOW, not after GC
        try:
            rebind.bind(("127.0.0.1", free_port))
        finally:
            rebind.close()

    asyncio.run(scenario())


def test_cancelled_start_leaves_nothing_behind():
    """Regression: cancelling start() while uvicorn was still starting up
    (e.g. a hung lifespan) left the serve task, the bound socket and the
    signal handlers alive."""
    import signal as signal_module
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def hung_startup(app):
        await asyncio.sleep(30)  # keeps start() polling long enough to cancel
        yield  # pragma: no cover

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free_port = probe.getsockname()[1]
    probe.close()

    @singleton
    class HungOnPort(HttpService):
        port = free_port
        log_level = "critical"

        def create_app(self) -> FastAPI:
            return FastAPI(lifespan=hung_startup)

    def sentinel(sig, frame):  # pragma: no cover — never actually fired
        pass

    previous = signal_module.signal(signal_module.SIGINT, sentinel)
    try:

        async def scenario():
            service = ContainerInjector({}).get(HungOnPort)
            starter = asyncio.create_task(service.start())
            await asyncio.sleep(0.1)  # start() is polling; uvicorn hangs in lifespan startup
            starter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await starter
            assert signal_module.getsignal(signal_module.SIGINT) is sentinel  # handlers restored
            with pytest.raises(RuntimeError):
                _ = service.bound_port  # state reset — the service never "started"
            rebind = socket.socket()  # the port is free NOW
            try:
                rebind.bind(("127.0.0.1", free_port))
            finally:
                rebind.close()

        asyncio.run(scenario())
    finally:
        signal_module.signal(signal_module.SIGINT, previous)


def test_double_start_raises_instead_of_leaking_the_first_server():
    async def scenario():
        service = ContainerInjector({}).get(PingService)
        await service.start()
        try:
            with pytest.raises(RuntimeError, match="already started"):
                await service.start()
        finally:
            await service.stop()

    asyncio.run(scenario())


def test_signal_handlers_are_saved_and_restored():
    """Regression: the bridge silently clobbered pre-existing signal handlers
    and left them gone after stop()."""
    import signal as signal_module

    sentinel_calls = []

    def sentinel(sig, frame):  # pragma: no cover — never actually fired
        sentinel_calls.append(sig)

    previous = signal_module.signal(signal_module.SIGINT, sentinel)
    try:

        @singleton
        class Quiet(HttpService):
            port = 0
            log_level = "critical"

            def create_app(self) -> FastAPI:
                return FastAPI()

        async def scenario():
            service = ContainerInjector({}).get(Quiet)
            await service.start()
            assert signal_module.getsignal(signal_module.SIGINT) is not sentinel  # bridge took over
            await service.stop()
            assert signal_module.getsignal(signal_module.SIGINT) is sentinel  # and gave it back

        asyncio.run(scenario())
    finally:
        signal_module.signal(signal_module.SIGINT, previous)


def test_start_raises_on_busy_port_instead_of_failing_silently():
    async def scenario():
        blocker = socket.socket()
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        try:

            @singleton
            class Collider(HttpService):
                port = busy_port
                log_level = "critical"

                def create_app(self) -> FastAPI:
                    return FastAPI()

            container = ContainerInjector({})
            service = container.get(Collider)
            with pytest.raises(OSError):  # we bind the socket ourselves — a plain, catchable error
                await service.start()
        finally:
            blocker.close()

    asyncio.run(scenario())


# ---- what the server tells the outside world ---------------------------------------------

class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(record.getMessage())


def _logging_service(records: _Records, **attributes) -> type[HttpService]:
    """The shape real apps have: their own Config, uvicorn's access channel on their handler."""

    @singleton
    class Service(HttpService):
        port = 0
        log_level = "info"

        def create_app(self) -> FastAPI:
            app = FastAPI()

            @app.get("/callback")
            def callback(code: str = "") -> dict[str, str]:
                return {}

            return app

        def uvicorn_config(self, app: FastAPI) -> uvicorn.Config:
            access = logging.getLogger("uvicorn.access")
            access.handlers = [records]
            access.propagate = False
            access.setLevel(logging.INFO)
            return uvicorn.Config(app, host=self.host, port=self.port, log_config=None, log_level="info")

    for name, value in attributes.items():
        setattr(Service, name, value)
    return Service


async def _call(service: HttpService) -> httpx.Response:
    await service.start()
    try:
        async with httpx.AsyncClient() as client:
            return await client.get(f"http://127.0.0.1:{service.bound_port}/callback?code=one-time-code")
    finally:
        await service.stop()


def test_by_default_urls_stay_out_of_the_log_even_with_an_overridden_config():
    """Both things apps do in real life at once: overriding uvicorn_config and pointing
    the access channel at their own handler. A query string may carry tokens and sign-in
    codes; it must not reach a log unless someone asked for that log."""
    records = _Records()
    service = ContainerInjector({}).get(_logging_service(records))

    response = asyncio.run(_call(service))

    assert response.status_code == 200
    assert records.lines == []


def test_the_server_header_is_off_by_default():
    service = ContainerInjector({}).get(_logging_service(_Records()))

    assert "server" not in asyncio.run(_call(service)).headers


def test_the_access_log_is_a_deliberate_switch():
    records = _Records()
    service = ContainerInjector({}).get(_logging_service(records, access_log=True, server_header=True))

    response = asyncio.run(_call(service))

    assert response.headers["server"] == "uvicorn"
    assert any("/callback" in line for line in records.lines)
