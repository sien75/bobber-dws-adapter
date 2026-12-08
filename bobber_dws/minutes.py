"""Incremental DingTalk AI minutes poller for Bobber interval triggers."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .state import StateStore


def _extract_items(data: object) -> list[dict]:
    if isinstance(data, list):
        raw_items = data
    elif isinstance(data, dict):
        raw_items = data.get("data") or data.get("items") or data.get("list") or []
    else:
        return []

    if isinstance(raw_items, dict):
        raw_items = raw_items.get("items") or raw_items.get("list") or []
    if not isinstance(raw_items, list):
        return []
    return [it for it in raw_items if isinstance(it, dict)]


def run_minutes(state_dir: Path, limit: int = 30) -> int:
    """Fetch recent minutes via dws, emit only unseen ones to stdout, and update cursor."""
    store = StateStore(state_dir)
    store.state_dir.mkdir(parents=True, exist_ok=True)
    seen_path = store.minutes_seen_file
    seen_path.touch(exist_ok=True)

    res = subprocess.run(
        ["dws", "minutes", "+list-all", "--format", "json"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if res.returncode != 0 or not res.stdout.strip():
        return 0

    try:
        data = json.loads(res.stdout)
    except json.JSONDecodeError:
        return 0

    items = _extract_items(data)
    seen = {ln.strip() for ln in seen_path.read_text(encoding="utf-8").splitlines() if ln.strip()}

    new_lines: list[str] = []
    new_ids: list[str] = []
    for it in items[:limit]:
        tid = str(it.get("taskUuid") or it.get("id") or it.get("uuid") or "").strip()
        if not tid or tid in seen:
            continue
        title = str(it.get("title") or it.get("name") or tid).strip()
        new_ids.append(tid)
        new_lines.append(f"- id={tid} title={title}")

    if not new_lines:
        return 0

    with open(seen_path, "a", encoding="utf-8") as f:
        for tid in new_ids:
            f.write(tid + "\n")

    print("[minutes] channel=minutes from_me=true new meeting notes detected:")
    print("\n".join(new_lines))
    print("Fetch summary/action items if useful, then classify.")
    return 0
