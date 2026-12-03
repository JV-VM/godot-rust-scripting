import os
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from format_buffer import edition_for,format_text

class FormatTests(unittest.TestCase):
    def test_workspace_edition_and_package_override(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);crate=root/'member';(crate/'src').mkdir(parents=True)
            (root/'Cargo.toml').write_text('[workspace]\nmembers=["member"]\n[workspace.package]\nedition="2021"\n', encoding='utf-8')
            manifest=crate/'Cargo.toml';manifest.write_text('[package]\nname="member"\nedition.workspace=true\n', encoding='utf-8')
            self.assertEqual(edition_for(crate/'src/lib.rs',root),'2021')
            manifest.write_text('[package]\nname="member"\nedition="2018"\n', encoding='utf-8')
            self.assertEqual(edition_for(crate/'src/lib.rs',root),'2018')
    def test_stdin_does_not_load_child_modules(self):
        result=format_text('mod does_not_exist;\npub fn value()->i32{42}\n','rustfmt','2024')
        self.assertNotIn('error',result,result)
        self.assertIn('pub fn value() -> i32',result['text'])
    @unittest.skipIf(os.name=='nt','Unix executable fixture')
    def test_timeout_does_not_produce_a_text_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            executable=Path(folder)/'slow';executable.write_text('#!/usr/bin/env python3\nimport time\ntime.sleep(5)\n', encoding='utf-8');executable.chmod(0o755)
            result=format_text('fn main(){}',str(executable),'2024',timeout=.05)
            self.assertIn('timed out',result['error'])
            self.assertNotIn('text',result)

if __name__=='__main__':unittest.main()
