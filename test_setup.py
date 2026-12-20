"""The downloadable build must run without any account or prior workspace."""
from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

import connect
import core
import editor


class PublicSetup(unittest.TestCase):
    def test_a_cli_install_alone_cannot_enable_review(self):
        with patch.dict(os.environ, {"CUTROOM_ENABLE_CODEX": ""}):
            with patch.object(editor.shutil, "which", return_value="codex.exe"):
                self.assertIsNone(editor.cli())
                self.assertEqual(editor.login_state(), "missing")

    def test_first_launch_has_no_feeds_or_account_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(connect, "ROOT", root), patch.object(connect, "SHARED", root / "Exchange"):
                connect.initialize()
                self.assertEqual(connect.paths(), [root / "Exchange"])
                self.assertTrue((root / "Exchange" / "Inbox").is_dir())
                self.assertFalse((root / "watch.json").exists())
                self.assertEqual(list(root.rglob("*.token")), [])

    def test_incomplete_speech_install_leaves_visual_mode_available(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(core, "MODEL", Path(tmp)):
            (Path(tmp) / "model.bin").touch()
            with patch.object(core.importlib.util, "find_spec", return_value=object()):
                self.assertFalse(core.check()["english"])
                self.assertTrue(core.check()["scenes"])


if __name__ == "__main__":
    unittest.main()
