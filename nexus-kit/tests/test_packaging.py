from pathlib import Path

import nexus_kit


def test_the_package_declares_itself_typed():
    """Without this marker type checkers treat the whole framework as untyped."""
    assert (Path(nexus_kit.__file__).parent / "py.typed").is_file()
