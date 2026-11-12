import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_debugger import parse, Session

class NativeDebugger(unittest.TestCase):
    def test_mi_nested_lists_repeated_keys_and_escapes(self):
        value=parse('23^done,stack=[frame={level="0",func="a\\nname"},frame={level="1",func="b"}]')
        self.assertEqual(value['token'],23)
        self.assertEqual(value['stack'][0]['frame']['func'],'a\nname')
        self.assertEqual(len(value['stack']),2)
        self.assertEqual(parse(r'1^done,path="caf\303\251.rs"')['path'],'café.rs')
    def test_pending_breakpoint_and_stop(self):
        value=parse('*stopped,reason="breakpoint-hit",thread-id="7",frame={fullname="/tmp/my file.rs",line="9"}')
        self.assertEqual(value['thread-id'],'7');self.assertEqual(value['frame']['line'],'9')
    def test_read_only_watch_and_stale_handles(self):
        session=Session(Path('/tmp'),'godot','gdb');session.stopped=True;session.epoch=2
        for expression in ['x()','x + 1','x; panic!()','*ptr','x[foo()]']:
            with self.assertRaises(ValueError):session.request({'op':'watch','expression':expression,'epoch':2})
        with self.assertRaisesRegex(ValueError,'Stale'):session.request({'op':'locals','epoch':1})
        with self.assertRaisesRegex(ValueError,'Unknown'):session.request({'op':'children','name':'stale','epoch':2})
    def test_no_external_project_breakpoints(self):
        session=Session(Path('/tmp/project'),'godot','gdb')
        with self.assertRaises(ValueError):session.breakpoint('/etc/passwd',1)
        with self.assertRaises(ValueError):session.breakpoint('res://../../etc/passwd',1)
        with self.assertRaises(ValueError):session.breakpoint('res://file.rs',-1)

if __name__=='__main__':unittest.main()
