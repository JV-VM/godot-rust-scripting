"""Owned LLDB DAP transport. Only launch/step/structural variable reads are exposed."""
from __future__ import annotations
import json
import hmac
import hashlib
import secrets
import socket
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import threading
import time

MAX_MESSAGE=1024*1024


def local_scope(scope):
    if scope.get('expensive'):return False
    hint=scope.get('presentationHint')
    if hint:return hint in ('locals','arguments')
    return str(scope.get('name','')).strip().lower() in ('local','locals','arguments')
WATCH=re.compile(r'[A-Za-z_]\w*(?:::\w+)*(?:(?:\.\w+)|(?:\[\d+\]))*\Z')


def read_message(stream):
    headers={};size=0
    while True:
        line=stream.readline(4097);size+=len(line)
        if not line:raise EOFError('DAP stream closed')
        if size>8192 or len(line)>4096:raise ValueError('DAP headers exceed bound')
        if line in (b'\r\n',b'\n'):break
        key,sep,value=line.partition(b':')
        if not sep:raise ValueError('Invalid DAP header')
        key=key.strip().lower()
        if key in headers:raise ValueError('Duplicate DAP header')
        headers[key]=value.strip()
    length=int(headers.get(b'content-length',b'0'))
    if not 0<length<=MAX_MESSAGE:raise ValueError('DAP content length exceeds bound')
    body=bytearray()
    while len(body)<length:
        part=stream.read(length-len(body))
        if not part:raise EOFError('Truncated DAP message')
        body.extend(part)
    value=json.loads(body)
    if not isinstance(value,dict):raise ValueError('DAP record must be an object')
    return value


def accept_adapter(listener,token,timeout=15):
    """CodeLLDB --connect authenticates before the first DAP message."""
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        listener.settimeout(max(.01,deadline-time.monotonic()))
        connection,_=listener.accept();connection.settimeout(min(1,max(.01,deadline-time.monotonic())))
        try:
            header=bytearray()
            while len(header)<128 and not header.endswith(b'\n'):
                byte=connection.recv(1)
                if not byte:break
                header.extend(byte)
            if hmac.compare_digest(bytes(header),b'Auth-Token: '+token.encode()+b'\r\n'):
                connection.settimeout(None);connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1);return connection
        except (OSError,TimeoutError):pass
        connection.close()
    raise TimeoutError('Authenticated debugger adapter did not connect')


def symbol_search_paths(project):
    root=project/'addons/rust_scripting/rust';library=root/'staged/debug/godot_rust_scripting.dll'
    if not library.is_file():return []
    with library.open('rb') as file:key=hashlib.file_digest(file,'sha256').hexdigest()
    folder=library.parent/'.versions/symbols'/key;receipt=folder/'symbols.json'
    if not receipt.is_file():return []
    value=json.loads(receipt.read_text(encoding='utf-8'));name=value.get('pdb','')
    if value.get('schema')!=1 or value.get('library_sha256')!=key or Path(name).name!=name or not name.endswith('.pdb'):raise ValueError('Invalid native debug-symbol receipt')
    pdb=folder/name
    with pdb.open('rb') as file:actual=hashlib.file_digest(file,'sha256').hexdigest()
    if actual!=value.get('sha256'):raise ValueError('Native debug symbols changed; rebuild before debugging')
    return [folder]


class WindowsJob:
    """An adapter crash/EOF must not orphan its launched game on Windows."""
    def __init__(self,process):
        self.handle=None
        if os.name!='nt':return
        import ctypes
        from ctypes import wintypes as w
        class Limits(ctypes.Structure):
            _fields_=[('PerProcessUserTimeLimit',ctypes.c_int64),('PerJobUserTimeLimit',ctypes.c_int64),('LimitFlags',w.DWORD),('MinimumWorkingSetSize',ctypes.c_size_t),('MaximumWorkingSetSize',ctypes.c_size_t),('ActiveProcessLimit',w.DWORD),('Affinity',ctypes.c_size_t),('PriorityClass',w.DWORD),('SchedulingClass',w.DWORD)]
        class IO(ctypes.Structure):_fields_=[(name,ctypes.c_uint64) for name in ['ReadOperationCount','WriteOperationCount','OtherOperationCount','ReadTransferCount','WriteTransferCount','OtherTransferCount']]
        class Extended(ctypes.Structure):_fields_=[('BasicLimitInformation',Limits),('IoInfo',IO),('ProcessMemoryLimit',ctypes.c_size_t),('JobMemoryLimit',ctypes.c_size_t),('PeakProcessMemoryUsed',ctypes.c_size_t),('PeakJobMemoryUsed',ctypes.c_size_t)]
        api=ctypes.WinDLL('kernel32',use_last_error=True)
        api.CreateJobObjectW.argtypes=[ctypes.c_void_p,w.LPCWSTR];api.CreateJobObjectW.restype=w.HANDLE
        api.SetInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,ctypes.c_void_p,w.DWORD];api.SetInformationJobObject.restype=w.BOOL
        api.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE];api.AssignProcessToJobObject.restype=w.BOOL
        api.CloseHandle.argtypes=[w.HANDLE];api.CloseHandle.restype=w.BOOL
        handle=api.CreateJobObjectW(None,None)
        if not handle:raise ctypes.WinError(ctypes.get_last_error())
        info=Extended();info.BasicLimitInformation.LimitFlags=0x2000
        if not api.SetInformationJobObject(handle,9,ctypes.byref(info),ctypes.sizeof(info)) or not api.AssignProcessToJobObject(handle,w.HANDLE(int(process._handle))):
            error=ctypes.get_last_error();api.CloseHandle(handle);raise ctypes.WinError(error)
        self.handle=handle;self.api=api
    def close(self):
        if self.handle:self.api.CloseHandle(self.handle);self.handle=None


class LldbSession:
    def __init__(self,project,godot,adapter='lldb-dap',emit=lambda event:None):
        self.project=Path(project).resolve();self.godot=godot;self.adapter=adapter;self.emit=emit
        self.process=None;self.job=None;self.epoch=0;self.stopped=False;self.launched=False
        self.sequence=0;self.events=queue.Queue(maxsize=1024);self.responses={};self.breakpoints={};self.panic=False
        self.initialized=False;self.thread=1;self.frame_ids={};self.variables={};self.backend_version='not started'
        path=self.project/'addons/rust_scripting/rust/script_map.json';self.mapping=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {};self.reverse={v:k for k,v in self.mapping.items()}
        self.inferior=None;self.tcp=None;self.read_stream=None;self.write_stream=None
    def start(self):
        if self.process:raise RuntimeError('Session already started')
        if not re.search(r'(?m)^run/main_scene\s*=\s*"[^"]+"',(self.project/'project.godot').read_text(encoding='utf-8')):raise ValueError('Configure a main scene before native debugging')
        self.is_codelldb=Path(self.adapter).stem=='codelldb'
        if self.is_codelldb:
            package=Path(self.adapter).resolve().parents[1]/'package.json'
            self.backend_version='CodeLLDB '+json.loads(package.read_text(encoding='utf-8'))['version']
        else:self.backend_version=subprocess.check_output([self.adapter,'--version'],text=True,stderr=subprocess.STDOUT,timeout=15).strip()
        listener=None;arguments=[self.adapter]
        if self.is_codelldb:
            # Godot on Windows can inherit the adapter's console handles.
            # An authenticated, owned TCP stream keeps all program/adapter
            # stdout separate from DAP framing on every supported host.
            listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen(4)
            token=secrets.token_hex(32);arguments+=['--connect',str(listener.getsockname()[1]),'--auth-token',token,'--settings',json.dumps({'showDisassembly':'never'})]
        try:
            self.process=subprocess.Popen(arguments,stdin=subprocess.DEVNULL if listener else subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=os.name!='nt')
            self.job=WindowsJob(self.process)
            if listener:
                self.tcp=accept_adapter(listener,token)
                self.read_stream=self.tcp.makefile('rb');self.write_stream=self.tcp.makefile('wb')
            else:self.read_stream=self.process.stdout;self.write_stream=self.process.stdin
        except BaseException:
            if self.process:
                if self.process.poll() is None:self.process.kill()
                self.process.wait();self.process=None
            if self.job:self.job.close();self.job=None
            if self.tcp:self.tcp.close();self.tcp=None
            for stream in [self.read_stream,self.write_stream]:
                if stream:
                    try:stream.close()
                    except OSError:pass
            self.read_stream=None;self.write_stream=None
            raise
        finally:
            if listener:listener.close()
        def reader():
            try:
                while True:
                    message=read_message(protocol_stream)
                    if message.get('event')=='output':message['body']['output']=str(message.get('body',{}).get('output',''))[:8192]
                    self.events.put(message,timeout=5)
            except EOFError:pass
            except Exception as error:
                try:self.events.put({'type':'event','event':'protocol-error','body':{'description':str(error)}},timeout=1)
                except queue.Full:pass
            finally:
                try:self.events.put({'type':'event','event':'adapter-exit'},timeout=1)
                except queue.Full:pass
        process=self.process;protocol_stream=self.read_stream
        def output(stream):
            while line:=stream.readline(8192):
                try:self.events.put({'type':'event','event':'output','body':{'output':line.decode(errors='replace')[:8192]}},timeout=1)
                except queue.Full:return
        threading.Thread(target=reader,daemon=True).start();threading.Thread(target=output,args=(process.stderr,),daemon=True).start()
        if self.is_codelldb:threading.Thread(target=output,args=(process.stdout,),daemon=True).start()
        self.command('initialize',{'adapterID':'lldb','clientID':'godot-rust','linesStartAt1':True,'columnsStartAt1':True,'pathFormat':'path','supportsRunInTerminalRequest':False,'supportsVariableType':True})
        self.emit({'event':'ready','backend':self.backend_version,'capabilities':{'read_only_watches':True,'evaluate_calls':False,'arbitrary_attach':False,'async_suspended_stack':False,'stack_paging':True,'stack_page_size':8}})
    def send(self,command,args):
        if not self.process or self.process.poll() is not None:raise RuntimeError('LLDB session closed')
        self.sequence+=1;token=self.sequence
        body=json.dumps({'seq':token,'type':'request','command':command,'arguments':args}).encode()
        if len(body)>MAX_MESSAGE:raise ValueError('DAP request exceeds bound')
        self.write_stream.write(b'Content-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body);self.write_stream.flush();return token
    def response(self,token,timeout=30):
        if token in self.responses:
            item=self.responses.pop(token)
            if not item.get('success'):raise RuntimeError(item.get('message','LLDB request failed'))
            return item.get('body',{})
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            item=self.events.get(timeout=max(.01,deadline-time.monotonic()))
            if item.get('type')=='response' and item.get('request_seq')==token:
                if not item.get('success'):raise RuntimeError(item.get('message','LLDB request failed'))
                return item.get('body',{})
            self.consume(item)
            if item.get('event') in ['adapter-exit','protocol-error']:raise RuntimeError('LLDB adapter exited or protocol failed')
        raise TimeoutError('LLDB request deadline exceeded')
    def command(self,command,args=None,timeout=30):return self.response(self.send(command,args or {}),timeout)
    def original(self,path):
        try:relative='res://'+Path(path).relative_to(self.project).as_posix()
        except ValueError:return path
        return self.reverse.get(relative,relative)
    def consume(self,item):
        if item.get('type')=='response':
            if len(self.responses)>=32:raise RuntimeError('Too many unmatched DAP responses')
            self.responses[item['request_seq']]=item;return
        if item.get('type')=='request':
            # Never launch a terminal or execute adapter-requested commands.
            body=json.dumps({'seq':0,'type':'response','request_seq':item['seq'],'command':item['command'],'success':False,'message':'Unsupported reverse request'}).encode()
            self.write_stream.write(b'Content-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body);self.write_stream.flush();return
        event=item.get('event');data=item.get('body',{})
        if event=='initialized':self.initialized=True
        elif event in ['breakpoint','module']:self.emit({'event':event,'body':data})
        elif event=='process' and os.name!='nt' and data.get('systemProcessId'):
            pid=int(data['systemProcessId']);stamp=subprocess.run(['ps','-p',str(pid),'-o','lstart='],capture_output=True,text=True).stdout.strip()
            if stamp:self.inferior=(pid,stamp)
        elif event=='stopped':
            self.epoch+=1;self.stopped=True;self.thread=int(data.get('threadId',1));self.variables.clear();self.frame_ids.clear()
            self.emit({'event':'stopped','reason':data.get('reason','breakpoint'),'thread-id':str(self.thread),'epoch':self.epoch})
        elif event=='continued':self.stopped=False;self.emit({'event':'running'})
        elif event in ['exited','terminated']:
            self.stopped=False;self.variables.clear();self.frame_ids.clear();self.emit({'event':'stopped','reason':'exited','exit-code':data.get('exitCode')})
        elif event=='adapter-exit':self.stopped=False;self.emit({'event':'backend-exit'})
        elif event=='output':self.emit({'event':'output','text':str(data.get('output',''))[:8192]})
        elif event=='protocol-error':raise RuntimeError(data.get('description','Invalid DAP protocol'))
    def pump(self):
        for _ in range(256):
            try:self.consume(self.events.get_nowait())
            except queue.Empty:return
    def breakpoint(self,path,line):
        if not isinstance(line,int) or not 1<=line<=1000000:raise ValueError('Invalid breakpoint line')
        relative=self.mapping.get(path,path);absolute=(self.project/relative[6:] if relative.startswith('res://') else Path(relative)).resolve()
        if not absolute.is_relative_to(self.project):raise ValueError('Breakpoints must belong to this project')
        lines=self.breakpoints.setdefault(str(absolute),set());lines.add(line)
        if self.launched:return self.command('setBreakpoints',{'source':{'path':str(absolute)},'breakpoints':[{'line':x} for x in sorted(lines)]})
        return {'pending':True}
    def frames(self,thread,start=0,levels=8):
        if not 0<=start<=63 or not 1<=levels<=16:raise ValueError('Invalid native stack page')
        levels=min(levels,64-start)
        rows=self.command('stackTrace',{'threadId':thread,'startFrame':start,'levels':levels}).get('stackFrames',[])[:levels]
        for index,row in enumerate(rows,start):self.frame_ids[(thread,index)]=row['id']
        return rows
    def frame(self,request):
        thread=int(request.get('thread',self.thread));index=int(request.get('frame',0))
        if not 0<=index<=63:raise ValueError('Invalid frame')
        if (thread,index) not in self.frame_ids:self.frames(thread,(index//8)*8)
        if (thread,index) not in self.frame_ids:raise ValueError('Frame not available')
        return self.frame_ids[(thread,index)]
    def child_rows(self,reference,start=0):return self.command('variables',{'variablesReference':reference,'start':start,'count':64}).get('variables',[])[:64] if reference else []
    def handle(self,row):
        if len(self.variables)>=512:raise ValueError('Native variable limit reached')
        name='dap'+str(self.epoch)+'_'+str(len(self.variables));self.variables[name]=row
        return {'name':name,'exp':row.get('name',''),'value':row.get('value',''),'type':row.get('type',''),'numchild':int(bool(row.get('variablesReference',0)))}
    def request(self,request):
        op=request['op']
        if op=='stop':self.close();return {'stopped':True}
        if op=='breakpoint':return self.breakpoint(request['path'],request['line'])
        if op=='panic-breakpoint':
            self.panic=True
            if self.launched:return self.command('setFunctionBreakpoints',{'breakpoints':[{'name':'__rustc::rust_panic'}]})
            return {'pending':True}
        if op=='clear-breakpoints':
            paths=list(self.breakpoints);self.breakpoints.clear();self.panic=False
            if self.launched:
                for path in paths:self.command('setBreakpoints',{'source':{'path':path},'breakpoints':[]})
                self.command('setFunctionBreakpoints',{'breakpoints':[]})
            return {}
        if op=='launch':
            if self.launched:raise ValueError('Launch a new debugger session for a new game process')
            self.launched=True;binary=Path(self.godot)
            if os.name=='nt' and binary.stem.endswith('_console'):
                actual=binary.with_name(binary.stem.removesuffix('_console')+binary.suffix)
                if actual.is_file():binary=actual
            commands=['settings set target.load-cwd-lldbinit false']
            symbols=symbol_search_paths(self.project)
            if symbols:commands.append('settings set target.debug-file-search-paths '+' '.join(json.dumps(path.as_posix()) for path in symbols))
            launch=self.send('launch',{'program':str(binary),'args':['--headless','--path',str(self.project)],'cwd':str(self.project),'stopOnEntry':False,'disableASLR':False,'enableAutoVariableSummaries':False,'terminal':'console','sourceLanguages':['rust'],'expressions':'simple','initCommands':commands})
            deadline=time.monotonic()+30
            while not self.initialized:
                self.consume(self.events.get(timeout=max(.01,deadline-time.monotonic())))
                if time.monotonic()>deadline:raise TimeoutError('LLDB initialization deadline exceeded')
            for path,lines in self.breakpoints.items():
                result=self.command('setBreakpoints',{'source':{'path':path},'breakpoints':[{'line':x} for x in sorted(lines)]})
                self.emit({'event':'breakpoints','path':path,'result':result})
            if self.panic:self.command('setFunctionBreakpoints',{'breakpoints':[{'name':'__rustc::rust_panic'}]})
            self.command('configurationDone');return self.response(launch)
        if op=='pause':return self.command('pause',{'threadId':self.thread})
        if not self.stopped:raise ValueError('Pause at a native breakpoint before inspecting or stepping')
        if request.get('epoch')!=self.epoch:raise ValueError('Stale native stop; refresh stack/locals')
        if op in ['continue','next','step','finish']:
            self.variables.clear();self.frame_ids.clear()
            return self.command({'continue':'continue','next':'next','step':'stepIn','finish':'stepOut'}[op],{'threadId':self.thread})
        if op=='threads':return {'threads':[{'id':str(row['id']),'name':row.get('name','')} for row in self.command('threads').get('threads',[])[:256]]}
        if op=='modules':return {'shared-libraries':self.command('modules',{'startModule':0,'moduleCount':256}).get('modules',[])[:256]}
        if op=='stack':
            thread=int(request.get('thread',self.thread));start=int(request.get('start',0));rows=self.frames(thread,start)
            return {'start':start,'stack':[{'frame':{'level':str(i),'func':row.get('name',''),'line':str(row.get('line',0)),'fullname':row.get('source',{}).get('path',''),'original':self.original(row.get('source',{}).get('path',''))}} for i,row in enumerate(rows,start)]}
        if op in ['locals','watch']:
            expression=request.get('expression','')
            if op=='watch' and (len(expression)>512 or not WATCH.fullmatch(expression)):raise ValueError('Read-only watch accepts names, fields and constant indices')
            scopes=self.command('scopes',{'frameId':self.frame(request)}).get('scopes',[])
            rows=[]
            # Only frame-local scopes: CodeLLDB also offers module-wide Static/Global
            # scopes whose listing grows with the whole library and can exceed
            # the DAP message bound; they are not locals.
            for scope in scopes[:8]:
                if local_scope(scope):rows.extend(self.child_rows(scope.get('variablesReference',0)))
            if op=='locals':return {'variables':[{'name':row['name'],'value':row.get('value',''),'type':row.get('type','')} for row in rows[:256]]}
            tokens=re.findall(r'^[A-Za-z_]\w*(?:::\w+)*|\.\w+|\[\d+\]',expression)
            current=None
            for index,token in enumerate(tokens):
                name=token.lstrip('.')
                current=next((row for row in rows if row['name']==name or (token.startswith('[') and row['name']==token[1:-1])),None)
                if current is None:raise ValueError('Variable/field is unavailable: '+token)
                if index<len(tokens)-1:rows=self.child_rows(current.get('variablesReference',0))
            return self.handle(current)
        if op=='children':
            name=request['name']
            if name not in self.variables:raise ValueError('Unknown or stale native variable handle')
            start=int(request.get('start',0))
            if not 0<=start<=4096:raise ValueError('Invalid child offset')
            rows=self.child_rows(self.variables[name].get('variablesReference',0),start)
            return {'children':[{'child':self.handle(row)} for row in rows]}
        raise ValueError('Unsupported native debugger operation: '+op)
    def close(self):
        if not self.process:return
        process=self.process
        try:
            if process.poll() is None:
                try:self.command('disconnect',{'terminateDebuggee':True},timeout=5)
                except (OSError,RuntimeError,TimeoutError,queue.Empty):pass
        finally:
            if self.tcp:
                try:self.tcp.shutdown(socket.SHUT_RDWR)
                except OSError:pass
                self.tcp.close();self.tcp=None
            if self.job:self.job.close();self.job=None
            if process.poll() is None:
                if os.name=='nt':
                    try:process.kill()
                    except OSError:pass
                else:
                    try:os.killpg(process.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
            process.wait(timeout=10)
            if self.inferior and os.name!='nt':
                pid,stamp=self.inferior;now=subprocess.run(['ps','-p',str(pid),'-o','lstart='],capture_output=True,text=True).stdout.strip()
                if now and now==stamp:
                    try:os.kill(pid,signal.SIGKILL)
                    except ProcessLookupError:pass
            for stream in [self.read_stream,self.write_stream]:
                if stream:
                    try:stream.close()
                    except OSError:pass
            self.read_stream=None;self.write_stream=None
            self.process=None;self.inferior=None;self.stopped=False;self.variables.clear();self.frame_ids.clear()
