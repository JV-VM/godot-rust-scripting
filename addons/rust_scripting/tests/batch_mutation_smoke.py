#!/usr/bin/env python3
"""Re-register a peer during actual engine iteration; no node may run twice per frame."""
import argparse
from pathlib import Path

from qualification_common import Fixture, write_json

SOURCE = r'''// godot-rust-script
use godot::prelude::*;
use godot::classes::{Object,Node,Engine};
use crate::bridge::RustObjectScript;
#[derive(Default)]pub struct Script {calls:i64,duplicates:i64,last_frame:u64,seen:bool}
impl RustObjectScript for Script {
 crate::rust_script_properties!(calls:i64,duplicates:i64);
 fn process(&mut self,owner:&mut Gd<Object>,_delta:f64){
  let frame=Engine::singleton().get_process_frames();
  if self.seen && self.last_frame==frame {self.duplicates+=1;}
  self.last_frame=frame;self.seen=true;self.calls+=1;
  if owner.has_meta("victim") {
   let mut victim=owner.get_meta("victim").to::<Gd<Node>>();
   let target=owner.get_meta("target").to::<Gd<Node>>();
   owner.remove_meta("victim");owner.remove_meta("target");
   victim.request_ready();victim.reparent(&target);
   owner.emit_signal("rescheduled",&[]);
  }
 }
}
'''

PROBE = r'''extends SceneTree
func _initialize():run.call_deferred()
func run():
 ProjectSettings.set_setting("rust_scripting/batch_callbacks",OS.get_cmdline_user_args().has("batch"))
 var script=load("res://actor.rs")
 var mutator=Node.new();mutator.name="Mutator";mutator.set_script(script);root.add_child(mutator)
 mutator.add_user_signal("rescheduled")
 if OS.get_cmdline_user_args().has("batch"):
  mutator.connect("rescheduled",func():root.get_node("RustBatchRuntime").refresh_schedule())
 var victim=Node.new();victim.name="Victim";victim.set_script(script);root.add_child(victim)
 var target=Node.new();target.name="Target";root.add_child(target)
 # Let the schedule settle, then mutate it from a callback while the manager owns its entries.
 for i in range(3):await process_frame
 mutator.set_meta("victim",victim);mutator.set_meta("target",target)
 for i in range(6):await process_frame
 if victim.get_parent()!=target or victim.get("calls")<5 or victim.get("duplicates")!=0:
  push_error("Re-registration delivered duplicate or lost callbacks: "+str(victim.get("duplicates")));quit(1);return
 victim.set_process(false);var stopped=victim.get("calls")
 for i in range(3):await process_frame
 if victim.get("calls")!=stopped:push_error("Re-registered callback ignores set_process(false)");quit(1);return
 victim.set_script(null)
 for i in range(3):await process_frame
 if victim.has_method("_process"):push_error("Detached re-registered behavior remained live");quit(1);return
 if OS.get_cmdline_user_args().has("batch"):
  var listeners=get_signal_connection_list("tree_changed").size()
  root.get_node("RustBatchRuntime").free()
  if get_signal_connection_list("tree_changed").size()!=listeners-1:
   push_error("Batch manager retained its tree listener after exit");quit(1);return
  var before=mutator.get("calls")
  for i in range(3):await process_frame
  if mutator.get("calls")<=before:push_error("Manager exit did not restore individual delivery");quit(1);return
  var fresh=Node.new();fresh.set_script(script);root.add_child(fresh)
  for i in range(3):await process_frame
  if fresh.get("duplicates")!=0 or get_signal_connection_list("tree_changed").size()!=listeners:
   push_error("Replacement batch manager leaked listeners or duplicated callbacks");quit(1);return
 print("BATCH_MUTATION_PASS");quit(0)
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    f = Fixture(args.output)
    try:
        f.write('actor.rs', SOURCE)
        f.write('probe.gd', PROBE)
        f.build()
        for mode in ['individual', 'batch']:
            output = f.run(mode, [f.godot, '--headless', '--path', str(f.project), '--script', 'res://probe.gd', '--', mode])
            if 'BATCH_MUTATION_PASS' not in output or 'ERROR:' in output:
                raise RuntimeError(output[-5000:])
        write_json(f.root / 'result.json', {'status': 'pass', 'provenance': f.provenance,
                   'checks': ['reparent-during-dispatch', 'ready-reregistration-once-per-frame',
                              'processing-flag-after-reregistration', 'detached-reregistration-released',
                              'reentrant-refresh-schedule', 'manager-exit-disconnects-listener',
                              'manager-exit-restores-individual', 'manager-recreation']})
        print('Re-registration during engine dispatch PASS (individual/batch)')
    except Exception as error:
        write_json(f.root / 'result.json', {'status': 'fail', 'provenance': f.provenance, 'error': str(error)})
        raise


if __name__ == '__main__':
    main()
