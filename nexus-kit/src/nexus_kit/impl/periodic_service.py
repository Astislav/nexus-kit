import asyncio
import contextlib
import logging
from abc import abstractmethod
from typing import Any

from nexus_kit.impl.background_service import BackgroundService

_log = logging.getLogger("nexus.services")


class PeriodicService(BackgroundService):
    """Repeats one step for as long as the service runs, and survives its failures.

    Subclass and write the step and the pause:

        @singleton
        class Poller(PeriodicService):
            @inject
            def __init__(self, env: Environment, source: SourceInterface) -> None:
                self._env = env
                self._source = source

            @property
            def interval(self) -> float:
                return self._env.POLL_SECONDS

            async def tick(self) -> None:
                await self._source.fetch()

    Contract:
    - `tick()` runs right after start, then again `interval` seconds after the previous
      one finished: steps never overlap, however long one takes.
    - A step that raises is logged with its traceback on the "nexus.services" logger, and
      the next one runs on schedule. One failure cannot stop the work; this is what a bare
      `while True` in `BackgroundService.run()` gets wrong, where the first exception
      ends the loop for good.
    - The pause is `interval`, unless `tick()` returns its own number of seconds: a step
      that knows better (a rate limit, "nothing to do until tomorrow") says so by returning
      it. After a failed step the pause is always `interval`, so `interval` can never be
      left to chance. Leaving it out makes the class impossible to instantiate. A pause
      that is not positive stops the loop with a logged error rather than hammering
      whatever the step calls.
    - `wake()` runs the next step now instead of waiting out the pause. A wake that
      arrives during a step is not lost: the next step follows at once. Call it from the
      event loop (an HTTP handler, another task), not from a foreign thread.
    - Defining `run()` is a `TypeError` at class creation, like `start()` and `stop()`.
      The rest of `BackgroundService` applies: `on_start()`, `on_stop()`, `spawn()`.

    Tests call `await service.tick()` directly: no timers, no started service.
    """

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if "run" in cls.__dict__:
            raise TypeError(
                f"{cls.__name__} must not define run(): PeriodicService owns the loop so that "
                f"a failure cannot end it — put one step in tick(), the pause in interval"
            )

    @property
    @abstractmethod
    def interval(self) -> float:
        """Seconds between the end of one step and the start of the next."""

    @abstractmethod
    async def tick(self) -> float | None:
        """One step of the work. May return the seconds to pause, instead of `interval`."""

    def wake(self) -> None:
        """Run the next step now instead of waiting out the pause."""
        self.__wake_event().set()

    async def run(self) -> None:
        wake = self.__wake_event()
        while True:
            wake.clear()  # before the step: a wake arriving during it must not be lost
            pause = None
            try:
                pause = await self.tick()
            except Exception:
                _log.exception("%s: tick() failed, the next one runs on schedule", type(self).__name__)
            delay = self.interval if pause is None else pause
            if delay <= 0:
                raise ValueError(f"{type(self).__name__}: the pause must be positive, got {delay}")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(wake.wait(), delay)

    def __wake_event(self) -> asyncio.Event:
        # Lazy for the same reason as BackgroundService's bookkeeping: subclasses
        # have their own __init__ and are not required to call super().__init__().
        try:
            return self.__wake
        except AttributeError:
            self.__wake = asyncio.Event()
            return self.__wake
