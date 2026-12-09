#!/usr/bin/env python3
"""Owned Linux GDB/MI session. JSONL control; no arbitrary evaluation or attach."""
from __future__ import annotations
import argparse
import ast
import json
import os
from pathlib import Path
import queue
import re
import signal
import socket
import subprocess
import threading
import time

MAX_LINE = 1024*1024
WATCH = re.compile(r'[A-Za-z_]\w*(?:::\w+)*(?:(?:\.\w+)|(?:\[\d+\]))*\Z')


class MIParser:
    def __init__(self, text): self.text, self.pos = text, 0
    def char(self): return self.text[self.pos:self.pos+1]
    def value(self):
        if self.char() == '"':
            start=self.pos;self.pos+=1
            while self.pos < len(self.text):
                c=self.char();self.pos+=1
                if c=='\\': self.pos+=1
                elif c=='"':
                    value=ast.literal_eval(self.text[start:self.pos])
                    try:return value.encode('latin1').decode('utf-8')
                    except (UnicodeError,ValueError):return value
            raise ValueError('Unterminated MI string')
        if self.char() in ('{','['):
            end='}' if self.char()=='{' else ']';self.pos+=1;items=[];fields={}
            while self.char()!=end:
                if not self.char():raise ValueError('Truncated MI result')
                match=re.match(r'([\w-]+)=',self.text[self.pos:])
                if match:
                    self.pos+=len(match[0]);fields[match[1]]=self.value()
                    # MI lists can repeat keys (e.g. frame=, child=).
                    if end==']':items.append({match[1]:fields.pop(match[1])})
                else:items.append(self.value())
                if self.char()==',':self.pos+=1
                elif self.char()!=end:raise ValueError('Invalid MI collection')
            self.pos+=1
            return fields if end=='}' else items
        start=self.pos
        while self.char() and self.char() not in ',}]':self.pos+=1
        return self.text[start:self.pos]
    def fields(self):
        result={}
        while self.pos < len(self.text):
            if self.char()==',':self.pos+=1
            match=re.match(r'([\w-]+)=',self.text[self.pos:])
            if not match:raise ValueError('Invalid MI field')
            self.pos+=len(match[0]);result[match[1]]=self.value()
        return result


def parse(line):
    match=re.match(r'(\d*)([\^*=+])(\w[\w-]*)(.*)',line)
    if not match:
        if line.startswith(('~','@','&')):
            try:return {'event':'output','text':ast.literal_eval(line[1:].strip())[:8192]}
            except (ValueError,SyntaxError):pass
        return {'stream':line.rstrip()}
    return {'token':int(match[1]) if match[1] else None,'kind':match[2],
            'event':match[3],**MIParser(match[4]).fields()}


class Session:
    def __init__(self, project: Path, godot: str, gdb: str, emit=lambda event:None):
        self.project=project.resolve();self.godot=godot;self.gdb=gdb;self.emit=emit;self.backend_version="not started"
        self.process=None;self.sequence=0;self.events=queue.Queue(maxsize=1024)
        self.epoch=0;self.stopped=False;self.launched=False;self.variables=set();self.roots=set();self.inferior=None
        path=self.project/'addons/rust_scripting/rust/script_map.json'
        self.mapping=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        self.reverse={v:k for k,v in self.mapping.items()}
    def start(self):
        if os.name!='posix' or not os.uname().sysname=='Linux':raise RuntimeError('Native debugger currently qualified only on Linux/GDB')
        if self.process:raise RuntimeError('Session already started')
        config=(self.project/'project.godot').read_text(encoding='utf-8')
        if not re.search(r'(?m)^run/main_scene\s*=\s*"[^"]+"',config):
            raise ValueError('Configure a main scene before native debugging; the backend only launches games, never another editor')
        self.backend_version=subprocess.check_output([self.gdb,'--version'],text=True,timeout=10).splitlines()[0]
        self.process=subprocess.Popen([self.gdb,'--nx','--quiet','--interpreter=mi2'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,bufsize=1,start_new_session=True)
        process=self.process
        def reader():
            try:
                while line:=process.stdout.readline(MAX_LINE+1):
                    if len(line)>MAX_LINE:raise RuntimeError('GDB record exceeds protocol bound')
                    self.events.put(parse(line),timeout=5)
            except Exception as error:self.events.put({'event':'backend-error','message':str(error)},timeout=1)
            finally:self.events.put({'event':'backend-exit'},timeout=1)
        threading.Thread(target=reader,daemon=True).start()
        for cmd in ['-gdb-set mi-async on','-gdb-set pagination off','-gdb-set confirm off','-gdb-set breakpoint pending on','-gdb-set debuginfod enabled off','-gdb-set may-call-functions off','-gdb-set auto-load off','-gdb-set disable-randomization off','-enable-pretty-printing']:
            self.command(cmd)
        self.command('-environment-cd '+json.dumps(str(self.project)))
        self.command('-file-exec-and-symbols '+json.dumps(self.godot))
        sysroot=subprocess.check_output(['rustc','--print','sysroot'],text=True,timeout=10).strip()
        printer=Path(sysroot)/'lib/rustlib/etc/gdb_load_rust_pretty_printers.py'
        if printer.is_file():
            self.command('-interpreter-exec console '+json.dumps('source '+str(printer)))
        self.command('-exec-arguments --headless --path '+json.dumps(str(self.project)))
        self.emit({'event':'ready','backend':self.backend_version,'capabilities':{'read_only_watches':True,'evaluate_calls':False,'arbitrary_attach':False,'async_suspended_stack':False}})
    def consume(self, event):
        if event.get('event')=='thread-group-started' and event.get('pid'):
            pid=int(event['pid'])
            stamp=Path(f'/proc/{pid}/stat')
            if stamp.is_file():self.inferior=(pid,stamp.read_text(encoding='utf-8').rsplit(')',1)[1].split()[19])
        if event.get('event')=='stopped' and not event.get('reason','').startswith('exited'):
            self.epoch+=1;self.stopped=True;self.variables.clear()
            event={**event,'epoch':self.epoch}
            frame=event.get('frame')
            if frame and 'fullname' in frame:frame['original']=self.original(frame['fullname'])
        elif event.get('event') in ('running','stopped'):self.stopped=False
        elif event.get('event')=='backend-exit':self.stopped=False
        if 'stream' not in event:self.emit(event)
    def pump(self):
        for _ in range(256):
            try:self.consume(self.events.get_nowait())
            except queue.Empty:return
    def command(self, command, timeout=15):
        if not self.process or self.process.poll() is not None:raise RuntimeError('GDB session closed')
        self.sequence+=1;token=self.sequence
        self.process.stdin.write(str(token)+command+'\n');self.process.stdin.flush()
        deadline=time.monotonic()+timeout
        while time.monotonic()<deadline:
            event=self.events.get(timeout=max(.01,deadline-time.monotonic()))
            if event.get('kind')=='^' and event.get('token')==token:
                if event['event']=='error':raise RuntimeError(event.get('msg','GDB error'))
                return event
            self.consume(event)
            if event.get('event') in ('backend-error','backend-exit'):raise RuntimeError('GDB backend exited')
        raise TimeoutError('GDB command deadline exceeded')
    def original(self, path):
        try:relative='res://'+Path(path).relative_to(self.project).as_posix()
        except ValueError:return path
        return self.reverse.get(relative,relative)
    def breakpoint(self, path, line):
        if not isinstance(line,int) or not 1<=line<=1000000:raise ValueError('Invalid breakpoint line')
        relative=self.mapping.get(path,path)
        absolute=self.project/relative[6:] if relative.startswith('res://') else Path(relative)
        if not absolute.resolve().is_relative_to(self.project):raise ValueError('Breakpoints must belong to this project')
        return self.command('-break-insert -f '+json.dumps(str(absolute)+':'+str(line)))
    def request(self, request):
        op=request['op']
        if op=='clear-breakpoints':return self.command('-break-delete')
        if op=='panic-breakpoint':return self.command('-break-insert -f '+json.dumps('__rustc::rust_panic'))
        if op=='breakpoint':return self.breakpoint(request['path'],request['line'])
        if op=='launch':
            if self.launched:raise ValueError('Launch a new debugger session for a new game process')
            self.launched=True;return self.command('-exec-run')
        if op=='pause':return self.command('-exec-interrupt --all')
        if op=='stop':self.close();return {'stopped':True}
        if not self.stopped:raise ValueError('Pause at a native breakpoint before inspecting or stepping')
        if request.get('epoch')!=self.epoch:raise ValueError('Stale native stop; refresh stack/locals')
        if op in ('continue','next','step','finish'):
            # Variable handles from a prior stop are never reusable.
            for name in self.roots:self.command('-var-delete '+name)
            self.variables.clear();self.roots.clear()
            return self.command({'continue':'-exec-continue','next':'-exec-next','step':'-exec-step','finish':'-exec-finish'}[op])
        if op=='threads':return self.command('-thread-info')
        if op=='modules':return self.command('-file-list-shared-libraries')
        if op=='stack':
            thread=int(request.get('thread',1))
            result=self.command(f'-stack-list-frames --thread {thread} 0 63')
            for row in result.get('stack',[]):
                frame=row['frame']
                if 'fullname' in frame:frame['original']=self.original(frame['fullname'])
            return result
        if op in ('locals','watch'):
            if op=='watch' and not WATCH.fullmatch(request.get('expression','')):
                raise ValueError('Read-only watch accepts names, fields and constant indices; calls/operators are disabled')
            thread=int(request.get('thread',1));frame=int(request.get('frame',0))
            if not 0<=frame<=63:raise ValueError('Invalid frame')
            self.command(f'-thread-select {thread}');self.command(f'-stack-select-frame {frame}')
            if op=='locals':return self.command('-stack-list-variables --all-values')
            expression=request['expression']
            if not WATCH.fullmatch(expression):raise ValueError('Read-only watch accepts names, fields and constant indices; calls/operators are disabled')
            if len(self.variables)>=256:raise ValueError('Variable limit reached; continue or start a new stop')
            result=self.command('-var-create - * '+json.dumps(expression));self.variables.add(result['name']);self.roots.add(result['name']);return result
        if op=='children':
            if len(self.variables)>448:raise ValueError('Native variable child limit reached')
            name=request['name']
            if name not in self.variables:raise ValueError('Unknown or stale native variable handle')
            start=int(request.get('start',0))
            if not 0<=start<=4096:raise ValueError('Invalid child offset')
            result=self.command(f'-var-list-children --all-values {name} {start} {start+64}')
            for row in result.get('children',[]):
                if len(self.variables)<512:self.variables.add(row['child']['name'])
            return result
        raise ValueError('Unsupported native debugger operation: '+op)
    def close(self):
        if not self.process:return
        process=self.process;self.process=None
        # GDB owns the launched inferior; terminate the entire owned group on failure.
        if process.poll() is None:
            try:process.stdin.write('-gdb-exit\n');process.stdin.flush();process.wait(timeout=3)
            except (OSError,subprocess.TimeoutExpired):pass
        try:os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        process.wait(timeout=5)
        if self.inferior:
            pid,start=self.inferior
            try:
                stamp=Path(f'/proc/{pid}/stat').read_text(encoding='utf-8').rsplit(')',1)[1].split()[19]
                if stamp==start:
                    if os.getpgid(pid)==pid:os.killpg(pid,signal.SIGKILL)
                    else:os.kill(pid,signal.SIGKILL)
            except (FileNotFoundError,ProcessLookupError):pass
        self.inferior=None;self.stopped=False;self.variables.clear();self.roots.clear()


def create_session(project,godot,gdb='gdb',emit=lambda event:None,*,backend='auto',lldb=None):
    if backend=='auto':backend='gdb' if os.name=='posix' and os.uname().sysname=='Linux' else 'lldb'
    if backend=='gdb':return Session(project,godot,gdb,emit)
    if backend=='lldb':
        from lldb_session import LldbSession
        return LldbSession(project,godot,lldb or os.environ.get('RUST_SCRIPTING_LLDB','lldb-dap'),emit)
    raise ValueError('Unsupported native debugger backend')


def serve(args):
    connection=socket.create_connection(('127.0.0.1',args.connect),timeout=10)
    connection.settimeout(.1);pending=b''
    def send(value):
        data=(json.dumps(value,ensure_ascii=True)+'\n').encode()
        if len(data)>MAX_LINE:raise RuntimeError('Native reply exceeds protocol bound')
        connection.sendall(data)
    send({'auth':args.token})
    session=create_session(args.project,args.godot,args.gdb,send,backend=args.backend,lldb=args.lldb)
    def interrupted(*_):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,interrupted)
    try:
        session.start()
        while True:
            session.pump()
            try:data=connection.recv(65536)
            except socket.timeout:continue
            if not data:break
            pending+=data
            if len(pending)>MAX_LINE:raise ValueError('Native request exceeds protocol bound')
            while b'\n' in pending:
                line,pending=pending.split(b'\n',1);request=json.loads(line)
                if request.get('op')=='shutdown':return
                try:send({'id':request['id'],'result':session.request(request),'epoch':session.epoch})
                except (OSError,ValueError,KeyError,RuntimeError,TimeoutError,queue.Empty) as error:send({'id':request.get('id'),'error':str(error),'epoch':session.epoch})
    except Exception as error:
        try:send({'event':'fatal','error':str(error)})
        except OSError:pass
        raise
    finally:session.close();connection.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connect',required=True,type=int);parser.add_argument('--token',required=True)
    parser.add_argument('--project',required=True,type=Path);parser.add_argument('--godot',required=True)
    parser.add_argument('--gdb',default=os.environ.get('RUST_SCRIPTING_GDB','gdb'))
    parser.add_argument('--backend',choices=['auto','gdb','lldb'],default=os.environ.get('RUST_SCRIPTING_DEBUGGER_BACKEND','auto'))
    parser.add_argument('--lldb',default=os.environ.get('RUST_SCRIPTING_LLDB','lldb-dap'))
    args=parser.parse_args()
    serve(args)

if __name__=='__main__':main()
