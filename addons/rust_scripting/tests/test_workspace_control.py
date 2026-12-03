import json,os,sys,tempfile,threading,time,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
import workspace_control as control
class WorkerControl(unittest.TestCase):
 def test_cancel_before_launch_and_owner_change_are_checked(self):
  with tempfile.TemporaryDirectory() as folder:
   flag=Path(folder)/'cancel';env={'RUST_WORKSPACE_CANCEL_FILE':str(flag),'RUST_WORKSPACE_OWNER_PID':str(os.getpid()),'RUST_WORKSPACE_OWNER_BIRTH':control.birth(os.getpid())}
   with patch.dict(os.environ,env):
    control.check();flag.touch()
    with self.assertRaises(control.Cancelled):control.check()
    flag.unlink();os.environ['RUST_WORKSPACE_OWNER_BIRTH']='foreign'
    with self.assertRaises(control.Cancelled):control.check()
 @unittest.skipUnless(os.name=='posix' and Path('/proc').exists(),'Linux process-group evidence')
 def test_cancellation_joins_owned_child_and_descendant(self):
  with tempfile.TemporaryDirectory() as folder:
   root=Path(folder);flag=root/'cancel';pids=root/'pids.json';env={'RUST_WORKSPACE_CANCEL_FILE':str(flag),'RUST_WORKSPACE_OWNER_PID':str(os.getpid()),'RUST_WORKSPACE_OWNER_BIRTH':control.birth(os.getpid())}
   code='import subprocess,sys,os,time,json;from pathlib import Path;p=subprocess.Popen([sys.executable,"-c","import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)"]);Path(sys.argv[1]).write_text(json.dumps([os.getpid(),p.pid]));time.sleep(30)'
   def cancel():
    for _ in range(100):
     if pids.exists():flag.touch();return
     time.sleep(.01)
   thread=threading.Thread(target=cancel);thread.start()
   with patch.dict(os.environ,env):
    with self.assertRaises(control.Cancelled):control.run([sys.executable,'-c',code,str(pids)],timeout=5)
   thread.join();ids=json.loads(pids.read_text(encoding='utf-8'))
   for pid in ids:
    stat=Path(f'/proc/{pid}/stat')
    # SIGKILL delivery is asynchronous: a loaded host can still report the
    # descendant as running for a moment. Wait (bounded) for it to die.
    state=None
    for _ in range(200):
     try:
      state=stat.read_text(encoding='utf-8').split(') ',1)[1][0]
     except FileNotFoundError:
      state=None;break
     if state=='Z':break
     time.sleep(.01)
    self.assertIn(state,(None,'Z'))
if __name__=='__main__':unittest.main()
