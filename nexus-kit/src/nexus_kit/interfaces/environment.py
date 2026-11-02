from pathlib import Path
from typing import Any, Self

from injector import singleton
from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError


@singleton
class EnvironmentInterface(BaseSettings):
    """Typed config. Two ways in, one per purpose:

    - `Environment.load(Root.external(".env"))` is the app's startup path: it reads the
      file, and a bad config stops the process with the keys to fix, not a traceback.
    - `Environment(FIELD=value)` is for tests: typed by the fields, reads no `.env`
      unless the subclass sets `env_file`, and raises a plain ValidationError.
    """

    # utf-8-sig: Windows editors (Notepad) save .env with a BOM — without this the
    # first key silently becomes '\ufeffKEY' and validation fails with a cryptic error.
    # extra="ignore": .env files often carry keys for other tools (compose, direnv).
    # hide_input_in_errors: a value that fails validation may be a secret; pydantic would
    # otherwise print it, and error text ends up in logs, chats and screenshots.
    model_config = SettingsConfigDict(env_file_encoding="utf-8-sig", extra="ignore", hide_input_in_errors=True)

    @classmethod
    def load(cls, env_file: str | Path | None = None, **values: Any) -> Self:
        """Read config for a real start. `env_file=None` reads the process environment only.

        A subclass does not need an `__init__` for this. Exits the process when the config
        is unusable; the message names keys and never the values.
        """
        try:
            # The only place an app's config touches pydantic-settings' private-looking
            # parameter: type checkers cannot see it through a subclass with fields.
            return cls(_env_file=env_file, **values)  # pyright: ignore[reportCallIssue]
        except ValidationError as error:
            raise SystemExit(_report(env_file, _problems(error))) from None
        except SettingsError as error:  # e.g. a list field that is not valid JSON
            raise SystemExit(_report(env_file, [str(error)])) from None


def _problems(error: ValidationError) -> list[str]:
    problems: list[str] = []
    for item in error.errors(include_url=False, include_context=False, include_input=False):
        key = ".".join(str(part) for part in item["loc"])
        reason = "not set" if item["type"] == "missing" else item["msg"]
        problems.append(f"{key}: {reason}" if key else reason)
    return problems


def _report(env_file: str | Path | None, problems: list[str]) -> str:
    source = "the environment" if env_file is None else str(env_file)
    if env_file is not None and not Path(env_file).is_file():
        source += " (file not found)"
    return "\n".join([f"Cannot start, check the configuration in {source}:", *(f"  - {p}" for p in problems)])
