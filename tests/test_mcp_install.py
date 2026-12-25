import json
import tempfile
import unittest
from pathlib import Path
from examples.mcp_install import install

class InstallTest(unittest.TestCase):
    def test_ok_backup_and_idempotence(self):
        with tempfile.TemporaryDirectory() as d:
            config=Path(d)/"mcp_config.json"
            cfg={"other":3,"mcpServers":{"existing":{"args":["x"],"disabled":True}}}
            config.write_text(json.dumps(cfg))
            backup=install(config)
            self.assertEqual(json.loads(backup.read_text()),cfg)
            self.assertEqual(backup.stat().st_mode&0o777,0o600)
            updated=json.loads(config.read_text())
            added=updated["mcpServers"].pop("smater-rplm")
            self.assertEqual(added["args"],["mcp"])
            self.assertEqual(updated,cfg)
            self.assertIsNone(install(config))

    def test_unknown_server_or_malformed_config_never_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            config=Path(d)/"config.json"
            for content in ['{broken','{"mcpServers":{"smater-rplm":{"command":"/other"}}}']:
                config.write_text(content)
                with self.assertRaises(ValueError):
                    install(config)
                self.assertEqual(config.read_text(),content)
