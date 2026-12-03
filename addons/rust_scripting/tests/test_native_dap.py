import io,json,socket,sys,tempfile,threading,unittest
from unittest.mock import Mock
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from lldb_session import read_message,LldbSession,accept_adapter

class NativeDap(unittest.TestCase):
 def test_framing_rejects_duplicate_or_unbounded_content(self):
  value={'type':'event','event':'stopped','body':{'threadId':7}}
  data=json.dumps(value).encode();self.assertEqual(read_message(io.BytesIO(b'Content-Length: '+str(len(data)).encode()+b'\r\n\r\n'+data)),value)
  for data in [b'Content-Length: 999999999\r\n\r\n',b'Content-Length: 1\r\nContent-Length: 1\r\n\r\nx',b'Content-Length: 5\r\n\r\n{}']:
   with self.assertRaises((ValueError,EOFError)):read_message(io.BytesIO(data))
 def test_owned_tcp_rejects_wrong_token_without_consuming_first_dap_record(self):
  with socket.socket() as listener:
   listener.bind(('127.0.0.1',0));listener.listen(4);address=listener.getsockname();failures=[]
   body=json.dumps({'type':'event','event':'stopped'}).encode()
   def client():
    try:
     with socket.create_connection(address) as bad:bad.sendall(b'Auth-Token: wrong\r\n')
     with socket.create_connection(address) as good:
      good.sendall(b'Auth-Token: secret\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
    except BaseException as error:failures.append(error)
   thread=threading.Thread(target=client);thread.start()
   with accept_adapter(listener,'secret',timeout=3) as connection:
    with connection.makefile('rb') as stream:self.assertEqual(read_message(stream)['event'],'stopped')
   thread.join(timeout=3);self.assertFalse(thread.is_alive());self.assertEqual(failures,[])
 def test_closed_transport_does_not_prevent_owned_session_cleanup(self):
  s=LldbSession(Path('/tmp'),'godot');s.process=Mock();s.process.poll.return_value=0
  s.read_stream=Mock();s.write_stream=Mock();s.write_stream.close.side_effect=BrokenPipeError('closed adapter')
  s.stopped=True;s.variables['old']={};s.close()
  self.assertIsNone(s.process);self.assertIsNone(s.write_stream);self.assertFalse(s.stopped);self.assertEqual(s.variables,{})
 def test_stack_pages_retain_absolute_frame_ids_and_enforce_64_frame_bound(self):
  s=LldbSession(Path('/tmp'),'godot');s.stopped=True;s.epoch=2
  def command(op,args):
   self.assertEqual(op,'stackTrace');self.assertLessEqual(args['levels'],16)
   return {'stackFrames':[{'id':1000+i,'name':'frame','line':i} for i in range(args['startFrame'],args['startFrame']+args['levels'])]}
  s.command=Mock(side_effect=command)
  self.assertEqual(s.frame({'thread':3,'frame':63}),1063)
  page=s.request({'op':'stack','epoch':2,'thread':3,'start':56})
  self.assertEqual(page['stack'][0]['frame']['level'],'56');self.assertEqual(len(page['stack']),8)
  for start in [-1,64]:
   with self.assertRaises(ValueError):s.request({'op':'stack','epoch':2,'start':start})
 def test_reverse_response_order_is_retained(self):
  s=LldbSession(Path('/tmp'),'godot');s.consume({'type':'response','request_seq':8,'success':True,'body':{'ok':True}})
  self.assertEqual(s.response(8),{'ok':True})
 def test_stale_and_executable_watches_are_rejected_before_transport(self):
  s=LldbSession(Path('/tmp'),'godot');s.stopped=True;s.epoch=2
  for text in ['foo()','foo+1','*ptr','x;exit()','x[f()]']:
   with self.assertRaises(ValueError):s.request({'op':'watch','epoch':2,'expression':text})
  with self.assertRaisesRegex(ValueError,'Stale'):s.request({'op':'locals','epoch':1})
  with self.assertRaisesRegex(ValueError,'Unknown'):s.request({'op':'children','epoch':2,'name':'stale'})
 def test_locals_read_only_frame_local_scopes(self):
  s=LldbSession(Path('/tmp'),'godot');s.stopped=True;s.epoch=2;s.frame=Mock(return_value=5);seen=[]
  scopes=[{'name':'Local','variablesReference':1},{'name':'Static','variablesReference':2},
          {'name':'Global','variablesReference':3},{'name':'Registers','presentationHint':'registers','variablesReference':4},
          {'name':'Args','presentationHint':'arguments','variablesReference':6},{'name':'Local','expensive':True,'variablesReference':7}]
  def command(op,args):
   if op=='scopes':return {'scopes':scopes}
   seen.append(args['variablesReference']);return {'variables':[{'name':'v'+str(args['variablesReference']),'value':'1'}]}
  s.command=Mock(side_effect=command)
  self.assertEqual([row['name'] for row in s.request({'op':'locals','epoch':2})['variables']],['v1','v6'])
  self.assertEqual(seen,[1,6])
 def test_breakpoint_escape_is_rejected(self):
  with tempfile.TemporaryDirectory() as tmp:
   s=LldbSession(Path(tmp),'godot')
   with self.assertRaises(ValueError):s.breakpoint('res://../../other.rs',1)
if __name__=='__main__':unittest.main()
