"""File-locked persistent state helpers (dedupe, chat-name cache, cursors)."""

from __future__ import annotations

import fcntl
import json
import os
import subprocess
import tempfile
from pathlib import Path

from .config import log

SEEN_MAX = 5000


def write_json_atomic(path: Path, payload: object) -> None:
    """Atomically write JSON to disk via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.stem}-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmpf:
            json.dump(payload, tmpf, ensure_ascii=False, indent=2)
            tmpf.write("\n")
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


class StateStore:
    """Per-instance state store backed by files inside state_dir."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.seen_file = state_dir / "seen-message-ids.txt"
        self.seen_lock = state_dir / "seen-message-ids.lock"
        self.chat_names_file = state_dir / "chat-names.json"
        self.chat_names_lock = state_dir / "chat-names.lock"
        self.bus_reset_lock = state_dir / "bus-reset.lock"
        self.bus_reset_ts_file = state_dir / "bus-reset.ts"
        self.minutes_seen_file = state_dir / ".minutes-seen"

    def ensure_ready(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.seen_file.touch(exist_ok=True)
        if not self.chat_names_file.exists():
            self.chat_names_file.write_text("{}\n", encoding="utf-8")

    def seen_before(self, mid: str) -> bool:
        if not mid:
            return False
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with open(self.seen_lock, "a+", encoding="utf-8") as lockf:
            fcntl.flock(lockf, fcntl.LOCK_SH)
            try:
                if not self.seen_file.exists():
                    return False
                with open(self.seen_file, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.rstrip("\n") == mid:
                            return True
                return False
            finally:
                fcntl.flock(lockf, fcntl.LOCK_UN)

    def mark_seen(self, mid: str) -> None:
        if not mid:
            return
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with open(self.seen_lock, "a+", encoding="utf-8") as lockf:
            fcntl.flock(lockf, fcntl.LOCK_EX)
            try:
                lines: list[str] = []
                if self.seen_file.exists():
                    lines = [ln.rstrip("\n") for ln in self.seen_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
                if mid not in lines:
                    lines.append(mid)
                if len(lines) > SEEN_MAX * 2:
                    lines = lines[-SEEN_MAX:]
                self.seen_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
            finally:
                fcntl.flock(lockf, fcntl.LOCK_UN)

    def lookup_chat_title(self, cid: str) -> str:
        """Resolve and cache a human-readable group title via dws chat +conversation-info."""
        if not cid:
            return ""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with open(self.chat_names_lock, "a+", encoding="utf-8") as lockf:
            fcntl.flock(lockf, fcntl.LOCK_EX)
            try:
                cache: dict[str, str] = {}
                if self.chat_names_file.exists():
                    try:
                        loaded = json.loads(self.chat_names_file.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            cache = {str(k): str(v) for k, v in loaded.items()}
                    except Exception:
                        cache = {}

                if cache.get(cid):
                    return cache[cid]

                title = ""
                try:
                    res = subprocess.run(
                        ["dws", "chat", "+conversation-info", "--group", cid, "-f", "json"],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    if res.returncode == 0 and res.stdout.strip():
                        info = json.loads(res.stdout)
                        conv = info.get("result", {}).get("conversationInfo", {})
                        if isinstance(conv, dict):
                            title = str(conv.get("title") or "").strip()
                except Exception as exc:
                    log(f"conversation-info lookup failed cid={cid}: {exc}")

                if title:
                    cache[cid] = title
                    write_json_atomic(self.chat_names_file, cache)
                    return title
                return cid
            finally:
                fcntl.flock(lockf, fcntl.LOCK_UN)

    def load_poll_cursor(self, kind: str, now_ts: float, max_lookback: float = 1800.0) -> float:
        cursor_file = self.state_dir / f"poll-cursor-{kind}.txt"
        min_ts = now_ts - max_lookback
        try:
            raw = cursor_file.read_text(encoding="utf-8").strip()
            if raw:
                saved = float(raw)
                return max(min_ts, min(saved, now_ts))
        except (OSError, ValueError):
            pass
        return min_ts

    def save_poll_cursor(self, kind: str, ts_val: float) -> None:
        cursor_file = self.state_dir / f"poll-cursor-{kind}.txt"
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            cursor_file.write_text(f"{ts_val:.3f}\n", encoding="utf-8")
        except OSError as exc:
            log(f"failed to save poll cursor {cursor_file}: {exc}")
