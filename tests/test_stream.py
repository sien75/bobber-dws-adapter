import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bobber_dws.config import resolve_dirs
from bobber_dws.state import StateStore
from bobber_dws.stream import EventBatcher, normalize_kind, parse_event


class TestStream(unittest.TestCase):
    def test_normalize_kind(self) -> None:
        self.assertEqual(normalize_kind("group"), "all-group")
        self.assertEqual(normalize_kind("all-group"), "all-group")
        self.assertEqual(normalize_kind("direct"), "all-direct")
        self.assertEqual(normalize_kind("all-direct"), "all-direct")
        with self.assertRaises(ValueError):
            normalize_kind("agent-chat")

    def test_resolve_dirs_precedence(self) -> None:
        with patch.dict("os.environ", {"BOBBER_CONFIG_DIR": "/tmp/env-cfg", "BOBBER_STATE_DIR": "/tmp/env-st"}):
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

    def test_batcher_emits_bobber_envelope(self) -> None:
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


if __name__ == "__main__":
    unittest.main()
