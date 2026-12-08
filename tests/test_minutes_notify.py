import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from bobber_dws.minutes import run_minutes
from bobber_dws.notify import run_notify


class TestMinutesAndNotify(unittest.TestCase):
    def test_minutes_incremental_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            fake_payload = json.dumps({"items": [{"taskUuid": "t1", "title": "Weekly Sync"}]})
            fake_res = subprocess.CompletedProcess(args=[], returncode=0, stdout=fake_payload, stderr="")

            with patch("subprocess.run", return_value=fake_res):
                buf1 = io.StringIO()
                with redirect_stdout(buf1):
                    rc1 = run_minutes(state_dir)
                self.assertEqual(rc1, 0)
                self.assertIn("id=t1 title=Weekly Sync", buf1.getvalue())

                # Second run with same item should be silent
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    rc2 = run_minutes(state_dir)
                self.assertEqual(rc2, 0)
                self.assertEqual(buf2.getvalue(), "")

    def test_notify_adds_keyword_and_calls_dws(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_dir = Path(tmp)
            (cfg_dir / "notify-bot.json").write_text(
                json.dumps({"webhook_token": "tok-123", "keyword": "Bobber"}),
                encoding="utf-8",
            )
            fake_res = subprocess.CompletedProcess(args=[], returncode=0, stdout='{"ok": true}', stderr="")

            with patch("subprocess.run", return_value=fake_res) as mock_run:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = run_notify(cfg_dir, title="Deploy Done", text="All green")
                self.assertEqual(rc, 0)
                out = json.loads(buf.getvalue().strip())
                self.assertTrue(out["ok"])
                self.assertEqual(out["title"], "[Bobber] Deploy Done")
                cmd = mock_run.call_args[0][0]
                self.assertIn("--webhook-token", cmd)
                self.assertIn("tok-123", cmd)


if __name__ == "__main__":
    unittest.main()
