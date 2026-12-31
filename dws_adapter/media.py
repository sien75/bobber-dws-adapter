"""Download and cache DingTalk IM image/media resources via `dws` CLI."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from .config import log

IMAGE_MARKER_RE = re.compile(r"\[图片消息\]\(mediaId=([^)\s]+)\)")
DOWNLOAD_HINT_RE = re.compile(r"\s*注意：如需下载使用\s*dws chat message download-media\s*命令下载")

DEFAULT_DOWNLOAD_TIMEOUT = 20.0
_PATH_KEYS = ("outputPath", "output_path", "path", "filePath", "file_path", "savedPath", "saved_path")


def _find_cached_file(target_dir: Path) -> Path | None:
    if not target_dir.is_dir():
        return None
    candidates: list[Path] = []
    for p in target_dir.iterdir():
        if p.name.startswith(".") or not p.is_file():
            continue
        if p.suffix in {".tmp", ".part"}:
            continue
        candidates.append(p)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return candidates[0]


def _extract_path_from_json(stdout: str, target_dir: Path) -> Path | None:
    raw = (stdout or "").strip()
    if not raw:
        return None
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    containers = [obj]
    for nested_key in ("data", "result"):
        nested = obj.get(nested_key)
        if isinstance(nested, dict):
            containers.append(nested)
    for container in containers:
        for key in _PATH_KEYS:
            val = container.get(key)
            if isinstance(val, str) and val.strip():
                p = Path(val.strip())
                if not p.is_absolute():
                    p = target_dir / p
                if p.is_file():
                    return p.resolve()
    return None


def download_media(
    media_id: str,
    message_id: str,
    conversation_id: str,
    state_dir: Path,
    timeout: float = DEFAULT_DOWNLOAD_TIMEOUT,
) -> str | None:
    """Download a DingTalk mediaId into `$DWS_ADAPTER_STATE_DIR/media/YYYY-MM-DD/<hash>/` and return its local path."""
    mid = (media_id or "").strip()
    if not mid:
        return None

    key = hashlib.sha256(mid.encode("utf-8")).hexdigest()[:12]
    day = datetime.now().astimezone().strftime("%Y-%m-%d")
    target_dir = state_dir / "media" / day / key
    target_dir.mkdir(parents=True, exist_ok=True)

    cached = _find_cached_file(target_dir)
    if cached is not None:
        return str(cached.resolve())

    cmd = [
        "dws",
        "chat",
        "+messages-resource-download",
        "--type",
        "mediaId",
        "--resource-id",
        mid,
        "--output",
        ".",
        "-f",
        "json",
    ]
    if message_id:
        cmd.extend(["--message-id", message_id])
    if conversation_id:
        cmd.extend(["--open-conversation-id", conversation_id])

    try:
        res = subprocess.run(
            cmd,
            cwd=str(target_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        log(f"media download failed (media_id={key}): {exc}")
        return None

    if res.returncode != 0:
        err = (res.stderr or res.stdout or "").strip()
        log(f"media download rc={res.returncode} (media_id={key}): {err[:200]}")
        return None

    saved = _extract_path_from_json(res.stdout, target_dir) or _find_cached_file(target_dir)
    if saved is None:
        log(f"media download succeeded but no file found in {target_dir}")
        return None
    return str(saved.resolve())


def enrich_text_with_media(
    text: str,
    message_id: str,
    conversation_id: str,
    state_dir: Path,
    enabled: bool = True,
) -> tuple[str, list[str]]:
    """Replace `[图片消息](mediaId=...)` markers with downloaded local paths `[图片: /path/to/file]`."""
    if not enabled or not text or "[图片消息](mediaId=" not in text:
        return text, []

    matches = list(IMAGE_MARKER_RE.finditer(text))
    if not matches:
        return text, []

    resolved: dict[str, str] = {}
    media_paths: list[str] = []
    for m in matches:
        media_id = m.group(1)
        if media_id in resolved:
            continue
        local_path = download_media(media_id, message_id, conversation_id, state_dir)
        if local_path:
            resolved[media_id] = local_path
            media_paths.append(local_path)

    if not resolved:
        return text, []

    def _replace(m: re.Match[str]) -> str:
        local = resolved.get(m.group(1))
        return f"[图片: {local}]" if local else m.group(0)

    updated = IMAGE_MARKER_RE.sub(_replace, text)
    updated = DOWNLOAD_HINT_RE.sub("", updated).strip()
    return updated, media_paths
