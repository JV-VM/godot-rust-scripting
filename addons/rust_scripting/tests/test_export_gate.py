"""Regression: failed Rust preparation must not invoke Godot or replace staged code."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ADDON = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ADDON/'rust'))
spec = importlib.util.spec_from_file_location('build_export', ADDON/'rust/build_export.py')
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)

class ExportGate(unittest.TestCase):
    def test_failed_stage_preserves_last_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            dest = Path(temp)/'library.so'
            dest.write_bytes(b'working')
            with self.assertRaises(FileNotFoundError):
                helper.stage_file(Path(temp)/'missing.so',dest)
            self.assertEqual(dest.read_bytes(),b'working')

    @unittest.skipIf(sys.platform == 'darwin', 'Tests unavailable iOS toolchain on non-Apple host')
    def test_failed_preparation_never_invokes_godot(self):
        with tempfile.TemporaryDirectory() as temp:
            project=Path(temp)
            (project/'addons').mkdir()
            (project/'addons/rust_scripting').symlink_to(ADDON, target_is_directory=True)
            (project/'export_presets.cfg').write_text('[preset.0]\nname="iOS"\nplatform="iOS"\n[preset.0.options]\n', encoding='utf-8')
            result=subprocess.run([sys.executable,str(ADDON/'tools/export_game.py'),'--godot',str(project/'must-not-run'),'--project',str(project),'--os','ios','--arch','arm64','--preset','iOS','--output',str(project/'game.ipa')],capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            self.assertIn('iOS builds require macOS',result.stderr)
            self.assertNotIn('must-not-run',result.stderr)
            self.assertFalse((project/'game.ipa').exists())

if __name__ == '__main__':
    unittest.main()
