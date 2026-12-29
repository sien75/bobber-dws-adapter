from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bobber_dws.auth import check_stream_auth
from bobber_dws.stream import run_stream


class TestStreamAuth(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        runner = patch("bobber_dws.auth.subprocess.run")
        self.run_cmd = runner.start()
        self.addCleanup(runner.stop)
        self.run_cmd.return_value = subprocess.CompletedProcess(
            [], 0, json.dumps({"authenticated": True, "account": "private-value"}), ""
        )

    @patch("bobber_dws.stream.signal.signal")
    @patch("bobber_dws.stream.start_recent_poller")
    @patch("bobber_dws.stream.start_watchdog")
    @patch("bobber_dws.stream.subprocess.Popen")
    def test_failed_listener_repairs_before_returning_to_bobber(self, popen, *_mocks):
        proc = popen.return_value
        proc.stdout = []
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            for code in (0, -15, 5):
                proc.poll.return_value = proc.wait.return_value = code
                self.assertEqual(run_stream("direct", self.root, self.root), code)
                self.assertEqual(self.run_cmd.call_count, int(code == 5))
        self.run_cmd.assert_called_once_with(
            ["dws", "auth", "status", "--format", "json"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(out.getvalue(), "")
        self.assertNotIn("private-value", err.getvalue())
        self.assertIn("authentication confirmed", err.getvalue())

    def test_concurrent_listeners_share_check_only_within_instance(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(check_stream_auth, [self.root, self.root]))
        self.assertEqual(self.run_cmd.call_count, 1)
        other = self.root / "other"
        other.mkdir()
        check_stream_auth(other)
        self.assertEqual(self.run_cmd.call_count, 2)

    @patch("bobber_dws.auth._notify_login")
    def test_login_notice_is_throttled_and_resets_after_recovery(self, notify):
        ok = self.run_cmd.return_value
        failed = subprocess.CompletedProcess([], 5, "", '{"error":{"hint":"run dws auth login"}}')
        self.run_cmd.side_effect = [failed, failed, ok, failed]
        for expected in (1, 1, 1, 2):
            (self.root / "auth-check.ts").unlink(missing_ok=True)
            check_stream_auth(self.root)
            self.assertEqual(notify.call_count, expected)

    @patch("bobber_dws.auth._notify_login")
    def test_transient_failures_do_not_prompt_or_disclose_output(self, notify):
        self.run_cmd.side_effect = [
            subprocess.TimeoutExpired("dws", 10),
            subprocess.CompletedProcess([], 1, "private-value", ""),
            subprocess.CompletedProcess([], 0, '{"authenticated":false,"reason":"network"}', ""),
        ]
        err = io.StringIO()
        with redirect_stderr(err):
            for _ in range(3):
                (self.root / "auth-check.ts").unlink(missing_ok=True)
                check_stream_auth(self.root)
        notify.assert_not_called()
        self.assertNotIn("private-value", err.getvalue())
