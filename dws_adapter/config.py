"""Configuration and directory resolution for dws-adapter."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Callable


def log(msg: str) -> None:
    """Write diagnostic logs to stderr so stdout stays clean for JSON events."""
    print(f"[dws-adapter] {msg}", file=sys.stderr, flush=True)


def resolve_dirs(config_dir: str | None = None, state_dir: str | None = None) -> tuple[Path, Path]:
    """Resolve config and state directories: CLI > DWS_ADAPTER_* > legacy environment > local defaults."""
    cfg_raw = config_dir or os.getenv("DWS_ADAPTER_CONFIG_DIR") or os.getenv("BOBBER_CONFIG_DIR") or Path.cwd() / "config"
    st_raw = state_dir or os.getenv("DWS_ADAPTER_STATE_DIR") or os.getenv("BOBBER_STATE_DIR") or Path.cwd() / "state"
    return Path(cfg_raw).expanduser(), Path(st_raw).expanduser()


def load_lines_config(path: Path) -> list[str]:
    """Load non-empty, non-comment lines from a plain-text config file."""
    if not path.exists():
        return []
    items: list[str] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        items.append(line)
    return items


def load_muted_groups(path: Path) -> list[str]:
    """Load muted group patterns from muted-groups.json, ignoring placeholder entries."""
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        log(f"failed to parse {path}: {exc}")
        return []
    if isinstance(data, dict):
        entries = data.get("groups", [])
    elif isinstance(data, list):
        entries = data
    else:
        entries = []

    items: list[str] = []
    for entry in entries:
        if isinstance(entry, str):
            val = entry.strip()
        elif isinstance(entry, dict):
            val = str(entry.get("match") or entry.get("name") or entry.get("id") or "").strip()
        else:
            continue
        if val and not (val.startswith("<") and val.endswith(">")):
            items.append(val)
    return items


def load_notify_config(path: Path) -> dict:
    """Load webhook settings from notify-bot.json."""
    if not path.exists():
        raise FileNotFoundError(f"missing config file: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"invalid JSON object in {path}")
    return data


class MtimeCache:
    """Reloads a config file only when its mtime changes."""

    def __init__(self, path: Path, loader: Callable[[Path], list[str]] = load_lines_config) -> None:
        self.path = path
        self.loader = loader
        self._mtime: float | None = None
        self._items: list[str] = []

    def get(self) -> list[str]:
        try:
            mtime = self.path.stat().st_mtime
        except FileNotFoundError:
            self._mtime = None
            self._items = []
            return self._items
        if self._mtime != mtime:
            self._items = self.loader(self.path)
            self._mtime = mtime
        return self._items
