import unittest
from pathlib import Path

from tokenoia.paths import claude_probe_dir, config_dir, config_path, db_path, runtime_dir, state_dir, state_json_path


class PathsTest(unittest.TestCase):
    def test_xdg_and_fallbacks(self):
        env = {"HOME": "/home/u", "XDG_STATE_HOME": "/s"}
        run = {**env, "XDG_RUNTIME_DIR": "/run/user/1000"}
        self.assertEqual(state_dir(env), Path("/s/tokenoia"))
        self.assertEqual(config_path(env), Path("/home/u/.config/tokenoia/config.toml"))
        self.assertEqual(db_path(env), Path("/s/tokenoia/tokenoia.db"))
        self.assertEqual(runtime_dir(env), Path("/s/tokenoia/run"))
        self.assertEqual(state_json_path(run), Path("/run/user/1000/tokenoia/state.json"))
        self.assertEqual(claude_probe_dir(env), Path("/s/tokenoia/claude-probe"))

    def test_xdg_values_must_be_absolute(self):
        # The XDG Base Directory spec treats an empty or relative value as unset.
        env = {"HOME": "/home/u", "XDG_CONFIG_HOME": "", "XDG_STATE_HOME": "state", "XDG_RUNTIME_DIR": "run"}
        self.assertEqual(config_dir(env), Path("/home/u/.config/tokenoia"))
        self.assertEqual(state_dir(env), Path("/home/u/.local/state/tokenoia"))
        self.assertEqual(state_json_path(env), Path("/home/u/.local/state/tokenoia/run/state.json"))
        self.assertEqual(config_dir({"XDG_CONFIG_HOME": "/c"}), Path("/c/tokenoia"))
