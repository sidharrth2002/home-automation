"""The repo's .env, and Home Assistant's address from it.

The addresses are read when asked for, not at import: a module imported before load_env() ran would otherwise keep
localhost, which is wrong on a Mac pointed at the server (server/use-server sets HA_URL and HA_HTTP there).
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env():
    """KEY=VALUE lines from .env into the environment; what's already set wins."""
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def ha_http() -> str:
    return os.environ.get("HA_HTTP", "http://localhost:8123")


def ha_ws() -> str:
    return os.environ.get("HA_URL", "ws://localhost:8123/api/websocket")
