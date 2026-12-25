"""Settings by name: the environment first, then the service's .env file. Values are never logged.

The file is read at each call, so a key added to .env needs no restart. The service names its file once at startup;
without one, only the environment counts.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from dotenv import dotenv_values

_dotenv: Callable[[], Path | None] = lambda: None  # noqa: E731


def use_dotenv(path: Callable[[], Path | None]) -> None:
    global _dotenv
    _dotenv = path


def setting(name: str) -> str:
    val = os.environ.get(name)
    path = _dotenv()
    if val is None and path is not None and path.exists():
        val = dotenv_values(path).get(name)
    return (val or "").strip()
