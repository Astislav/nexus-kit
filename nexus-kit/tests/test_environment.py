from pathlib import Path

import pytest
from pydantic import ValidationError, model_validator
from pydantic_settings import SettingsConfigDict

from nexus_kit.interfaces import EnvironmentInterface


class Env(EnvironmentInterface):
    NEXUS_TEST_NAME: str = "default"
    NEXUS_TEST_FLAG: bool = False

    def __init__(self, env_path: Path) -> None:
        super().__init__(_env_file=env_path)


def test_env_file_values_override_defaults(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("NEXUS_TEST_NAME=from_file\nNEXUS_TEST_FLAG=true\n", encoding="utf-8")
    env = Env(env_file)
    assert env.NEXUS_TEST_NAME == "from_file"
    assert env.NEXUS_TEST_FLAG is True


def test_defaults_apply_without_env_file(tmp_path):
    env = Env(tmp_path / "missing.env")
    assert env.NEXUS_TEST_NAME == "default"
    assert env.NEXUS_TEST_FLAG is False


def test_bom_and_foreign_keys_are_tolerated(tmp_path):
    """Windows editors save .env with a BOM; shared .env files carry other tools' keys."""
    env_file = tmp_path / ".env"
    env_file.write_bytes("NEXUS_TEST_NAME=bom_file\nSOME_OTHER_TOOL_VAR=whatever\n".encode("utf-8-sig"))
    env = Env(env_file)
    assert env.NEXUS_TEST_NAME == "bom_file"


# ---- load(): the startup path ------------------------------------------------------------

class Required(EnvironmentInterface):
    """A plain app config: no __init__, one required key, one list parsed from JSON."""

    NEXUS_TEST_TOKEN: str
    NEXUS_TEST_PORT: int = 8000
    NEXUS_TEST_ITEMS: list[int] = []


def test_load_reads_the_file_without_any_init_in_the_subclass(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("NEXUS_TEST_TOKEN=abc\nNEXUS_TEST_PORT=9000\n", encoding="utf-8")

    env = Required.load(str(env_file))  # Root.external returns str

    assert isinstance(env, Required)
    assert (env.NEXUS_TEST_TOKEN, env.NEXUS_TEST_PORT) == ("abc", 9000)


def test_load_accepts_a_path_and_explicit_values(tmp_path):
    env = Required.load(tmp_path / "missing.env", NEXUS_TEST_TOKEN="given")

    assert env.NEXUS_TEST_TOKEN == "given"


def test_a_bad_config_stops_the_process_naming_keys_and_never_values(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("NEXUS_TEST_PORT=s3cr3t-value\n", encoding="utf-8")

    with pytest.raises(SystemExit) as stopped:
        Required.load(env_file)

    message = str(stopped.value.code)
    assert str(env_file) in message
    assert "NEXUS_TEST_TOKEN: not set" in message
    assert "NEXUS_TEST_PORT: " in message
    assert "s3cr3t-value" not in message
    assert "errors.pydantic.dev" not in message


def test_a_missing_file_is_said_out_loud(tmp_path):
    """The usual cause of "key not set" on a fresh machine: nobody created .env."""
    with pytest.raises(SystemExit) as stopped:
        Required.load(tmp_path / "nowhere.env")

    assert "file not found" in str(stopped.value.code)


def test_a_malformed_list_stops_the_process_without_the_value(tmp_path):
    """pydantic-settings fails these before validation, with a different exception."""
    env_file = tmp_path / ".env"
    env_file.write_text("NEXUS_TEST_TOKEN=abc\nNEXUS_TEST_ITEMS=s3cr3t-not-json\n", encoding="utf-8")

    with pytest.raises(SystemExit) as stopped:
        Required.load(env_file)

    message = str(stopped.value.code)
    assert "NEXUS_TEST_ITEMS" in message
    assert "s3cr3t-not-json" not in message


def test_a_validator_message_of_the_app_reaches_the_operator(tmp_path):
    class Checked(EnvironmentInterface):
        NEXUS_TEST_MODE: str = "on"

        @model_validator(mode="after")
        def _check(self) -> "Checked":
            raise ValueError("MODE needs a partner setting")

    with pytest.raises(SystemExit) as stopped:
        Checked.load(tmp_path / "missing.env")

    assert "MODE needs a partner setting" in str(stopped.value.code)


def test_direct_construction_stays_a_normal_error_and_hides_the_value():
    """Tests build configs directly: a bad one must be an exception pytest can see,
    not a process exit — and even that exception must not print the value."""
    with pytest.raises(ValidationError) as failed:
        Required(NEXUS_TEST_TOKEN="abc", NEXUS_TEST_PORT="s3cr3t-value")

    assert "s3cr3t-value" not in str(failed.value)


def test_a_subclass_that_sets_its_own_model_config_keeps_the_protection():
    class Own(EnvironmentInterface):
        model_config = SettingsConfigDict(env_file=None, extra="ignore")
        NEXUS_TEST_PORT: int = 1

    with pytest.raises(ValidationError) as failed:
        Own(NEXUS_TEST_PORT="s3cr3t-value")

    assert "s3cr3t-value" not in str(failed.value)


def test_direct_construction_reads_no_env_file(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("NEXUS_TEST_TOKEN=from-file\n", encoding="utf-8")

    assert Required(NEXUS_TEST_TOKEN="given").NEXUS_TEST_TOKEN == "given"
    with pytest.raises(ValidationError):
        Required()  # the .env next to it was not read
