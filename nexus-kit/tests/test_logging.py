import logging

from injector import singleton

from nexus_kit.impl import ContainerInjector
from nexus_kit.logging import NamedLogger


@singleton
class StorageLogger(NamedLogger):
    name = "tests.storage"


def test_caplog_does_not_see_a_named_logger_on_its_own(caplog):
    """Channels do not propagate to the root logger, on purpose: each one decides where it
    writes. The trap is what follows: a bare caplog stays empty, and a test asserting that
    something is NOT in the logs passes without checking anything."""
    caplog.set_level(logging.DEBUG)

    ContainerInjector({}).get(StorageLogger).warning("secret-123")

    assert caplog.text == ""


def test_the_documented_recipe_captures_a_named_logger(caplog):
    """The recipe from the guide. The logger must come from the container: a NamedLogger is
    not registered with logging.getLogger(), that name would return a different object."""
    log = ContainerInjector({}).get(StorageLogger)
    log.addHandler(caplog.handler)

    log.warning("secret-123")

    assert "secret-123" in caplog.text
    assert logging.getLogger(StorageLogger.name) is not log
