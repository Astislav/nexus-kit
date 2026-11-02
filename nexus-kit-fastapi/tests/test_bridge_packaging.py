from pathlib import Path

import nexus_kit_fastapi


def test_the_package_declares_itself_typed():
    assert (Path(nexus_kit_fastapi.__file__).parent / "py.typed").is_file()
