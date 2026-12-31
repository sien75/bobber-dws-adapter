import unittest
from pathlib import Path
from unittest.mock import call, patch

from dws_adapter.cli import build_parser, main
from dws_adapter.config import resolve_dirs


class TestCli(unittest.TestCase):
    def test_cli_name_and_config_precedence(self):
        self.assertEqual(build_parser().prog, "dws-adapter")
        env = {
            "DWS_ADAPTER_CONFIG_DIR": "new-config",
            "DWS_ADAPTER_STATE_DIR": "new-state",
            "BOBBER_CONFIG_DIR": "legacy-config",
            "BOBBER_STATE_DIR": "legacy-state",
        }
        with patch.dict("os.environ", env, clear=True):
            self.assertEqual(resolve_dirs(), (Path("new-config"), Path("new-state")))
            self.assertEqual(resolve_dirs("cfg", "st"), (Path("cfg"), Path("st")))
        with patch.dict("os.environ", {}, clear=True):
            self.assertEqual(resolve_dirs(), (Path.cwd() / "config", Path.cwd() / "state"))

    @patch("dws_adapter.cli.run_minutes", return_value=0)
    def test_minutes_paths(self, run):
        self.assertEqual(main(["minutes", "--config-dir", "cfg", "--state-dir", "st"]), 0)
        run.assert_called_once_with(Path("st"), limit=30)

    @patch("dws_adapter.cli.time.sleep")
    @patch("dws_adapter.cli.run_stream", return_value=5)
    def test_external_supervision(self, run, sleep):
        self.assertEqual(main(["stream", "--external-supervisor", "--kind", "direct"]), 5)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], "direct")
        sleep.assert_not_called()

    @patch("dws_adapter.cli.time.monotonic", side_effect=[0, 0, 1, 1, 3, 63, 64])
    @patch("dws_adapter.cli.time.sleep")
    @patch("dws_adapter.cli.run_stream", side_effect=[5, 0, -15, SystemExit(0)])
    def test_standalone_restarts_on_disconnect_and_stops_on_signal(self, run, sleep, _clock):
        with self.assertRaises(SystemExit) as stopped:
            main(["stream", "--kind", "group"])
        self.assertEqual(stopped.exception.code, 0)
        self.assertEqual(run.call_count, 4)
        self.assertEqual(sleep.call_args_list, [call(1), call(2), call(1)])
