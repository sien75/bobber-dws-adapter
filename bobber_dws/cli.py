"""CLI entry point for bobber-dws."""

from __future__ import annotations

import argparse
from typing import Sequence

from . import __version__
from .config import resolve_dirs
from .minutes import run_minutes
from .notify import run_notify
from .stream import DEFAULT_DEBOUNCE_SECONDS, run_stream


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bobber-dws",
        description="Generic DingTalk (dws) adapter CLI for Bobber triggers and notifications.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    sub = parser.add_subparsers(dest="command", required=True)

    p_stream = sub.add_parser("stream", help="Run long-lived IM stream adapter for Bobber stream triggers")
    p_stream.add_argument(
        "--kind",
        choices=["group", "direct", "all-group", "all-direct"],
        default="group",
        help="IM stream kind (default: group)",
    )
    p_stream.add_argument("--debounce", type=float, default=DEFAULT_DEBOUNCE_SECONDS, help="Group burst debounce seconds")
    p_stream.add_argument(
        "--no-download-media",
        action="store_true",
        help="Disable automatic download of DingTalk image attachments",
    )
    p_stream.add_argument("--config-dir", default=None, help="Override config directory (default: $BOBBER_CONFIG_DIR or ./config)")
    p_stream.add_argument("--state-dir", default=None, help="Override state directory (default: $BOBBER_STATE_DIR or ./state)")

    p_minutes = sub.add_parser("minutes", help="Poll new DingTalk AI minutes since last cursor")
    p_minutes.add_argument("--limit", type=int, default=30, help="Max recent minutes items to inspect")
    p_minutes.add_argument("--config-dir", default=None, help="Override config directory")
    p_minutes.add_argument("--state-dir", default=None, help="Override state directory (default: $BOBBER_STATE_DIR or ./state)")

    p_notify = sub.add_parser("notify", help="Send a markdown notification via DingTalk webhook")
    p_notify.add_argument("--title", default="Bobber 通知", help="Message title")
    p_notify.add_argument("--text", default="", help="Message body (reads stdin if omitted)")
    p_notify.add_argument("--config-dir", default=None, help="Override config directory (default: $BOBBER_CONFIG_DIR or ./config)")
    p_notify.add_argument("--state-dir", default=None, help="Override state directory")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config_dir, state_dir = resolve_dirs(args.config_dir, args.state_dir)

    if args.command == "stream":
        return run_stream(
            args.kind,
            config_dir,
            state_dir,
            debounce_seconds=args.debounce,
            download_media=not args.no_download_media,
        )
    if args.command == "minutes":
        return run_minutes(state_dir, limit=args.limit)
    if args.command == "notify":
        return run_notify(config_dir, title=args.title, text=args.text)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
