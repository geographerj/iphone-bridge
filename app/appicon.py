"""Where the app's icon lives. A personal icon at static/icon.png and static/icon.ico
(not kept in the repository) wins over the default one that ships with the code."""
from pathlib import Path

_STATIC = Path(__file__).parent / "static"


def path(ext="png"):
    own = _STATIC / f"icon.{ext}"
    return own if own.exists() else _STATIC / f"icon-default.{ext}"
