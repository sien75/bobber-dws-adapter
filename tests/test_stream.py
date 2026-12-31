from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dws_adapter.config import resolve_dirs
from dws_adapter.state import StateStore
from dws_adapter.stream import EventBatcher, make_summary, normalize_kind, parse_event


class TestStream(unittest.TestCase):
    def test_normalize_kind(self) -> None:
        self.assertEqual(normalize_kind("group"), "all-group")
        self.assertEqual(normalize_kind("all-group"), "all-group")
        self.assertEqual(normalize_kind("direct"), "all-direct")
        self.assertEqual(normalize_kind("all-direct"), "all-direct")
        with self.assertRaises(ValueError):
            normalize_kind("agent-chat")

    def test_resolve_dirs_precedence(self) -> None:
        with patch.dict("os.environ", {"BOBBER_CONFIG_DIR": "/tmp/env-cfg", "BOBBER_STATE_DIR": "/tmp/env-st"}, clear=True):
            cfg, st = resolve_dirs("/tmp/cli-cfg", None)
            self.assertEqual(cfg, Path("/tmp/cli-cfg"))
            self.assertEqual(st, Path("/tmp/env-st"))

    def test_parse_event_muted_and_whitelist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp))
            store.ensure_ready()

            # Normal message in muted group -> skipped and marked seen
            muted_ev = {
                "message_id": "m1",
                "conversation_id": "cid-1",
                "conversation_title": "Noisy Alerts",
                "sender": "Alice",
                "content": "hello",
                "type": "group",
            }
            self.assertIsNone(parse_event(muted_ev, "all-group", ["Bob"], ["Noisy Alerts"], store))
            self.assertTrue(store.seen_before("m1"))

            # @me in muted group -> passes whitelist
            mention_ev = {
                "message_id": "m2",
                "conversation_id": "cid-1",
                "conversation_title": "Noisy Alerts",
                "sender": "Alice",
                "content": "@Bob please check",
                "type": "group",
            }
            parsed = parse_event(mention_ev, "all-group", ["Bob"], ["Noisy Alerts"], store)
            self.assertIsNotNone(parsed)
            assert parsed is not None
            self.assertEqual(parsed["mentions_me"], "true")
            self.assertIn("channel=group", parsed["full_text"])

    def test_batcher_emits_json_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp))
            store.ensure_ready()
            batcher = EventBatcher("all-direct", store, debounce_seconds=5.0)
            ev = {
                "mid": "m3",
                "cid": "cid-d",
                "channel": "direct",
                "chat_title": "单聊:Alice",
                "sender": "Alice",
                "from_me": "false",
                "mentions_me": "false",
                "time": "2026-12-08T10:00:00+08:00",
                "body": "ping",
                "quoted": "",
                "full_text": "[dws-im] channel=direct\nping",
            }
            buf = io.StringIO()
            with redirect_stdout(buf):
                batcher.submit(ev)
            out = json.loads(buf.getvalue().strip())
            self.assertEqual(out["content"], "[dws-im] channel=direct\nping")
            self.assertIn("单聊:Alice", out["summary"])
            self.assertTrue(store.seen_before("m3"))

    def test_image_download_cache_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp))
            store.ensure_ready()
            ev = {
                "message_id": "msg-img-1",
                "conversation_id": "cid-img-1",
                "sender": "Alice",
                "content": "[图片消息](mediaId=$media123) 注意：如需下载使用dws chat message download-media命令下载",
                "type": "direct",
            }

            calls: list[list[str]] = []

            def fake_run(cmd: list[str], cwd: str | None = None, **_kwargs):
                calls.append(cmd)
                assert cwd is not None
                out_file = Path(cwd) / "sample.png"
                out_file.write_bytes(b"PNG")

                class Res:
                    returncode = 0
                    stdout = json.dumps({"outputPath": "sample.png"})
                    stderr = ""

                return Res()

            with patch("dws_adapter.media.subprocess.run", side_effect=fake_run):
                parsed = parse_event(ev, "all-direct", ["Bob"], [], store)
                self.assertIsNotNone(parsed)
                assert parsed is not None
                self.assertEqual(len(calls), 1)
                self.assertEqual(
                    calls[0][:7],
                    ["dws", "chat", "+messages-resource-download", "--type", "mediaId", "--resource-id", "$media123"],
                )
                self.assertIn("--message-id", calls[0])
                self.assertIn("msg-img-1", calls[0])
                self.assertIn("--open-conversation-id", calls[0])
                self.assertIn("cid-img-1", calls[0])
                self.assertEqual(len(parsed["media_paths"]), 1)
                local_path = parsed["media_paths"][0]
                self.assertTrue(Path(local_path).is_file())
                self.assertEqual(parsed["body"], f"[图片: {local_path}]")
                self.assertNotIn("如需下载", parsed["body"])

                # Second message with same mediaId hits cache without calling dws again.
                ev2 = dict(ev, message_id="msg-img-2")
                parsed2 = parse_event(ev2, "all-direct", ["Bob"], [], store)
                self.assertIsNotNone(parsed2)
                assert parsed2 is not None
                self.assertEqual(len(calls), 1)
                self.assertEqual(parsed2["body"], f"[图片: {local_path}]")

            # Muted group never triggers image download.
            muted_img = {
                "message_id": "msg-img-muted",
                "conversation_id": "cid-muted",
                "conversation_title": "Noisy Alerts",
                "sender": "Alice",
                "content": "[图片消息](mediaId=$mediaMuted)",
                "type": "group",
            }
            with patch("dws_adapter.media.subprocess.run") as mock_run:
                self.assertIsNone(parse_event(muted_img, "all-group", ["Bob"], ["Noisy Alerts"], store))
                mock_run.assert_not_called()

            # Failed download keeps original marker gracefully.
            fail_img = {
                "message_id": "msg-img-fail",
                "conversation_id": "cid-fail",
                "sender": "Alice",
                "content": "[图片消息](mediaId=$mediaFail)",
                "type": "direct",
            }

            class FailRes:
                returncode = 1
                stdout = ""
                stderr = "network error"

            with patch("dws_adapter.media.subprocess.run", return_value=FailRes()):
                parsed_fail = parse_event(fail_img, "all-direct", ["Bob"], [], store)
                self.assertIsNotNone(parsed_fail)
                assert parsed_fail is not None
                self.assertEqual(parsed_fail["media_paths"], [])
                self.assertEqual(parsed_fail["body"], "[图片消息](mediaId=$mediaFail)")

    def test_make_summary_shortens_image_marker(self) -> None:
        summary = make_summary("单聊:Alice", "Alice", "看下这个 [图片: /tmp/media/2026-12-10/abc/pic.png]")
        self.assertEqual(summary, "单聊:Alice: 看下这个 [图片]")


if __name__ == "__main__":
    unittest.main()
