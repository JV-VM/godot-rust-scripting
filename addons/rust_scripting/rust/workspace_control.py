"""Cancellation and process ownership for the isolated workspace worker only."""
from __future__ import annotations
import os,signal,subprocess,tempfile,time
from pathlib import Path
class Cancelled(RuntimeError):pass

def birth(pid):
 if os.name=='nt':
  import ctypes
  from ctypes import wintypes
  kernel=ctypes.WinDLL('kernel32',use_last_error=True)
  kernel.OpenProcess.restype=wintypes.HANDLE
  kernel.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
  kernel.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)]
  kernel.GetProcessTimes.argtypes=[wintypes.HANDLE]+[ctypes.POINTER(wintypes.FILETIME)]*4
  kernel.CloseHandle.argtypes=[wintypes.HANDLE]
  handle=kernel.OpenProcess(0x1000,False,pid)
  if not handle:return None
  try:
   created=wintypes.FILETIME();exited=wintypes.FILETIME();system=wintypes.FILETIME();user=wintypes.FILETIME();code=wintypes.DWORD()
   if not kernel.GetExitCodeProcess(handle,ctypes.byref(code)) or code.value!=259:return None
   if not kernel.GetProcessTimes(handle,ctypes.byref(created),ctypes.byref(exited),ctypes.byref(system),ctypes.byref(user)):return None
   return str((created.dwHighDateTime<<32)|created.dwLowDateTime)
  finally:kernel.CloseHandle(handle)
 if os.name=='posix'  and Path('/proc').is_dir():
  try:
   fields=Path(f'/proc/{pid}/stat').read_text(encoding='utf-8').rsplit(')',1)[1].split()
   return None if fields[0]=='Z' else fields[19]
  except (OSError,IndexError):return None
 try:os.kill(pid,0);return str(pid)
 except OSError:return None

def check():
 flag=os.environ.get('RUST_WORKSPACE_CANCEL_FILE')
 if not flag:return
 if time.monotonic()>float(os.environ.get('RUST_WORKSPACE_DEADLINE','inf')):raise RuntimeError('Workspace preparation exceeded its 120-second deadline')
 owner=int(os.environ['RUST_WORKSPACE_OWNER_PID']);stamp=os.environ['RUST_WORKSPACE_OWNER_BIRTH']
 if Path(flag).exists() or birth(owner)!=stamp:raise Cancelled('Workspace preparation cancelled or editor closed')

def stop(process):
 if os.name=='nt':
  if process.poll() is None:
   subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=5)
   process.wait(timeout=3)
  return
 # The leader may exit before its descendants. Retire the whole process group,
 # including children that ignore TERM, rather than using leader.poll as proof.
 try:os.killpg(process.pid,signal.SIGTERM)
 except ProcessLookupError:return
 deadline=time.monotonic()+.3
 while time.monotonic()<deadline:
  process.poll()
  try:os.killpg(process.pid,0)
  except ProcessLookupError:break
  time.sleep(.01)
 try:os.killpg(process.pid,signal.SIGKILL)
 except ProcessLookupError:pass
 process.wait(timeout=3)

def run(args,*,capture_output=True,text=True,timeout=45,**kwargs):
 if not os.environ.get('RUST_WORKSPACE_CANCEL_FILE'):return subprocess.run(args,capture_output=capture_output,text=text,timeout=timeout,**kwargs)
 check();started=time.monotonic()
 with tempfile.TemporaryFile() as output,tempfile.TemporaryFile() as errors:
  process=subprocess.Popen(args,stdout=output,stderr=errors,start_new_session=os.name!='nt',creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name=='nt' else 0,**kwargs)
  try:
   while process.poll() is None:
    check()
    if time.monotonic()-started>timeout:raise subprocess.TimeoutExpired(args,timeout)
    if output.tell()+errors.tell()>4*1024*1024:raise RuntimeError('Native staging log exceeds budget')
    time.sleep(.02)
   check();output.seek(0);errors.seek(0);out=output.read();err=errors.read()
   return subprocess.CompletedProcess(args,process.returncode,out.decode(errors='replace') if text else out,err.decode(errors='replace') if text else err)
  finally:stop(process)
