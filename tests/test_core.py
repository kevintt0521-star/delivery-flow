import os
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from delivery_flow.core import child_env, freeze, need, verify


class Core(unittest.TestCase):
    def test_config(self):
        config = tomllib.loads(Path("workflow.example.toml").read_text())
        self.assertFalse(config["release"]["production_enabled"])
        cfg = yaml.safe_load(Path("compose.yaml").read_text())["services"]["mysql"]
        self.assertEqual(cfg["environment"]["MYSQL_PASSWORD"], "${FLOW_DB_PASSWORD:?required}")
        with patch.dict(os.environ, {"FLOW_DB_PASSWORD": "", "FLOW_RELEASE_TOKEN": "secret"}):
            with self.assertRaisesRegex(ValueError, "FLOW_DB_PASSWORD"):
                need("FLOW_DB_PASSWORD")
            for worker in [True, False]:
                out = subprocess.check_output(["env"], env=child_env(worker))
                self.assertNotIn(b"FLOW_", out)

    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a"
            p.write_text("ok")
            ref = freeze(Path(tmp) / "snap", 1, [p])
            verify(ref, 1)
            with self.assertRaises(ValueError):
                verify(ref, 2)
            with self.assertRaises(ValueError):
                verify({}, 1)
            p.write_text("bad")
            with self.assertRaises(ValueError):
                verify(ref, 1)
            p.unlink()
            with self.assertRaises(OSError):
                verify(ref, 1)
