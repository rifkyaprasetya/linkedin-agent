"""Environment loading for the LinkedIn agent.

Variables come from ``HERMES_ENV_FILE`` when set, otherwise from
``%LOCALAPPDATA%\\hermes\\.env`` (``~/.hermes/.env`` on non-Windows). Values
already in the process environment win over the file.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv


def _default_env_file() -> Path:
    local_appdata = os.environ.get("LOCALAPPDATA")
    if local_appdata:
        return Path(local_appdata) / "hermes" / ".env"
    return Path.home() / ".hermes" / ".env"


ENV_FILE = (
    Path(os.environ["HERMES_ENV_FILE"]).expanduser()
    if os.environ.get("HERMES_ENV_FILE")
    else _default_env_file()
)

_loaded = False


def load_env() -> Path:
    """Load ``ENV_FILE`` into ``os.environ`` once; return its path."""
    global _loaded
    if not _loaded:
        load_dotenv(ENV_FILE, override=False)
        _loaded = True
    return ENV_FILE


def require_env(name: str) -> str:
    """Return the variable ``name`` (after :func:`load_env`) or raise naming the env file."""
    load_env()
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"{name} is not set. Add it to {ENV_FILE} or export it in your environment.")
    return value
