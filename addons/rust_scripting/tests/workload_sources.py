"""Synthetic, deterministic workloads. No game content or node-per-state design."""
CORE='''pub fn calculate(mut value:i64, count:i64)->i64 {
    for i in 0..count { value=(value*17+i+11)%1000003; }
    value
}
pub fn ai(mut value:i64, mut state:i64, count:i64)->(i64,i64) {
    for i in 0..count {
        let event=(i+value)%5;
        state=(state+event)%3;
        value=(value+state*7+event)%1000003;
    }
    (value,state)
}
'''
CORE += '''
#[cfg(test)] mod tests {
    use super::*;
    #[test] fn calculation_stays_bounded_and_replays() {
        for seed in 0..128 {let value=calculate(seed,4096);assert!((0..1000003).contains(&value));assert_eq!(value,calculate(seed,4096));}
    }
    #[test] fn hierarchy_state_transition_stream_is_deterministic() {
        let mut a=(1,0);let mut b=a;
        for _ in 0..1024 {a=ai(a.0,a.1,128);b=ai(b.0,b.1,128);assert_eq!(a,b);assert!((0..3).contains(&a.1));}
    }
}
'''
ADAPTER='''// godot-rust-script
// godot-rust-base: Node3D
use godot::prelude::*;
use godot::classes::{Object,Node3D,Resource};
use crate::bridge::RustNodeScript;
#[derive(Default)] pub struct Script { kind:i64,value:i64,state:i64,ticks:i64,resource:Option<Gd<Resource>>,jobs:Vec<crate::tasks::PoolTask<i64>>,job_sum:i64 }
#[crate::rust_script]
impl Script {
    #[func] fn configure(&mut self,kind:i64) { self.kind=kind;self.value=1;self.state=0;self.ticks=0; }
    #[func] fn checksum(&self)->i64 { self.value+self.state+self.ticks }
    #[func] fn frame_count(&self)->i64 { self.ticks }
    #[func] fn start_workers(&mut self,count:i64) {
        self.jobs.clear();self.job_sum=0;
        for i in 0..count {self.jobs.push(crate::tasks::spawn(move||workload_core::calculate(i+1,16384)).unwrap());}
    }
    #[func] fn poll_workers(&mut self)->i64 {
        let mut pending=Vec::new();
        for mut job in self.jobs.drain(..) {
            match job.try_take(){Ok(Some(value))=>self.job_sum+=value,Ok(None)=>pending.push(job),Err(error)=>panic!("worker benchmark: {error:?}")}
        }
        self.jobs=pending;
        if self.jobs.is_empty(){self.job_sum}else{-1}
    }
    #[signal] fn advanced(value:i64) {}
    #[callback]
    fn process(&mut self,owner:&mut Gd<Object>,_delta:f64) {
        self.ticks+=1;
        match self.kind {
            0=>self.value=workload_core::calculate(self.value,128),
            1=>(self.value,self.state)=workload_core::ai(self.value,self.state,128),
            2=>{let mut node=owner.clone().cast::<Node3D>();let mut p=node.get_position();p.x+=0.125;node.set_position(p);self.value+=1;},
            3=>{owner.emit_signal("advanced",&[self.ticks.to_variant()]);self.value+=1;},
            4=>{let resource=self.resource.get_or_insert_with(Resource::new_gd);resource.set_meta("value",&self.ticks.to_variant());self.value=resource.get_meta("value").to::<i64>();},
            5=>{let values:Vec<i64>=(0..64).map(|i|i+self.ticks).collect();self.value=std::hint::black_box(values).iter().sum();},
            6=>{let value=self.value.to_variant();self.value=value.to::<i64>()+1;},
            _=>{},
        }
    }
}
'''
GD='''extends Node3D
signal advanced(value:int)
var kind=0
var value=0
var state=0
var ticks=0
var resource:Resource
var jobs=[]
class Job:
    extends RefCounted
    var input=0
    var result=0
    var id=0
    func run():
        var value=input
        for i in range(16384):value=(value*17+i+11)%1000003
        result=value
func start_workers(count:int):
    jobs.clear()
    for i in range(count):
        var job=Job.new();job.input=i+1
        job.id=WorkerThreadPool.add_task(job.run)
        jobs.append(job)
func poll_workers()->int:
    for job in jobs:
        if not WorkerThreadPool.is_task_completed(job.id):return -1
    var total=0
    for job in jobs:
        WorkerThreadPool.wait_for_task_completion(job.id)
        total+=job.result
    return total
func configure(which:int):
    kind=which;value=1;state=0;ticks=0
func checksum()->int:return value+state+ticks
func frame_count()->int:return ticks
func _process(_delta:float):
    ticks+=1
    match kind:
        0:
            for i in range(128):value=(value*17+i+11)%1000003
        1:
            for i in range(128):
                var event=(i+value)%5
                state=(state+event)%3
                value=(value+state*7+event)%1000003
        2:
            var p=position;p.x+=0.125;position=p;value+=1
        3:
            advanced.emit(ticks);value+=1
        4:
            if resource==null:resource=Resource.new()
            resource.set_meta("value",ticks);value=resource.get_meta("value")
        5:
            var values:Array[int]=[]
            for i in range(64):values.append(i+ticks)
            value=0
            for item in values:value+=item
        6:
            var converted:Variant=value
            value=int(converted)+1
'''
PROBE='''extends SceneTree
const COUNTS=[32,256]
const FRAMES=128
const WARMUP=16
class State:
    extends RefCounted
    var start=0
    var samples:Array[int]=[]
class Begin:
    extends Node
    var state:State
    func _process(_delta):state.start=Time.get_ticks_usec()
class End:
    extends Node
    var state:State
    func _process(_delta):state.samples.append(Time.get_ticks_usec()-state.start)
var received=0
func signal_value(_value):received+=1
func _initialize():
    Engine.max_fps=0
    ProjectSettings.set_setting("rust_scripting/batch_callbacks",OS.get_environment("WORKLOAD_MODE")=="batch")
    call_deferred("start")
func start():
    if OS.get_environment("WORKLOAD_START_PHASE")=="frame":await process_frame
    await run()
func run():
    var records=[]
    for language in ["rust","gdscript"]:
        var script=load("res://workload.rs" if language=="rust" else "res://workload.gd")
        for kind in range(8):
            for count in COUNTS:
                var actors=[]
                var state=State.new()
                var begin=Begin.new();begin.state=state;begin.process_priority=-2147483648;root.add_child(begin)
                for i in range(count):
                    var actor=Node3D.new();actor.set_script(script);actor.call("configure",kind)
                    if kind==3:actor.connect("advanced",signal_value)
                    root.add_child(actor);actors.append(actor)
                var end=End.new();end.state=state;end.process_priority=2147483647;root.add_child(end)
                var signal_before=received
                # Count completed End-marker callbacks, not begin-frame signals.
                # The first coroutine can start before or after the initial frame signal.
                while state.samples.size()<WARMUP+FRAMES:await process_frame
                begin.set_process(false);end.set_process(false)
                for actor in actors:actor.set_process(false)
                if state.samples.size()!=WARMUP+FRAMES:
                    push_error("Workload marker completed an unexpected frame count");quit(1);return
                var samples=state.samples.slice(WARMUP,WARMUP+FRAMES)
                var checksum=0
                var positions=0.0
                for actor in actors:
                    if actor.call("frame_count")!=WARMUP+FRAMES:
                        push_error("Workload callback count differs from completed frame markers");quit(1);return
                    checksum+=actor.call("checksum");positions+=actor.position.x
                records.append({"language":language,"workload":kind,"nodes":count,"samples_us":samples,"completed_frames":WARMUP+FRAMES,"checksum":checksum,"positions":positions,"signals":received-signal_before})
                for actor in actors:actor.free()
                begin.free();end.free()
                await process_frame
    var workers=[]
    for language in ["rust","gdscript"]:
        var script=load("res://workload.rs" if language=="rust" else "res://workload.gd")
        var controller=Node3D.new();controller.set_script(script)
        for count in [1,8,64]:
            var samples=[]
            var checksum=0
            for _sample in range(40):
                var started=Time.get_ticks_usec()
                controller.call("start_workers",count)
                var value=-1
                while value<0 and Time.get_ticks_usec()-started<5000000:
                    value=controller.call("poll_workers")
                    if value<0:await process_frame
                if value<0:
                    push_error("Worker benchmark timed out");quit(1);return
                samples.append(Time.get_ticks_usec()-started);checksum=value
            workers.append({"language":language,"jobs":count,"checksum":checksum,"samples_us":samples})
        controller.free()
    print("WORKLOAD_JSON:"+JSON.stringify({"mode":OS.get_environment("WORKLOAD_MODE"),"records":records,"workers":workers}))
    quit(0)
'''
