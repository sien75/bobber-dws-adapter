"""Generic DingTalk webhook notification sender via dws."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .config import load_notify_config


def run_notify(
    config_dir: Path,
    title: str = "Bobber 通知",
    text: str = "",
) -> int:
    """Send a markdown notification to DingTalk webhook configured in notify-bot.json."""
    body = text.strip() or sys.stdin.read().strip()
    if not body:
        print(json.dumps({"ok": False, "error": "empty message text"}, ensure_ascii=False))
        return 1

    try:
        cfg = load_notify_config(config_dir / "notify-bot.json")
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    token = str(cfg.get("webhook_token") or "").strip()
    if not token or (token.startswith("<") and token.endswith(">")):
        print(json.dumps({"ok": False, "error": "webhook_token not configured"}, ensure_ascii=False))
        return 1

    keyword = str(cfg.get("keyword") or "").strip()
    final_title = title.strip() or "Bobber 通知"
    if keyword and keyword not in final_title and keyword not in body:
        final_title = f"[{keyword}] {final_title}"

    res = subprocess.run(
        [
            "dws",
            "chat",
            "+messages-send",
            "--as",
            "webhook",
            "--webhook-token",
            token,
            "--title",
            final_title,
            "--text",
            body,
            "--format",
            "json",
            "--yes",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    raw_out = res.stdout.strip()
    if res.returncode != 0:
        err_msg = res.stderr.strip() or raw_out or f"exit code {res.returncode}"
        print(json.dumps({"ok": False, "error": err_msg}, ensure_ascii=False))
        return 1

    try:
        parsed = json.loads(raw_out) if raw_out else {}
    except json.JSONDecodeError:
        parsed = {"raw": raw_out}

    if isinstance(parsed, dict) and (parsed.get("ok") is False or parsed.get("success") is False):
        print(json.dumps({"ok": False, "detail": parsed}, ensure_ascii=False))
        return 1

    print(json.dumps({"ok": True, "title": final_title}, ensure_ascii=False))
    return 0
