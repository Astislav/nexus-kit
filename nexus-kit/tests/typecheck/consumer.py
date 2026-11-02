"""Not a test module: code written the way an app writes it, checked by pyright strict.

If a change to the public API makes any of this stop type-checking, CI fails. Each block
pins something a consumer relies on: nothing here may need a `pyright: ignore`.
"""

import asyncio
from typing import Any

from nexus_kit import Root
from nexus_kit.impl import BackgroundService, ContainerInjector, PeriodicService, ServiceRunner
from nexus_kit.interfaces import EnvironmentInterface, ServiceInterface


class Environment(EnvironmentInterface):  # no __init__ needed
    DATABASE_URL: str = ""
    PORT: int = 8000


def load_config() -> Environment:
    return Environment.load(Root.external(".env"))  # the startup path


def config_for_a_test() -> Environment:
    return Environment(DATABASE_URL="sqlite://", PORT=1)  # field-typed


class SyncService(ServiceInterface):  # a service may be sync...
    def start(self) -> None: ...
    def stop(self) -> None: ...


class AsyncService(ServiceInterface):  # ...or async
    async def start(self) -> None: ...
    async def stop(self) -> None: ...


class Jobs(BackgroundService):
    def launch(self) -> asyncio.Task[Any]:
        return self.spawn(asyncio.sleep(1), name="job")


class Poller(PeriodicService):
    def __init__(self, environment: Environment) -> None:
        self._environment = environment

    @property
    def interval(self) -> float:
        return self._environment.PORT

    async def tick(self) -> None: ...


class Pacing(PeriodicService):  # a step may answer with its own pause
    @property
    def interval(self) -> float:
        return 60

    async def tick(self) -> float:
        return 5


async def serve(environment: Environment) -> None:
    container = ContainerInjector({})
    container.set(Environment, environment)
    async with ServiceRunner(container, [AsyncService, Jobs]):
        container.get(Jobs).launch()
