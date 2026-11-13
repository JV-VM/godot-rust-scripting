import io,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from lldb_session import read_message,LldbSession

class NativeDap(unittest.TestCase):
 def test_framing_rejects_duplicate_or_unbounded_content(self):
  value={'type':'event','event':'stopped','body':{'threadId':7}}
  data=json.dumps(value).encode();self.assertEqual(read_message(io.BytesIO(b'Content-Length: '+str(len(data)).encode()+b'\r\n\r\n'+data)),value)
  for data in [b'Content-Length: 999999999\r\n\r\n',b'Content-Length: 1\r\nContent-Length: 1\r\n\r\nx',b'Content-Length: 5\r\n\r\n{}']:
   with self.assertRaises((ValueError,EOFError)):read_message(io.BytesIO(data))
 def test_reverse_response_order_is_retained(self):
  s=LldbSession(Path('/tmp'),'godot');s.consume({'type':'response','request_seq':8,'success':True,'body':{'ok':True}})
  self.assertEqual(s.response(8),{'ok':True})
 def test_stale_and_executable_watches_are_rejected_before_transport(self):
  s=LldbSession(Path('/tmp'),'godot');s.stopped=True;s.epoch=2
  for text in ['foo()','foo+1','*ptr','x;exit()','x[f()]']:
   with self.assertRaises(ValueError):s.request({'op':'watch','epoch':2,'expression':text})
  with self.assertRaisesRegex(ValueError,'Stale'):s.request({'op':'locals','epoch':1})
  with self.assertRaisesRegex(ValueError,'Unknown'):s.request({'op':'children','epoch':2,'name':'stale'})
 def test_breakpoint_escape_is_rejected(self):
  with tempfile.TemporaryDirectory() as tmp:
   s=LldbSession(Path(tmp),'godot')
   with self.assertRaises(ValueError):s.breakpoint('res://../../other.rs',1)
if __name__=='__main__':unittest.main()
