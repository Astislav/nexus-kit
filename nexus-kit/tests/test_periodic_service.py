import asyncio
import logging

import pytest
from injector import inject, singleton

from nexus_kit.impl import BackgroundService, ContainerInjector, PeriodicService, ServiceRunner


class Counter(PeriodicService):
    def __init__(self, pause: float = 0.005, fail_on: tuple[int, ...] = ()) -> None:
        self.pause = pause
        self.fail_on = fail_on
        self.calls = 0

    @property
    def interval(self) -> float:
        return self.pause

    async def tick(self) -> None:
        self.calls += 1
        if self.calls in self.fail_on:
            raise ConnectionError("database is busy")


async def _until(predicate, timeout=1.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition not reached")
        await asyncio.sleep(0.002)


def test_it_repeats_until_stopped():
    async def scenario():
        service = Counter()
        await service.start()
        await _until(lambda: service.calls >= 3)
        await service.stop()
        calls = service.calls
        await asyncio.sleep(0.02)
        assert service.calls == calls

    asyncio.run(scenario())


def test_the_first_step_runs_right_after_start_not_after_a_pause():
    async def scenario():
        service = Counter(pause=3600)
        await service.start()
        await _until(lambda: service.calls == 1)
        await service.stop()

    asyncio.run(scenario())


def test_a_failing_step_is_logged_and_the_next_one_still_runs(caplog):
    """The reason this class exists: one transient failure must not end the work."""

    async def scenario():
        service = Counter(fail_on=(1, 2))
        await service.start()
        await _until(lambda: service.calls >= 4)
        await service.stop()

    with caplog.at_level(logging.ERROR, logger="nexus.services"):
        asyncio.run(scenario())

    failures = [r for r in caplog.records if "tick() failed" in r.getMessage()]
    assert len(failures) == 2
    assert "Counter" in failures[0].getMessage()
    assert failures[0].exc_info and failures[0].exc_info[0] is ConnectionError


def test_steps_never_overlap():
    class Slow(PeriodicService):
        def __init__(self) -> None:
            self.active = 0
            self.peak = 0
            self.calls = 0

        @property
        def interval(self) -> float:
            return 0.001

        async def tick(self) -> None:
            self.calls += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(0.01)
            self.active -= 1

    async def scenario():
        service = Slow()
        await service.start()
        await _until(lambda: service.calls >= 3)
        await service.stop()
        assert service.peak == 1

    asyncio.run(scenario())


def test_stop_cancels_a_step_in_progress():
    class Hanging(PeriodicService):
        def __init__(self) -> None:
            self.started = False
            self.cancelled = False

        @property
        def interval(self) -> float:
            return 3600

        async def tick(self) -> None:
            self.started = True
            try:
                await asyncio.sleep(3600)
            except asyncio.CancelledError:
                self.cancelled = True
                raise

    async def scenario():
        service = Hanging()
        await service.start()
        await _until(lambda: service.started)
        await service.stop()
        assert service.cancelled  # cancellation is not mistaken for a failed step

    asyncio.run(scenario())


# ---- wake() -------------------------------------------------------------------------------

def test_wake_runs_the_next_step_without_waiting_out_the_pause():
    async def scenario():
        service = Counter(pause=3600)
        await service.start()
        await _until(lambda: service.calls == 1)
        service.wake()
        await _until(lambda: service.calls == 2)
        await service.stop()

    asyncio.run(scenario())


def test_a_wake_during_a_step_is_not_lost():
    class Gated(PeriodicService):
        def __init__(self) -> None:
            self.calls = 0
            self.entered = asyncio.Event()
            self.release = asyncio.Event()

        @property
        def interval(self) -> float:
            return 3600

        async def tick(self) -> None:
            self.calls += 1
            self.entered.set()
            await self.release.wait()

    async def scenario():
        service = Gated()
        await service.start()
        await service.entered.wait()
        service.wake()  # the step is still running
        service.release.set()
        await _until(lambda: service.calls == 2)
        await service.stop()

    asyncio.run(scenario())


def test_wake_on_a_service_that_is_not_running_is_harmless():
    Counter().wake()


# ---- interval -----------------------------------------------------------------------------

def test_interval_is_read_after_each_step():
    class Backoff(PeriodicService):
        def __init__(self) -> None:
            self.calls = 0

        @property
        def interval(self) -> float:
            return 3600 if self.calls >= 2 else 0.001

        async def tick(self) -> None:
            self.calls += 1

    async def scenario():
        service = Backoff()
        await service.start()
        await _until(lambda: service.calls == 2)
        await asyncio.sleep(0.02)
        assert service.calls == 2  # the longer pause took effect
        await service.stop()

    asyncio.run(scenario())


def test_a_non_positive_interval_stops_the_loop_instead_of_hammering(caplog):
    async def scenario():
        service = Counter(pause=0)
        await service.start()
        await asyncio.sleep(0.02)
        assert service.calls == 1
        await service.stop()

    with caplog.at_level(logging.ERROR, logger="nexus.services"):
        asyncio.run(scenario())

    [record] = [r for r in caplog.records if r.exc_info and r.exc_info[0] is ValueError]
    assert "pause must be positive" in str(record.exc_info[1])


class Pacing(PeriodicService):
    """The shape real sync services have: the step knows how long to wait."""

    def __init__(self, answers: list[float | Exception | None]) -> None:
        self.answers = answers
        self.calls = 0

    @property
    def interval(self) -> float:
        return 3600

    async def tick(self) -> float | None:
        self.calls += 1
        answer = self.answers[min(self.calls, len(self.answers)) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_a_step_can_set_its_own_pause():
    async def scenario():
        service = Pacing([0.001, 0.001, 3600])
        await service.start()
        await _until(lambda: service.calls == 3)
        await asyncio.sleep(0.02)
        assert service.calls == 3  # the third step asked for a long pause
        await service.stop()

    asyncio.run(scenario())


def test_a_step_that_returns_nothing_gets_the_interval():
    async def scenario():
        service = Pacing([None])
        await service.start()
        await _until(lambda: service.calls == 1)
        await asyncio.sleep(0.02)
        assert service.calls == 1
        await service.stop()

    asyncio.run(scenario())


def test_after_a_failed_step_the_pause_is_the_interval_and_the_loop_lives():
    """A step that dies before it can say how long to wait must not stop the loop."""

    async def scenario():
        service = Pacing([ConnectionError("database is busy")])
        await service.start()
        await _until(lambda: service.calls == 1)
        service.wake()  # alive: waiting out the interval, and wakes up
        await _until(lambda: service.calls == 2)
        await service.stop()

    asyncio.run(scenario())


def test_a_non_positive_pause_from_the_step_stops_the_loop_too(caplog):
    async def scenario():
        service = Pacing([0])
        await service.start()
        await asyncio.sleep(0.02)
        assert service.calls == 1
        await service.stop()

    with caplog.at_level(logging.ERROR, logger="nexus.services"):
        asyncio.run(scenario())

    assert any("pause must be positive" in str(r.exc_info[1]) for r in caplog.records if r.exc_info)


# ---- doing it wrong is not possible -------------------------------------------------------

def test_defining_run_is_rejected_at_class_creation():
    with pytest.raises(TypeError, match="must not define run"):
        type("Broken", (PeriodicService,), {"run": lambda self: None})


@pytest.mark.parametrize("method", ["start", "stop"])
def test_start_and_stop_stay_forbidden(method):
    with pytest.raises(TypeError, match=f"must not define {method}"):
        type("Broken", (PeriodicService,), {method: lambda self: None})


def test_forgetting_the_interval_makes_the_class_impossible_to_instantiate():
    class NoInterval(PeriodicService):
        async def tick(self) -> None: ...

    with pytest.raises(TypeError, match="interval"):
        NoInterval()


def test_forgetting_tick_makes_the_class_impossible_to_instantiate():
    class NoTick(PeriodicService):
        @property
        def interval(self) -> float:
            return 1

    with pytest.raises(TypeError, match="tick"):
        NoTick()


def test_subclass_fields_cannot_shadow_the_internals():
    class Fields(Counter):
        def __init__(self) -> None:
            super().__init__(pause=3600)
            self._wake = "a field"
            self._event = "a field"
            self._state = "a field"

    async def scenario():
        service = Fields()
        await service.start()
        await _until(lambda: service.calls == 1)
        service.wake()
        await _until(lambda: service.calls == 2)
        await service.stop()

    asyncio.run(scenario())


def test_the_class_keeps_nothing_in_the_single_underscore_namespace():
    names = {
        name for name in vars(PeriodicService)
        if not (name.startswith("__") and name.endswith("__"))
        and not name.startswith("_PeriodicService__")
        and not name.startswith("_abc_")
    }

    assert names == {"interval", "tick", "wake", "run"}


# ---- in the framework ---------------------------------------------------------------------

def test_it_works_from_the_container_under_service_runner():
    @singleton
    class Dependency:
        pause = 0.005

    @singleton
    class Worker(PeriodicService):
        @inject
        def __init__(self, dependency: Dependency) -> None:
            self.dependency = dependency  # no super().__init__()
            self.calls = 0

        @property
        def interval(self) -> float:
            return self.dependency.pause

        async def tick(self) -> None:
            self.calls += 1

    async def scenario():
        container = ContainerInjector({})
        async with ServiceRunner(container, [Worker]):
            worker = container.get(Worker)
            await _until(lambda: worker.calls >= 2)
        assert not worker.running

    asyncio.run(scenario())


def test_a_step_can_be_tested_directly_without_timers():
    service = Counter()

    asyncio.run(service.tick())

    assert service.calls == 1


def test_it_is_a_background_service():
    assert issubclass(PeriodicService, BackgroundService)
