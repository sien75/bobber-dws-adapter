"""Long-lived DingTalk IM stream adapter."""

from __future__ import annotations

import fcntl
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .auth import check_stream_auth
from .config import MtimeCache, load_lines_config, load_muted_groups, log
from .media import enrich_text_with_media
from .state import StateStore

DEFAULT_DEBOUNCE_SECONDS = 5.0
MAX_BATCH_SIZE = 10
SLEEP_CHECK_INTERVAL = 5.0
SLEEP_JUMP_THRESHOLD = 30.0
BUS_HEALTH_INTERVAL = 120.0
BUS_RESET_COOLDOWN = 60.0
RECENT_POLL_INTERVAL = 20.0

_TZ_SUFFIX_RE = re.compile(r"(?:[zZ]|[+-]\d{2}:?\d{2})$")
_BARE_DATETIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?$")

KIND_MAP = {
    "group": "all-group",
    "all-group": "all-group",
    "direct": "all-direct",
    "all-direct": "all-direct",
}


def normalize_kind(raw_kind: str) -> str:
    """Normalize CLI kind to dws stream kind ('all-group' or 'all-direct')."""
    key = raw_kind.strip().lower()
    if key not in KIND_MAP:
        raise ValueError(f"unsupported stream kind: {raw_kind!r} (expected group|direct|all-group|all-direct)")
    return KIND_MAP[key]


def normalize_time_iso(raw: str) -> str:
    """Attach local timezone offset to bare timestamps so downstream parsers don't assume UTC."""
    s = raw.strip()
    if not s:
        return ""
    if _TZ_SUFFIX_RE.search(s):
        return s
    if _BARE_DATETIME_RE.match(s):
        try:
            dt = datetime.fromisoformat(s.replace(" ", "T"))
            return dt.astimezone().isoformat(timespec="seconds")
        except ValueError:
            return s
    return s


def dig(data: dict, *keys: str, default: str = "") -> str:
    payload = data.get("payload") if isinstance(data.get("payload"), dict) else {}
    for k in keys:
        v = data.get(k)
        if v is None:
            v = payload.get(k)
        if v is not None and v != "":
            return v
    return default


def extract_body(data: dict) -> str:
    body = dig(data, "content", "text", "message", default="")
    if isinstance(body, dict):
        body = body.get("text") or body.get("content") or json.dumps(body, ensure_ascii=False)
    return str(body or "").strip()


def is_ignored(patterns: list[str], *haystacks: str) -> bool:
    if not patterns:
        return False
    combined = "\n".join(h for h in haystacks if h)
    return any(p in combined for p in patterns)


def compute_signals(aliases: list[str], sender: str, body: str) -> tuple[str, str]:
    from_me = any(alias in sender for alias in aliases) if sender else False
    mentions_me = False
    if body:
        for alias in aliases:
            if f"@{alias}" in body or f"({alias})" in body or f"（{alias}）" in body:
                mentions_me = True
                break
    return ("true" if from_me else "false", "true" if mentions_me else "false")


def parse_event(
    data: dict,
    dws_kind: str,
    aliases: list[str],
    ignore_patterns: list[str],
    store: StateStore,
    download_media: bool = True,
) -> dict | None:
    """Parse a raw dws IM event dict into a normalized event dict, or None to skip."""
    mid = str(dig(data, "message_id", "msg_id", "id", default="") or "")
    cid = str(dig(data, "conversation_id", "chat_id", "open_conversation_id", default="") or "")
    sender = str(dig(data, "sender", "sender_name", "sender_nick", "sender_open_dingtalk_id", default="") or "")
    body = extract_body(data)
    event_type = str(dig(data, "type", default="") or "").lower()
    create_time = normalize_time_iso(str(dig(data, "create_time", "event_time", "timestamp", default="") or ""))

    if dws_kind == "all-direct" or "direct" in event_type or "single" in event_type:
        channel = "direct"
        chat_title = f"单聊:{sender}" if sender else (cid or "单聊")
    else:
        channel = "group"
        raw_title = str(dig(data, "conversation_title", "chat_title", "group_title", "title", default="") or "").strip()
        chat_title = raw_title or store.lookup_chat_title(cid) or "(unknown)"

    if mid and store.seen_before(mid):
        return None

    from_me, mentions_me = compute_signals(aliases, sender, body)

    # Whitelist (direct / from_me / mentions_me) takes precedence over muted-group blacklist.
    if (
        channel == "group"
        and from_me == "false"
        and mentions_me == "false"
        and is_ignored(ignore_patterns, chat_title, cid)
    ):
        log(f"skip muted chat_title={chat_title} cid={cid}")
        if mid:
            store.mark_seen(mid)
        return None

    body, media_paths = enrich_text_with_media(body, mid, cid, store.state_dir, enabled=download_media)

    parts = [
        "[dws-im]",
        f"channel={channel}",
        f"chat_title={chat_title}",
        f"sender={sender or 'unknown'}",
        f"from_me={from_me}",
        f"mentions_me={mentions_me}",
        f"conversation_id={cid}" if cid else "",
        f"message_id={mid}" if mid else "",
        f"time={create_time}" if create_time else "",
    ]
    lines = [" ".join(p for p in parts if p), body if body else "(empty content)"]

    quoted_line = ""
    quoted = data.get("quoted_message")
    if not isinstance(quoted, dict) and isinstance(data.get("payload"), dict):
        quoted = data["payload"].get("quoted_message")
    if isinstance(quoted, dict):
        q_content = str(quoted.get("content") or quoted.get("text") or "").strip()
        if q_content:
            q_sender = str(quoted.get("sender") or quoted.get("sender_name") or "unknown").strip()
            quoted_line = f"[quoted {q_sender}]: {q_content[:200]}"
            lines.append(quoted_line)

    return {
        "mid": mid,
        "cid": cid,
        "channel": channel,
        "chat_title": chat_title,
        "sender": sender or "unknown",
        "from_me": from_me,
        "mentions_me": mentions_me,
        "time": create_time,
        "body": body if body else "(empty content)",
        "quoted": quoted_line,
        "media_paths": media_paths,
        "full_text": "\n".join(lines),
    }


def make_summary(chat_title: str, sender: str, body: str, batch_count: int = 1, limit: int = 120) -> str:
    clean_body = re.sub(r"\[图片:\s*[^\]\n]+\]", "[图片]", body or "")
    clean_body = re.sub(r"\[图片消息\]\(mediaId=[^)\s]+\)", "[图片]", clean_body)
    clean_body = " ".join(clean_body.split())
    if batch_count > 1:
        prefix = f"{chat_title} ({batch_count}条) · {sender}: "
    elif chat_title == f"单聊:{sender}":
        prefix = f"{chat_title}: "
    else:
        prefix = f"{chat_title} · {sender}: "
    text = f"{prefix}{clean_body}" if clean_body else prefix.rstrip(": ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


class EventBatcher:
    """Debounces normal group bursts while passing direct/from_me/mentions_me events immediately."""

    def __init__(self, dws_kind: str, store: StateStore, debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS) -> None:
        self.dws_kind = dws_kind
        self.store = store
        self.debounce_seconds = debounce_seconds
        self.state_lock = threading.Lock()
        self.stdout_lock = threading.Lock()
        self.buffers: dict[str, dict] = {}
        self.pending_mids: set[str] = set()

    def _emit_now(self, text: str, mids: list[str], tag: str, summary: str = "") -> None:
        payload: dict[str, str] = {"content": text}
        if summary:
            payload["summary"] = summary
        with self.stdout_lock:
            print(json.dumps(payload, ensure_ascii=False), flush=True)
        for mid in mids:
            if mid:
                self.store.mark_seen(mid)
        log(f"emitted kind={self.dws_kind} {tag} len={len(text)}")

    def _pop_buffer_locked(self, key: str) -> dict | None:
        buf = self.buffers.pop(key, None)
        if not buf:
            return None
        timer = buf.get("timer")
        if timer:
            timer.cancel()
        for it in buf["items"]:
            if it["mid"]:
                self.pending_mids.discard(it["mid"])
        return buf

    def _emit_buffer(self, buf: dict) -> None:
        items = buf["items"]
        if not items:
            return
        mids = [it["mid"] for it in items if it["mid"]]
        if len(items) == 1:
            it = items[0]
            summary = make_summary(it["chat_title"], it["sender"], it["body"])
            self._emit_now(it["full_text"], mids, f"message_id={it['mid'] or 'none'}", summary=summary)
            return

        last = items[-1]
        header_parts = [
            "[dws-im]",
            "channel=group",
            f"chat_title={buf['chat_title']}",
            f"sender=batch({len(items)}条)",
            "from_me=false",
            "mentions_me=false",
            f"conversation_id={buf['cid']}" if buf["cid"] else "",
            f"time={last['time']}" if last["time"] else "",
        ]
        lines = [" ".join(p for p in header_parts if p)]
        for it in items:
            raw_t = it["time"] or ""
            if "T" in raw_t:
                t = raw_t.split("T", 1)[1][:8]
            else:
                t = raw_t.split(" ")[-1] if raw_t else ""
            prefix = f"[{t}] " if t else ""
            q = f" {it['quoted']}" if it["quoted"] else ""
            lines.append(f"{prefix}{it['sender']}: {it['body']}{q}")
        summary = make_summary(buf["chat_title"], last["sender"], last["body"], batch_count=len(items))
        self._emit_now("\n".join(lines), mids, f"batch={len(items)} cid={buf['cid'] or 'none'}", summary=summary)

    def _flush_key(self, key: str) -> None:
        with self.state_lock:
            buf = self._pop_buffer_locked(key)
        if buf:
            self._emit_buffer(buf)

    def submit(self, ev: dict) -> None:
        mid = ev["mid"]
        high_prio = ev["channel"] == "direct" or ev["from_me"] == "true" or ev["mentions_me"] == "true"
        key = ev["cid"] or ev["chat_title"]

        if high_prio or self.debounce_seconds <= 0:
            with self.state_lock:
                if mid and mid in self.pending_mids:
                    return
                buf = self._pop_buffer_locked(key)
            if buf:
                self._emit_buffer(buf)
            summary = make_summary(ev["chat_title"], ev["sender"], ev["body"])
            self._emit_now(ev["full_text"], [mid] if mid else [], f"priority=high message_id={mid or 'none'}", summary=summary)
            return

        flush_buf = None
        with self.state_lock:
            if mid and mid in self.pending_mids:
                return
            if mid:
                self.pending_mids.add(mid)
            buf = self.buffers.get(key)
            if buf is None:
                buf = {
                    "cid": ev["cid"],
                    "chat_title": ev["chat_title"],
                    "items": [],
                    "timer": None,
                }
                self.buffers[key] = buf
            buf["items"].append(ev)
            if buf["timer"]:
                buf["timer"].cancel()
                buf["timer"] = None

            if len(buf["items"]) >= MAX_BATCH_SIZE:
                flush_buf = self._pop_buffer_locked(key)
            else:
                t = threading.Timer(self.debounce_seconds, self._flush_key, args=(key,))
                t.daemon = True
                buf["timer"] = t
                t.start()

        if flush_buf:
            self._emit_buffer(flush_buf)

    def flush_all(self) -> None:
        with self.state_lock:
            keys = list(self.buffers.keys())
            bufs = [self._pop_buffer_locked(k) for k in keys]
        for buf in bufs:
            if buf:
                self._emit_buffer(buf)


def terminate_child(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def reset_dws_bus_once(store: StateStore, reason: str) -> None:
    """Stop the shared dws personal bus at most once per cooldown window across all stream workers."""
    store.state_dir.mkdir(parents=True, exist_ok=True)
    with open(store.bus_reset_lock, "a+", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        now = time.time()
        try:
            last = float(store.bus_reset_ts_file.read_text(encoding="utf-8").strip() or "0")
        except (OSError, ValueError):
            last = 0.0
        if now - last < BUS_RESET_COOLDOWN:
            log(f"skip duplicate dws bus reset ({reason}); reset ran {now - last:.1f}s ago")
            return
        store.bus_reset_ts_file.write_text(f"{now:.3f}\n", encoding="utf-8")
        log(f"resetting dws personal bus ({reason}): dws event stop --all -y")
        try:
            res = subprocess.run(
                ["dws", "event", "stop", "--all", "-y"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if res.returncode != 0:
                log(f"dws event stop exited rc={res.returncode}: {(res.stderr or res.stdout).strip()}")
        except Exception as exc:
            log(f"dws event stop failed: {exc}")


def is_dws_bus_alive(consumer_pid: int | None = None) -> bool:
    """Return True if `dws event status` reports a running personal bus (and consumer_pid if given)."""
    try:
        res = subprocess.run(
            ["dws", "event", "status"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode != 0 or "Bus: running" not in res.stdout:
            return False
        if consumer_pid is not None and str(consumer_pid) not in res.stdout:
            return False
        return True
    except Exception:
        return False


def start_watchdog(
    proc: subprocess.Popen,
    stop_event: threading.Event,
    on_self_heal: Callable[..., None],
) -> threading.Thread:
    """Detect system sleep/wake jumps and dead/orphaned dws bus to request a listener restart."""

    def _loop() -> None:
        prev_wall = time.time()
        last_bus_check = time.monotonic()
        while not stop_event.wait(SLEEP_CHECK_INTERVAL):
            if proc.poll() is not None:
                return
            now_wall = time.time()
            wall_delta = now_wall - prev_wall
            prev_wall = now_wall
            if wall_delta > SLEEP_JUMP_THRESHOLD:
                on_self_heal(f"detected sleep/clock jump of {wall_delta:.1f}s", reset_bus=True)
                return

            now_mono = time.monotonic()
            if now_mono - last_bus_check >= BUS_HEALTH_INTERVAL:
                last_bus_check = now_mono
                if not is_dws_bus_alive(proc.pid):
                    on_self_heal("dws personal bus or consumer missing", reset_bus=False)
                    return

    t = threading.Thread(target=_loop, name="dws-watchdog", daemon=True)
    t.start()
    return t


def _parse_msg_ts(raw: str) -> float | None:
    s = (raw or "").strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace(" ", "T"))
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt.timestamp()
    except ValueError:
        return None


def start_recent_poller(
    dws_kind: str,
    stop_event: threading.Event,
    me_cache: MtimeCache,
    ignore_cache: MtimeCache,
    store: StateStore,
    batcher: EventBatcher,
    parse_lock: threading.Lock,
    download_media: bool = True,
) -> threading.Thread:
    """Fallback 20s poller for all-direct / all-group via +recent-conversations so dropped pushes aren't missed."""
    target_type = "direct" if dws_kind == "all-direct" else "group"
    cursor_ts = store.load_poll_cursor(dws_kind, time.time())
    floor_ts = cursor_ts

    def _loop() -> None:
        nonlocal cursor_ts
        while not stop_event.wait(RECENT_POLL_INTERVAL):
            try:
                start_str = datetime.fromtimestamp(int(cursor_ts)).astimezone().strftime("%Y-%m-%d %H:%M:%S")
                now_ts = time.time()
                try:
                    res = subprocess.run(
                        ["dws", "chat", "+recent-conversations", "--start", start_str, "-f", "json"],
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                    if res.returncode != 0 or not res.stdout.strip():
                        continue
                    payload = json.loads(res.stdout)
                except Exception:
                    continue

                if stop_event.is_set():
                    return
                convs = ((payload.get("data") or {}).get("conversations")) if isinstance(payload, dict) else None
                if not isinstance(convs, list):
                    continue

                # Overlap 30s so boundary-second messages are never skipped.
                cursor_ts = max(floor_ts, now_ts - 30.0)

                ignore_patterns = ignore_cache.get()
                for conv in convs:
                    if stop_event.is_set():
                        return
                    if not isinstance(conv, dict) or conv.get("type") != target_type:
                        continue
                    cid = str(conv.get("conversationId") or "").strip()
                    cname = str(conv.get("name") or "").strip()
                    if not cid:
                        continue
                    if target_type == "group" and is_ignored(ignore_patterns, cname, cid):
                        continue

                    try:
                        mres = subprocess.run(
                            ["dws", "chat", "+chat-messages", "--conversation-id", cid, "--no-reactions", "--format", "json"],
                            capture_output=True,
                            text=True,
                            timeout=10,
                            check=False,
                        )
                        if mres.returncode != 0 or not mres.stdout.strip():
                            continue
                        mpayload = json.loads(mres.stdout)
                    except Exception:
                        continue

                    msgs = mpayload.get("messages")
                    if not isinstance(msgs, list):
                        continue

                    for m in reversed(msgs):
                        if stop_event.is_set():
                            return
                        if not isinstance(m, dict):
                            continue
                        mid = str(m.get("messageId") or "").strip()
                        if not mid:
                            continue
                        ts_val = _parse_msg_ts(str(m.get("createTime") or ""))
                        if ts_val is not None and ts_val < floor_ts:
                            continue
                        synth = {
                            "message_id": mid,
                            "conversation_id": str(m.get("conversationId") or cid),
                            "conversation_title": cname or store.lookup_chat_title(cid) or "",
                            "sender": str(m.get("sender") or ""),
                            "sender_id": str(m.get("senderId") or ""),
                            "text": str(m.get("text") or ""),
                            "create_time": str(m.get("createTime") or ""),
                            "type": target_type,
                        }
                        with parse_lock:
                            if store.seen_before(mid):
                                continue
                            with batcher.state_lock:
                                if mid in batcher.pending_mids:
                                    continue
                            ev = parse_event(
                                synth,
                                dws_kind,
                                me_cache.get(),
                                ignore_patterns,
                                store,
                                download_media=download_media,
                            )
                            if ev is not None:
                                log(f"poll fallback caught {dws_kind} mid={mid} chat={cname or cid}")
                                batcher.submit(ev)
                store.save_poll_cursor(dws_kind, cursor_ts)
            except Exception as exc:
                log(f"{dws_kind} poller error: {exc}")

    t = threading.Thread(target=_loop, name=f"dws-{dws_kind}-poller", daemon=True)
    t.start()
    return t


def run_stream(
    raw_kind: str,
    config_dir: Path,
    state_dir: Path,
    debounce_seconds: float = DEFAULT_DEBOUNCE_SECONDS,
    download_media: bool = True,
) -> int:
    """Run the long-lived dws IM stream loop."""
    env_dl = (os.getenv("DWS_ADAPTER_DOWNLOAD_MEDIA") or os.getenv("BOBBER_DWS_DOWNLOAD_MEDIA", "")).strip().lower()
    if env_dl in {"0", "false", "no"}:
        download_media = False
    dws_kind = normalize_kind(raw_kind)
    store = StateStore(state_dir)
    store.ensure_ready()

    me_cache = MtimeCache(config_dir / "me.txt", loader=load_lines_config)
    ignore_cache = MtimeCache(config_dir / "muted-groups.json", loader=load_muted_groups)
    batcher = EventBatcher(dws_kind, store, debounce_seconds=debounce_seconds)

    log(f"starting dws event +listen-im --kind {dws_kind} -f ndjson (debounce={debounce_seconds}s)")
    proc = subprocess.Popen(
        ["dws", "event", "+listen-im", "--kind", dws_kind, "-f", "ndjson"],
        stdout=subprocess.PIPE,
        stderr=sys.stderr,
        text=True,
        bufsize=1,
        start_new_session=True,
    )

    stopping = False
    self_healed = False
    stop_event = threading.Event()
    parse_lock = threading.Lock()

    def trigger_self_heal(reason: str, *, reset_bus: bool) -> None:
        nonlocal stopping, self_healed
        if stopping:
            return
        stopping = True
        self_healed = True
        stop_event.set()
        log(f"self-heal triggered: {reason}")
        batcher.flush_all()
        terminate_child(proc)
        if reset_bus:
            reset_dws_bus_once(store, reason)

    def handle_signal(signum: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True
        stop_event.set()
        log(f"received signal {signum}, flushing batches and terminating dws child process group")
        batcher.flush_all()
        terminate_child(proc)
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)
    watchdog = start_watchdog(proc, stop_event, trigger_self_heal)
    poller = start_recent_poller(
        dws_kind,
        stop_event,
        me_cache,
        ignore_cache,
        store,
        batcher,
        parse_lock,
        download_media=download_media,
    )

    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if stopping:
                break
            line = raw_line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue

            with parse_lock:
                ev = parse_event(
                    data,
                    dws_kind,
                    me_cache.get(),
                    ignore_cache.get(),
                    store,
                    download_media=download_media,
                )
                if ev is not None:
                    batcher.submit(ev)
    finally:
        stop_event.set()
        terminate_child(proc)
        # Finish any bus reset and fallback poll before starting a new listener.
        watchdog.join()
        poller.join()
        batcher.flush_all()

    rc = proc.wait()
    if self_healed:
        log("listener stopped for recovery")
        return 1
    log(f"dws exited with code {rc}")
    if rc > 0 and not stopping:
        check_stream_auth(state_dir)
    return rc
