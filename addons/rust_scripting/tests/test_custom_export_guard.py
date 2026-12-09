"""The optional editor cannot silently export against unmatched stock templates."""
import importlib.util,sys,unittest,tempfile,subprocess,os,json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
import build_export
class CustomExportGuard(unittest.TestCase):
 def test_custom_editor_is_rejected_before_discovery_build_or_stage(self):
  with patch.object(build_export,'godot_executable',return_value='/editor'),patch.object(build_export.subprocess,'check_output',side_effect=['4.7.2.stable.rust_contracts_v1\n','4.7.2.stable.rust_contracts_v2\n']),patch.object(build_export,'prepare') as prepare,patch.object(build_export,'cargo_with_network') as cargo,patch.object(build_export,'stage_file') as stage:
   for check in [False,True]:
    with self.assertRaisesRegex(RuntimeError,'matching export templates'):build_export.build(Path('/unused'), 'linux','x86_64',False,check)
   prepare.assert_not_called();cargo.assert_not_called();stage.assert_not_called()
 def test_wrapper_passes_selected_editor_to_helper(self):
  with tempfile.TemporaryDirectory() as temporary:
   project=Path(temporary);helper=project/'addons/rust_scripting/rust/build_export.py';helper.parent.mkdir(parents=True)
   helper.write_text('import os,pathlib,sys;pathlib.Path(__file__).parents[3].joinpath("selected.json").write_text(os.environ["GODOT_BIN"]);sys.exit(1)', encoding='utf-8')
   (project/'export_presets.cfg').write_text('[preset.0]\nname="Linux"\nplatform="Linux"\n[preset.0.options]\nbinary_format/architecture="x86_64"\n', encoding='utf-8')
   wrapper=Path(__file__).resolve().parents[1]/'tools/export_game.py'
   result=subprocess.run([sys.executable,str(wrapper),'--godot','/selected-editor','--project',str(project),'--os','linux','--arch','x86_64','--preset','Linux','--output',str(project/'game.x86_64')],env={**os.environ,'GODOT_BIN':'/unrelated-editor'},capture_output=True,text=True)
   self.assertNotEqual(result.returncode,0)
   self.assertEqual((project/'selected.json').read_text(encoding='utf-8'),'/selected-editor')
   self.assertFalse((project/'game.x86_64').exists())
if __name__=='__main__':unittest.main()
