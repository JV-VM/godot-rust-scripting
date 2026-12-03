"""Native dependency rewriting in an isolated staging editor, then journaled publication.

Only vendor code runs in the isolated editor. Authored resources are copied there;
no project library, autoload, import plugin or user script is installed/executed.
"""
from __future__ import annotations
import base64,hashlib,json,os,re,shutil,stat,struct,subprocess,tempfile,uuid
from pathlib import Path
from library_transaction import atomic_bytes,sync_directory
MAX_BYTES=8*1024*1024
MAX_FILES=256
FORMATS={'.tscn','.tres','.scn','.res','.rustgraph'}
TEXT_ADAPTERS={'.gd','.gdshader','.gdshaderinc','.rs'}
UID=re.compile(r'uid://[a-z0-9]+\n?\Z')
STAGE_PLUGIN='''@tool
extends EditorPlugin
class MetadataLoader extends ResourceFormatLoader:
 var uids:Dictionary
 var loads=0
 func _get_recognized_extensions():
  var extensions=PackedStringArray()
  for path in uids:
   var ext=String(path).get_extension()
   if not ext in ["tscn","tres","scn","res"] and not ext in extensions:extensions.append(ext)
  return extensions
 func _get_resource_type(path):return "Script" if path.ends_with(".rs") else "Resource"
 func _get_resource_uid(path):return ResourceUID.text_to_id(String(uids.get(path,"")))
 func _load(_path,_original,_threads,_cache):loads+=1;return ERR_UNAVAILABLE
var metadata:MetadataLoader
func _enter_tree():call_deferred("run")
func rewrite_graph(codec, path, moves):
 var bytes=FileAccess.get_file_as_bytes(path)
 var magic="RUSTGRAPH2\\n".to_utf8_buffer()
 var header=PackedByteArray()
 if bytes.slice(0,magic.size())==magic:
  var length=magic.size()+8
  if bytes.size()<length or bytes.decode_s64(magic.size())<0:return {}
  header=bytes.slice(0,length)
  bytes=bytes.slice(length)
 var before=codec.dependencies(bytes,false)
 var updated=codec.rewrite_dependencies(bytes,moves)
 if updated.is_empty() or header.size()+updated.size()>4*1024*1024:return {}
 var after=codec.dependencies(updated,false)
 header.append_array(updated)
 var file=FileAccess.open(path,FileAccess.WRITE)
 if file==null or not file.store_buffer(header):return {}
 file.close()
 return {"before":before,"after":after}
func run():
 var request=JSON.parse_string(FileAccess.get_file_as_string("res://request.json"))
 if not ClassDB.class_has_method("ScriptExtension","get_native_resource_operations") or ClassDB.class_call_static("ScriptExtension","get_native_resource_operations")!=1:
  push_error("Missing native resource operations profile");get_tree().quit(1);return
 var graph_codec
 if FileAccess.file_exists("res://addons/native_dependency_stage/resource_graph.gd"):
  graph_codec=load("res://addons/native_dependency_stage/resource_graph.gd")
 metadata=MetadataLoader.new();metadata.uids=request.uids
 ResourceLoader.add_resource_format_loader(metadata,true)
 while get_editor_interface().get_resource_filesystem().is_scanning():await get_tree().process_frame
 # ResourceLoader UID lookup queries this metadata provider independently of
 # path recognition; no referenced author asset needs to be loaded or copied.
 var observations={}
 for path in request.files:
  if path.ends_with(".rustgraph"):
   var graph=rewrite_graph(graph_codec,path,request.moves)
   if graph.is_empty():push_error("Resource graph rewrite failed: "+path);get_tree().quit(1);return
   observations[path]=graph
   continue
  var before=ResourceLoader.get_dependencies(path)
  var error=ClassDB.class_call_static("ScriptExtension","rust_rename_dependencies",path,request.moves)
  if error!=OK:push_error("Native dependency rewrite failed: "+path);get_tree().quit(1);return
  if FileAccess.file_exists(String(path)+".depren"):
   push_error("Unpublished native binary candidate; rebuild the contracts-v2 editor");get_tree().quit(1);return
  observations[path]={"before":before,"after":ResourceLoader.get_dependencies(path)}
 ResourceLoader.remove_resource_format_loader(metadata)
 if metadata.loads!=0:push_error("Author resource materialization forbidden");get_tree().quit(1);return
 var file=FileAccess.open("res://result.json",FileAccess.WRITE)
 file.store_string(JSON.stringify({"files":observations,"author_loads":metadata.loads}));file.close()
 print("NATIVE_DEPENDENCY_STAGE_PASS");get_tree().quit(0)
'''

def digest(data):return hashlib.sha256(data).hexdigest()
def resource_path(project,name,kind):
 if not isinstance(name,str) or not name.startswith('res://') or '\\' in name:raise ValueError('Unsafe native transaction path')
 parts=name[6:].split('/')
 if any(not p or p.startswith('.') or p in {'target','staged','export','dist','build','node_modules'} for p in parts) or name.startswith('res://addons/rust_scripting/'):
  raise ValueError('Generated/hidden source or dependency rejected')
 if kind=='source' and not name.endswith('.rs'):raise ValueError('Expected Rust source')
 if kind=='uid' and not name.endswith('.rs.uid'):raise ValueError('Expected Rust UID sidecar')
 if kind=='dependency' and Path(name).suffix not in FORMATS|TEXT_ADAPTERS:raise ValueError('Unsupported dependency format; use Godot FileSystem')
 if kind=='settings' and name!='res://project.godot':raise ValueError('Only project.godot is a settings target')
 if kind not in {'source','uid','dependency','catalog','settings'}:raise ValueError('Unknown native transaction kind')
 path=project
 for part in parts:
  path/=part
  if path.is_symlink():raise ValueError('Symlink transaction target rejected')
 if not path.resolve().is_relative_to(project) or not path.parent.is_dir() or (path.exists() and not path.is_file()):raise ValueError('Missing directory/non-file native target')
 return path

def read(path):return path.read_bytes() if path.exists() else None
def pack(data):return base64.b64encode(data).decode('ascii') if data is not None else None
def unpack(data):
 if data is None:return None
 if not isinstance(data,str) or len(data)>MAX_BYTES*4//3+8:raise ValueError('Oversized native snapshot')
 return base64.b64decode(data,validate=True)
def source_plan(project,plan):
 if not {'before','after','moves','dependencies','uids','uid_snapshots'}.issubset(plan) or set(plan)-{'before','after','moves','dependencies','uids','uid_snapshots','deletes','settings','catalog','referrers','project_sha256'}:raise ValueError('Invalid native plan fields')
 before,after=plan['before'],plan['after'];moves=plan['moves']
 if not all(isinstance(plan[key],dict) for key in ['before','after','moves','dependencies','uids','uid_snapshots']):raise ValueError('Native plan fields must be dictionaries')
 if not all(isinstance(old,str) and isinstance(new,str) for old,new in moves.items()):raise ValueError('Invalid move paths')
 if not before or before.keys()!=after.keys() or len(before)>MAX_FILES or not (moves or plan.get('deletes')):raise ValueError('Native transaction needs exact source snapshots')
 if len(set(moves.values()))!=len(moves):raise ValueError('Ambiguous native final move destinations')
 deletes=set(plan.get('deletes',[]))
 if deletes&set(moves):raise ValueError('Source cannot be moved and deleted')
 for name in before:
  resource_path(project,name,'source')
  for text in [before[name],after[name]]:
   if text is not None and not isinstance(text,str):raise ValueError('Expected UTF-8 source or absent file')
  marked=before[name] is not None and before[name].split('\n',1)[0].strip()=='// godot-rust-script'
  if marked and name not in moves and after[name] is not None and after[name].split('\n',1)[0].strip()!='// godot-rust-script':raise ValueError('Edit cannot remove the adapter marker')
  if before[name] is not None and after[name] is None and name not in moves and name not in deletes and (marked or Path(str(resource_path(project,name,'source'))+'.uid').exists()):raise ValueError('Native adapter/UID deletion remains guarded; use Godot FileSystem')
  if read(resource_path(project,name,'source'))!=(before[name].encode() if before[name] is not None else None):raise RuntimeError('Source changed after preview: '+name)
 for old,new in moves.items():
  if old not in before or new not in before or before[old] is None or (before[new] is not None and new not in moves and new not in deletes) or (after[old] is not None and old not in moves.values()) or after[new] is None:raise ValueError('Move endpoints do not match source snapshots')
  if before[old].split('\n',1)[0].strip()=='// godot-rust-script' and after[new].split('\n',1)[0].strip()!='// godot-rust-script':raise ValueError('Move cannot remove the adapter marker')
 for name in deletes:
  if name not in before or before[name] is None or (after[name] is not None and name not in moves.values()):raise ValueError('Invalid deletion snapshot')
 for path,targets in plan.get('referrers',{}).items():
  if set(targets)&deletes and path not in deletes:raise ValueError('Deletion still has a reference: '+path)
 expected={name+'.uid' for name in set(moves)|set(moves.values())|deletes}
 if set(plan['uid_snapshots'])!=expected:raise ValueError('Missing UID preview snapshots')
 for name,value in plan['uid_snapshots'].items():
  path=resource_path(project,name,'uid');data=read(path)
  if value is not None and (not isinstance(value,str) or not UID.fullmatch(value)):raise ValueError('Malformed Rust UID')
  if data!=(value.encode() if value is not None else None):raise RuntimeError('UID changed after preview: '+name)
 for old,new in moves.items():
  if plan['uid_snapshots'][new+'.uid'] is not None and new not in moves and new not in deletes:raise ValueError('Destination UID exists; refusing overwrite')
 if len(plan['dependencies'])>MAX_FILES or len(plan['uids'])>8192:raise ValueError('Native dependency catalog exceeds budget')
 for name,expected_hash in plan['dependencies'].items():
  path=resource_path(project,name,'dependency')
  if path.is_file() and path.stat().st_size>MAX_BYTES//2:raise ValueError('Native dependency exceeds snapshot budget')
  if not path.is_file() or digest(path.read_bytes())!=expected_hash:raise RuntimeError('Dependency changed after preview: '+name)
 for name,uid in plan['uids'].items():
  resource_path(project,name,'catalog')
  if not isinstance(uid,str) or not UID.fullmatch(uid):raise ValueError('Malformed dependency UID catalog')
 total=sum(len(text.encode()) for side in ['before','after'] for text in plan[side].values() if text is not None)
 total+=sum((project/name[6:]).stat().st_size*2 for name in plan['dependencies'])
 if total>MAX_BYTES:raise ValueError('Native transaction exceeds 8 MiB snapshot budget')

def guard_format(data,name,godot):
 if name.endswith('.rustgraph'):
  # The staged vendor codec validates the full Variant document without loading
  # any source or Resource referenced by it. This is only a size guard.
  if len(data)>MAX_BYTES//2:raise ValueError('Resource graph exceeds staging budget')
  return len(data)
 if Path(name).suffix in {'.tscn','.tres'}:
  text=data.decode('utf-8');header=text.lstrip('\ufeff \t\r\n').split('\n',1)[0]
  masked=re.sub(r'"(?:\\.|[^"\\])*"','""',header)
  if not re.fullmatch(r'\[gd_(?:scene|resource)\s+[^\r\n]*\]',masked) or re.findall(r'\sformat=(\d+)(?=\s|\])',masked)!=['3']:raise ValueError('Only pinned text format 3 may be rewritten')
  return len(data)
 else:
  from binary_sources import decompress,sources
  compressed=data[:4]==b'RSCC'
  if compressed and (len(data)<16 or struct.unpack_from('<I',data,12)[0]>MAX_BYTES//2):raise ValueError('Decompressed dependency exceeds staging budget')
  raw=decompress(data,godot) if compressed else data
  if len(raw)>MAX_BYTES//2:raise ValueError('Decompressed dependency exceeds staging budget')
  sources(data,godot=godot) # Bounded storage-table validation, without object loading.
  pos=0 if compressed else 4
  if (not compressed and data[:4]!=b'RSRC') or len(raw)<pos+20 or raw[-4:]!=b'RSRC':raise ValueError('Malformed binary dependency')
  endian,real=struct.unpack_from('<II',raw,pos)
  if endian not in (0,1):raise ValueError('Unknown binary byte order')
  major,minor,version=struct.unpack_from(('>' if endian else '<')+'III',raw,pos+8)
  if major!=4 or minor>7 or version!=6:raise ValueError('Only pinned binary format 6 may be rewritten; no load/resave fallback')
  return len(raw)

def native_stage(project,plan,godot):
 result={}
 from workspace_references import rewrite_script,rust_parent,script_references
 native_files={name for name in plan['dependencies'] if Path(name).suffix in FORMATS}
 for name in set(plan['dependencies'])-native_files:
  data=(project/name[6:]).read_bytes();rewrite=rust_parent if name.endswith('.rs') else rewrite_script
  candidate=rewrite(data,name,plan['moves'])
  old=script_references(data,name);new=script_references(candidate,name)
  expected={plan['moves'].get(path,path) for path in old}
  if new!=expected:raise ValueError('Unsupported script reference requires explicit editor text edits: '+name)
  result[name]=candidate
 with tempfile.TemporaryDirectory(prefix='rust-native-dependency-stage-') as temporary:
  root=Path(temporary);plugin=root/'addons/native_dependency_stage';plugin.mkdir(parents=True)
  plugin.joinpath('plugin.gd').write_text(STAGE_PLUGIN, encoding='utf-8');plugin.joinpath('plugin.cfg').write_text('[plugin]\nname="Native dependency stage"\nscript="plugin.gd"\n', encoding='utf-8')
  if any(name.endswith('.rustgraph') for name in native_files):
   shutil.copyfile(Path(__file__).resolve().parents[1]/'resource_graph.gd',plugin/'resource_graph.gd')
  root.joinpath('project.godot').write_text('config_version=5\n[editor_plugins]\nenabled=PackedStringArray("res://addons/native_dependency_stage/plugin.cfg")\n', encoding='utf-8')
  expanded=0
  for name in sorted(native_files):
   data=(project/name[6:]).read_bytes();expanded+=guard_format(data,name,godot)
   if expanded*2>MAX_BYTES:raise ValueError('Expanded dependencies exceed staging budget')
   target=root/name[6:];target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
  uids=plan['uids'].copy()
  for old in plan['moves']:uids.pop(old,None)
  for old,new in plan['moves'].items():
   uid=plan['uid_snapshots'][old+'.uid']
   if uid is not None:uids[new]=uid.strip()
  root.joinpath('request.json').write_text(json.dumps({'files':sorted(native_files),'moves':plan['moves'],'uids':uids}), encoding='utf-8')
  from workspace_control import run as controlled_run
  output=controlled_run([godot,'--headless','--editor','--path',str(root)],capture_output=True,text=True,timeout=45)
  combined=output.stdout+output.stderr
  if output.returncode or '\nERROR:' in combined or 'SCRIPT ERROR:' in combined or not root.joinpath('result.json').is_file():raise RuntimeError('Isolated native rewrite failed before publication: '+(output.stdout+output.stderr)[-3000:])
  observed=json.loads(root.joinpath('result.json').read_text(encoding='utf-8'))
  if observed.get('author_loads')!=0 or set(observed.get('files',{}))!=native_files:raise RuntimeError('Incomplete/native unsafe staging result')
  for name,observations in observed['files'].items():
   # Native metadata includes UID::type::fallback. Compare the full dependency
   # multiset, preserving identity/type and changing only declared file paths.
   # A permutation has different path->identity maps on each side.
   # Reusing the final map for old path-only references would swap identities.
   before_uids=plan['uids'];after_uids=before_uids.copy()
   for old in plan['moves']:after_uids.pop(old,None)
   for old,new in plan['moves'].items():
    uid=plan['uid_snapshots'][old+'.uid']
    if uid is not None:after_uids[new]=uid.strip()
   def normalized(item,forward):
    return dependency_identity(item,name,plan['moves'],before_uids if forward else after_uids,forward)
   from collections import Counter
   old_explicit=Counter(x.split('::')[0] for x in observations['before'] if x.startswith('uid://'))
   new_explicit=Counter(x.split('::')[0] for x in observations['after'] if x.startswith('uid://'))
   if old_explicit-new_explicit or sorted(normalized(x,True) for x in observations['before'])!=sorted(normalized(x,False) for x in observations['after']):raise RuntimeError('Native dependency identities/paths were not preserved: '+name+'; before='+repr(observations['before'])+'; after='+repr(observations['after']))
   candidate=(root/name[6:]).read_bytes()
   guard_format(candidate,name,godot)
   result[name]=candidate
 return result

def dependency_identity(item,container,moves,uids,forward):
 import posixpath
 values=item.split('::');explicit=values[0] if values[0].startswith('uid://') else None
 position=2 if explicit is not None else 0
 if position>=len(values):raise ValueError('Native dependency lacks fallback path')
 path=values[position]
 if not path.startswith('res://'):path='res://'+posixpath.normpath(posixpath.join(str(Path(container[6:]).parent),path))
 identity=explicit or uids.get(path,'')
 if forward:path=moves.get(path,path)
 return (path,identity)

def storage(project):
 path=project
 for part in ['.godot','rust_scripting','native-workspace-transactions']:
  path/=part
  if path.is_symlink():raise ValueError('Native journal directory cannot be a symlink')
  path.mkdir(exist_ok=True)
 return path

def save(path,record):atomic_bytes(path,(json.dumps(record,sort_keys=True)+'\n').encode())
def validate_record(project,record):
 if record.get('schema')!=2 or record.get('kind')!='native-workspace' or not isinstance(record.get('files'),dict) or not 0<len(record['files'])<=MAX_FILES*3:raise ValueError('Invalid native workspace journal')
 if digest(json.dumps(record['files'],sort_keys=True).encode())!=record.get('sha256'):raise ValueError('Native workspace journal integrity failure')
 size=0
 for name,row in record['files'].items():
  resource_path(project,name,row['kind'])
  if row['kind'] not in {'source','uid','dependency','settings'} or set(row) not in [{'kind','before','after','mode'},{'kind','before','after','mode','after_mode'}] or type(row['mode']) is not int or not 0<=row['mode']<=0o777:raise ValueError('Invalid native file mode/snapshot')
  if 'after_mode' in row and (type(row['after_mode']) is not int or not 0<=row['after_mode']<=0o777):raise ValueError('Invalid target file mode')
  for side in ['before','after']:
   data=unpack(row[side]);size+=len(data) if data else 0
 if size>MAX_BYTES:raise ValueError('Native journal exceeds snapshot budget')
 if 'res://project.godot' in record['files']:
  from workspace_references import validate_settings_delta
  row=record['files']['res://project.godot'];validate_settings_delta(unpack(row['before']),unpack(row['after']),record.get('settings',{}))
def actual(project,name,row):return read(resource_path(project,name,row['kind']))
def publish(project,name,row,side):
 path=resource_path(project,name,row['kind']);data=unpack(row[side])
 if data is None:path.unlink(missing_ok=True);sync_directory(path.parent)
 else:atomic_bytes(path,data);path.chmod(row.get('after_mode',row['mode']) if side=='after' else row['mode'])
def matches(project,files,side):return all(actual(project,name,row)==unpack(row[side]) for name,row in files.items())
def restore(project,record,side):
 for name,row in record['files'].items():
  if actual(project,name,row) not in [unpack(row['before']),unpack(row['after'])]:raise RuntimeError('Native recovery conflict; files and journal retained: '+name)
 for name,row in record['files'].items():
  if actual(project,name,row)!=unpack(row[side]):publish(project,name,row,side)
def legacy_guard(project,identity,create=False):
 if not re.fullmatch("[a-f0-9]{32}",identity):raise ValueError("Invalid native journal identity")
 # Older plugin builders only understand the original journal directory. A
 # pending marker makes those versions fail closed instead of ignoring a
 # half-published native transaction during a downgrade.
 root=project/'.godot/rust_scripting/workspace-transactions'
 if root.is_symlink():raise ValueError('Legacy journal directory cannot be a symlink')
 root.mkdir(exist_ok=True)
 path=root/('native-pending-'+identity+'.json')
 value={'schema':2,'kind':'native-workspace-pending','state':'applying','transaction':identity}
 if path.is_symlink() or (path.exists() and json.loads(path.read_text(encoding='utf-8'))!=value):raise RuntimeError('Native compatibility guard changed; preserved')
 if create:save(path,value)
 else:path.unlink(missing_ok=True)

def transition(project,path,record,side):
 previous='after' if side=='before' else 'before'
 validate_record(project,record)
 if not matches(project,record['files'],previous):raise RuntimeError('Native workspace files changed; no transaction applied')
 record.update(state='applying',rollback_to=previous);save(path,record);legacy_guard(project,path.stem,True)
 try:
  for name,row in record['files'].items():
   if actual(project,name,row)!=unpack(row[previous]):raise RuntimeError('File changed during publication: '+name)
   if actual(project,name,row)!=unpack(row[side]):publish(project,name,row,side)
  record['state']='undone' if side=='before' else 'applied';save(path,record);legacy_guard(project,path.stem)
 except BaseException:
  try:restore(project,record,previous);record['state']='undone' if previous=='before' else 'applied';save(path,record);legacy_guard(project,path.stem)
  except BaseException:record['state']='recovery-conflict';save(path,record)
  raise

def build_record(project,plan,godot):
 project=project.resolve();source_plan(project,plan)
 files={}
 def add(name,kind,before,after):
  path=resource_path(project,name,kind);files[name]={'kind':kind,'before':pack(before),'after':pack(after),'mode':stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o644}
 for name in plan['before']:add(name,'source',plan['before'][name].encode() if plan['before'][name] is not None else None,plan['after'][name].encode() if plan['after'][name] is not None else None)
 uid_after=plan['uid_snapshots'].copy()
 for old in set(plan['moves'])|set(plan.get('deletes',[])):uid_after[old+'.uid']=None
 for old,new in plan['moves'].items():uid_after[new+'.uid']=plan['uid_snapshots'][old+'.uid']
 for name,before in plan['uid_snapshots'].items():add(name,'uid',before.encode() if before is not None else None,uid_after[name].encode() if uid_after[name] is not None else None)
 for old,new in plan['moves'].items():
  files[new]['after_mode']=files[old]['mode'];files[new+'.uid']['after_mode']=files[old+'.uid']['mode']
 for name,after in native_stage(project,plan,godot).items():
  before=(project/name[6:]).read_bytes()
  if digest(before)!=plan['dependencies'][name]:raise RuntimeError('Dependency changed during native staging: '+name)
  destination=plan['moves'].get(name,name)
  if name in files:
   from workspace_references import rust_parent
   merged=rust_parent(unpack(files[destination]['after']),destination,plan['moves'])
   files[destination]['after']=pack(merged)
  else:add(name,'dependency',before,after)
 if plan.get('settings'):
  from workspace_references import rewrite_autoloads
  before=(project/'project.godot').read_bytes();add('res://project.godot','settings',before,rewrite_autoloads(before,plan['settings']))
 # Repeat every preview guard after the isolated process, before journal/disk writes.
 source_plan(project,plan)
 record={'schema':2,'kind':'native-workspace','state':'prepared','files':files,'moves':plan['moves'],'settings':plan.get('settings',{}),'sha256':digest(json.dumps(files,sort_keys=True).encode())}
 validate_record(project,record)
 return record

def apply(project,plan,godot):
 record=build_record(project,plan,godot);root=storage(project);identity=uuid.uuid4().hex;path=root/(identity+'.json')
 if len(list(root.glob('*.json')))>=64 or sum(p.stat().st_size for p in root.glob('*.json'))+len(json.dumps(record).encode())>32*1024*1024:raise RuntimeError('Native workspace journal retention limit reached')
 transition(project,path,record,'after');return identity

def load(project,identity):
 if not re.fullmatch('[a-f0-9]{32}',identity):raise ValueError('Invalid native transaction identity')
 path=storage(project)/(identity+'.json')
 if path.is_symlink():raise ValueError('Native journal symlink rejected')
 record=json.loads(path.read_text(encoding='utf-8'));validate_record(project,record);return path,record

def change(project,identity,side):
 path,record=load(project,identity)
 if record['state']!=('applied' if side=='before' else 'undone'):raise RuntimeError('Unexpected native workspace state')
 transition(project,path,record,side)

def recover(project):
 result=[];root=storage(project)
 for path in sorted(root.glob('*.json')):
  if path.is_symlink():raise ValueError('Native journal symlink rejected')
  record=json.loads(path.read_text(encoding='utf-8'))
  if record.get('state') in ['applied','undone']:
   legacy_guard(project,path.stem);continue
  validate_record(project,record)
  if record.get('state') not in ['applying','recovery-conflict']:raise ValueError('Unknown pending native workspace state')
  try:restore(project,record,record['rollback_to'])
  except BaseException:record['state']='recovery-conflict';save(path,record);raise
  record['state']='undone' if record['rollback_to']=='before' else 'applied';save(path,record);legacy_guard(project,path.stem);result.append(path.stem)
 return result
