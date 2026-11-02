import logging
from typing import ClassVar

from injector import inject

from nexus_kit.logging.stdout_handler import StdoutHandler


class NamedLogger(logging.Logger):
    """Base for a typed, DI-injectable logger channel.

    Subclass and set `name` (and optionally `level`) — nexus wires the
    handler for you. Each subclass is its own container-resolvable type:
    inject it by type annotation, no string-keyed lookups.

        @singleton
        class StorageLogger(NamedLogger):
            name = "app.storage"

        class Storage:
            @inject
            def __init__(self, log: StorageLogger): ...

    To add another handler (e.g. a Qt signal sink for a log-view widget),
    override `__init__` and call `super().__init__(handler)` first:

        @singleton
        class StorageLogger(NamedLogger):
            name = "app.storage"

            @inject
            def __init__(self, handler: StdoutHandler, qt_handler: QtLogHandler):
                super().__init__(handler)
                self.addHandler(qt_handler)
    """

    # Deliberately class-level where Logger has them per instance: the channel IS the class.
    name: ClassVar[str]  # pyright: ignore[reportIncompatibleVariableOverride]
    level: ClassVar[int] = logging.INFO  # pyright: ignore[reportIncompatibleVariableOverride]

    @inject
    def __init__(self, handler: StdoutHandler):
        # Read the class attribute before Logger.__init__ shadows `self.level`
        # with an instance attribute (it defaults to NOTSET if not passed here).
        level = self.level
        super().__init__(self.name, level)
        self.addHandler(handler)
        self.propagate = False
