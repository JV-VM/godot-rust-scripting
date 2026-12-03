"""Cargo success must not promote an export with parser-rejected scripts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
import build_export

class ExportSyntax(unittest.TestCase):
    def test_parser_rejection_blocks_before_staging_even_when_cargo_succeeds(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'invalid_scripts.json').write_text(json.dumps([{'path':'res://broken.rs','message':'syntax'}]), encoding='utf-8')
            previous=root/'export/android/arm64/release/libgodot_rust_scripting.so';previous.parent.mkdir(parents=True);previous.write_bytes(b'last working')
            with patch.object(build_export,'godot_executable',return_value='/pinned-editor'),patch.object(build_export,'prepare',return_value=root/'inventory.json'),patch.object(build_export,'cargo_with_network',return_value=0),patch.object(build_export.subprocess,'check_output',return_value='aarch64-linux-android\n'),patch.dict(build_export.os.environ,{'CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER':'test-linker'}),patch.object(build_export,'stage_file') as stage:
                with self.assertRaisesRegex(RuntimeError,'Invalid Rust script syntax'):build_export.build(root,'android','arm64',False)
                stage.assert_not_called()
            self.assertEqual(previous.read_bytes(),b'last working')
if __name__=='__main__':unittest.main()
