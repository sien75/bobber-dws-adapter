"""Non-interactive DWS login recovery shared by an instance's IM listeners."""

from __future__ import annotations

import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

from .config import log

CHECK_INTERVAL = 60
NOTICE_INTERVAL = 3600


def _recent(path: Path, interval: int) -> bool:
    try:
        return 0 <= time.time() - path.stat().st_mtime < interval
    except FileNotFoundError:
        return False


def _notify_login() -> None:
    message = "钉钉监听需要重新登录。请在终端执行 dws auth login，登录后 Bobber 会自动重连。"
    log(message)
    if sys.platform == "darwin":
        cmd = ["osascript", "-e", f'display notification "{message}" with title "Bobber"']
    elif sys.platform.startswith("linux"):
        cmd = ["notify-send", "Bobber", message]
    else:
        return
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=True)
    except (OSError, subprocess.SubprocessError):
        log("desktop login notification unavailable")


def check_stream_auth(state_dir: Path) -> None:
    """Let DWS repair its own current login before Bobber restarts the stream."""
    try:
        with (state_dir / "auth-check.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            checked = state_dir / "auth-check.ts"
            if _recent(checked, CHECK_INTERVAL):
                return
            checked.touch()
            # --readonly cannot migrate or refresh the local login state.
            result = subprocess.run(
                ["dws", "auth", "status", "--format", "json"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
            )
            # The CLI writes structured errors to stderr.
            status = json.loads(result.stdout.strip() or result.stderr)
            if not isinstance(status, dict):
                log("unexpected DWS auth status response")
                return
            notice = state_dir / "auth-notice.ts"
            if result.returncode == 0 and status.get("authenticated") is True:
                notice.unlink(missing_ok=True)
                log("DWS authentication confirmed; Bobber will restart the stream")
                return

            # Keep raw status, account identifiers and credentials out of logs and events.
            error = status.get("error")
            details = error if isinstance(error, dict) else status
            hint = str(details.get("hint", ""))
            needs_login = details.get("reason") in ("not_logged_in", "login_required", "unauthenticated")
            if "dws auth login" in hint or needs_login:
                if not _recent(notice, NOTICE_INTERVAL):
                    notice.touch()
                    _notify_login()
            else:
                log("DWS authentication not confirmed; check dws auth status")
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        log(f"DWS auth check failed ({type(exc).__name__}); leaving retries to Bobber")
