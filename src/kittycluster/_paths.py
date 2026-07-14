"""Path helpers for kittyCluster."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import os


@lru_cache(maxsize=1)
def framework_root() -> Path:
    env_home = os.environ.get("KITTYSPLOIT_HOME")
    if env_home:
        candidate = Path(env_home).expanduser().resolve()
        if (candidate / "core").is_dir():
            return candidate

    here = Path(__file__).resolve().parent
    for directory in (here, *here.parents):
        if (directory / "core").is_dir() and (directory / "core" / "framework").is_dir():
            return directory

    raise FileNotFoundError(
        "KittySploit framework root not found. Set KITTYSPLOIT_HOME to the install directory."
    )


def shared_static_img_dir() -> Path:
    return framework_root() / "interfaces" / "static" / "img"
