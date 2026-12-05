"""Real Godot TCP debugger: breakpoint, stack, captured locals, next, step, out, continue."""
from pathlib import Path
import socket,subprocess,time
from batch_semantics_smoke import run

SOURCE=r'''// godot-rust-script
// godot-rust-base: Node
use godot::prelude::*;
use godot::classes::Object;
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script {hits:i64}
impl RustObjectScript for Script {
    crate::rust_script_properties!(hits:i64);
    fn process(&mut self,owner:&mut Gd<Object>,_delta:f64) {
        let captured=7_i64;
        let owner_id=owner.instance_id().to_i64();
        crate::rust_breakpoint!(self;captured,owner_id);
        self.hits+=captured; // REMOTE_BREAK
        let more=2_i64;
        self.hits+=more;
        self.helper();
        owner.set_meta("remote_done",&true.to_variant());
    }
}
'''
SOURCE+='''
impl Script {
    fn helper(&mut self) {
        let _scope=crate::rust_debug_scope!("helper");
        self.hits+=1; // REMOTE_HELPER
        self.hits-=1;
    }
}
'''
PROBE='''extends SceneTree
func _initialize():call_deferred("run")
func run():
    await create_timer(0.2).timeout
    var node=Node.new();node.set_script(load("res://remote_child.rs"))
    node.call("_process",0.25)
    if node.get("hits")!=9 or not node.get_meta("remote_done",false):quit(1);return
    node.free();print("REMOTE_CLIENT_PASS");await create_timer(0.2).timeout;quit(0)
'''
SERVER=r'''extends SceneTree
var tcp=TCPServer.new()
var peer:PacketPeerStream
var stream:StreamPeerTCP
var deadline:int
var thread_id=1
var pauses=0
var lines=[]
var captured=false
var self_seen=false
var expected_owner=0
var actual_owner=0
var next_sent=false
var transcript=[]
var vars_left=0
var log_path:String
func fail(message:String):
    push_error(message);save();quit(1)
func save():
    FileAccess.open(log_path,FileAccess.WRITE).store_string(JSON.stringify(transcript,"  "))
func send_command(name:String,data:Array=[]):peer.put_var([name,thread_id,data])
func _initialize():
    var args=OS.get_cmdline_user_args();log_path=args[1]
    if tcp.listen(int(args[0]),"127.0.0.1")!=OK:fail("Listen failed");return
    FileAccess.open(args[2],FileAccess.WRITE).store_string("ready")
    deadline=Time.get_ticks_msec()+20000
func _process(_delta):
    if Time.get_ticks_msec()>deadline:fail("Remote debugger timeout");return false
    if peer==null:
        if not tcp.is_connection_available():return false
        stream=tcp.take_connection();peer=PacketPeerStream.new();peer.stream_peer=stream
    stream.poll()
    while peer.get_available_packet_count()>0:
        var message=peer.get_var();transcript.append(message);save()
        if not message is Array or message.size()!=3:fail("Unexpected debug packet");return false
        thread_id=message[1]
        var data=message[2]
        match message[0]:
            "set_pid":
                send_command("core:breakpoint",["res://remote_base.rs",BREAK_LINE,true])
                send_command("core:breakpoint",["res://remote_base.rs",HELPER_LINE,true])
            "debug_enter":
                pauses+=1
                if pauses>5:fail("Too many debugger pauses");return false
                send_command("get_stack_dump")
            "stack_dump":
                # Godot 4.7.2 marshals a count followed by file/line/function triples.
                if data.size()<4:fail("No stack frame");return false
                var frame={"file":data[1],"line":data[2],"function":data[3]}
                if frame.file!="res://remote_base.rs":fail("Inherited source path incorrect: "+str(frame));return false
                lines.append(frame.line)
                if pauses==1:send_command("get_stack_frame_vars",[0])
                elif pauses==2:send_command("step")
                elif pauses==3:
                    if lines[0]>=lines[1] or lines[1]>=lines[2]:fail("Stepping did not advance source lines");return false
                    send_command("continue")
                elif pauses==4:
                    if frame.function!="helper":fail("Helper scope missing");return false
                    send_command("out")
                else:
                    if frame.function=="helper":fail("Step out did not leave helper");return false
                    send_command("continue")
            "stack_frame_vars":vars_left=data[0]
            "stack_frame_var":
                if data[0]=="captured" and data.has(7):captured=true
                if data[0]=="owner_id":expected_owner=int(data[3])
                if data[0]=="self" and data.size()>=4 and data[1]==1 and data[3] is EncodedObjectAsID:
                    actual_owner=data[3].get_object_id();self_seen=true
                vars_left-=1
                if vars_left==0 and not next_sent:
                    if not captured or not self_seen or expected_owner==0 or actual_owner!=expected_owner:fail("Explicit local snapshot or matching native script owner missing");return false
                    next_sent=true;send_command("next")
            "output":
                if str(data).contains("REMOTE_CLIENT_PASS"):
                    if pauses!=5 or not captured:fail("Missing breakpoint/stepping evidence");return false
                    save();print("REMOTE_DEBUGGER_PASS");quit(0)
    return false
'''

def write_sources(project:Path,child_source:str):
    (project/'remote_base.rs').write_text(SOURCE, encoding='utf-8')
    (project/'remote_child.rs').write_text(child_source.replace('debug_base.rs','remote_base.rs'), encoding='utf-8')
    (project/'remote.gd').write_text(PROBE, encoding='utf-8')

def validate(root:Path,project:Path,env:dict):
    godot=env['GODOT_BIN'];server_project=root/'tcp server';server_project.mkdir(exist_ok=True)
    (server_project/'project.godot').write_text('config_version=5\n', encoding='utf-8')
    (server_project/'server.gd').write_text(SERVER.replace('BREAK_LINE',str(next(i for i,line in enumerate(SOURCE.splitlines(),1) if 'REMOTE_BREAK' in line))).replace('HELPER_LINE',str(next(i for i,line in enumerate(SOURCE.splitlines(),1) if 'REMOTE_HELPER' in line))), encoding='utf-8')
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    ready=root/'remote-ready';ready.unlink(missing_ok=True)
    args=[godot,'--headless','--path',str(server_project),'--script','res://server.gd','--',str(port),str(root/'remote-transcript.json'),str(ready)]
    # Write the server's output to a file: an unread pipe blocks Godot on Windows
    # before its script starts (Linux's larger pipe buffer hid this).
    server_log=root/'remote-server.log'
    log_stream=server_log.open('w',encoding='utf-8',errors='replace')
    server=subprocess.Popen(args,env=env,text=True,stdout=log_stream,stderr=subprocess.STDOUT)
    def server_text():
        log_stream.flush();return server_log.read_text(encoding='utf-8',errors='replace')
    try:
        # A cold editor start on a small Windows VM can exceed ten seconds.
        deadline=time.monotonic()+60
        while not ready.exists():
            if server.poll() is not None or time.monotonic()>deadline:
                if server.poll() is None:server.kill()
                server.wait(timeout=10)
                raise RuntimeError('Remote debug server did not become ready:\n'+server_text())
            time.sleep(.02)
        output=run([godot,'--headless','--remote-debug',f'tcp://127.0.0.1:{port}','--ignore-error-breaks','--path',str(project),'--script','res://remote.gd'],env,timeout=25)
        (root/'remote-client.log').write_text(output, encoding='utf-8')
        server.wait(timeout=22);server_output=server_text()
        if server.returncode or 'REMOTE_DEBUGGER_PASS' not in server_output:raise RuntimeError(server_output)
    finally:
        if server.poll() is None:server.kill();server.wait()
        log_stream.close()
    print('Real TCP debugger breakpoint, stack, native self, local snapshot, next/step/out/continue: PASS',flush=True)
