"""Prepare off the UI thread; publish only from a revalidated, short locked commit."""
from __future__ import annotations
import argparse,copy,hashlib,json,os,re,stat,time,uuid
from pathlib import Path
import native_workspace_transaction as native
import workspace_transaction as legacy
from workspace_control import check,Cancelled,birth
from library_transaction import atomic_bytes

def folder(project):
 root=project
 for part in ['.godot','rust_scripting','workspace-prepared']:
  root/=part
  if root.is_symlink():raise ValueError('Prepared workspace storage cannot be a symlink')
  root.mkdir(exist_ok=True)
 return root

def ticket_path(project,identity):
 if not re.fullmatch('[a-f0-9]{32}',identity):raise ValueError('Invalid prepared transaction identity')
 path=folder(project)/(identity+'.json')
 if path.is_symlink():raise ValueError('Prepared transaction cannot be a symlink')
 return path

def encoded(value):return json.dumps(value,sort_keys=True,ensure_ascii=False).encode()
def seal(value):return hashlib.sha256(encoded(value)).hexdigest()
def save_ticket(project,identity,value):
 path=ticket_path(project,identity)
 if path.exists():raise ValueError('Prepared transaction already exists')
 if len(list(path.parent.glob('*.json')))>=16:raise RuntimeError('Too many prepared operations; cancel or discard previous preparations')
 payload={'payload':value,'sha256':seal(value)};atomic_bytes(path,encoded(payload))

def load_ticket(project,identity):
 value=json.loads(ticket_path(project,identity).read_text(encoding='utf-8'));payload=value['payload']
 if seal(payload)!=value['sha256'] or payload.get('id')!=identity:raise ValueError('Prepared transaction integrity failure')
 if payload['expires']<time.time():raise RuntimeError('Prepared operation expired; request it again')
 return payload

CATALOG_SUFFIXES=native.FORMATS|native.TEXT_ADAPTERS
def discover(project):
 result=set()
 for current,dirs,files in os.walk(project,followlinks=False):
  parent=Path(current)
  dirs[:]=[name for name in dirs if not name.startswith('.') and name not in {'target','staged','export','dist','build','node_modules'} and not (parent/name).is_symlink() and not (parent/name/'.gdignore').exists() and parent/name!=project/'addons/rust_scripting']
  for name in files:
   path=parent/name
   if not name.startswith('.') and path.suffix in CATALOG_SUFFIXES:
    if path.is_symlink():raise ValueError('Catalog contains a symlink')
    result.add('res://'+path.relative_to(project).as_posix())
 return result

def file_stat(path):
 stat=path.stat();return [stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_mode]

def capture_catalog(project,plan):
 catalog=plan.get('catalog')
 if catalog is None:return None
 if discover(project)!=set(catalog):raise RuntimeError('Project reference catalog changed; request the operation again')
 result={}
 for name,expected in catalog.items():
  check();path=native.resource_path(project,name,'catalog');before=file_stat(path)
  if native.digest(path.read_bytes())!=expected or before!=file_stat(path):raise RuntimeError('Reference catalog changed during preparation: '+name)
  result[name]=before
 if plan.get('project_sha256'):
  path=project/'project.godot';before=file_stat(path)
  if path.is_symlink() or native.digest(path.read_bytes())!=plan['project_sha256'] or before!=file_stat(path):raise RuntimeError('Project Settings changed during preparation')
  result['res://project.godot']=before
 return result

def check_catalog(project,snapshot):
 if snapshot is None:return
 if discover(project)!=(set(snapshot)-{'res://project.godot'}):raise RuntimeError('Files added/removed during preparation; references must be analyzed again')
 for name,expected in snapshot.items():
  if file_stat(native.resource_path(project,name,'catalog'))!=expected:raise RuntimeError('Reference catalog changed during preparation: '+name)

def complete_text_references(project,plan):
 from workspace_references import script_references
 destinations=set(plan['moves'])|set(plan.get('deletes',[]))
 uid_paths={uid.strip():path for path,uid in plan['uids'].items()}
 for name in plan.get('catalog',{}):
  if Path(name).suffix not in native.TEXT_ADAPTERS:continue
  check();path=native.resource_path(project,name,'catalog')
  if path.stat().st_size>native.MAX_BYTES//2:raise ValueError('Script reference scan exceeds bounded file budget: '+name)
  data=path.read_bytes()
  targets={uid_paths.get(value,value) for value in script_references(data,name)}&destinations
  if not targets:continue
  plan.setdefault('referrers',{})[name]=sorted(targets)
  if name in plan.get('deletes',[]):continue
  if targets&set(plan.get('deletes',[])):raise ValueError('Deletion still has a script reference: '+name)
  plan['dependencies'][name]=native.digest(data)

def prepare(project,request,godot,identity,owner=None,request_hash=None):
 check();request_hash=request_hash or seal(request);plan=copy.deepcopy(request['plan']);is_native=request['native'];catalog=capture_catalog(project,plan) if is_native else None
 if type(is_native) is not bool:raise ValueError('Invalid preparation backend')
 if is_native:
  complete_text_references(project,plan)
  record=native.build_record(project,plan,godot)
 else:
  legacy.check_plan(project,plan)
  files={}
  for name,text in plan['before'].items():
   file=legacy.target(project,name);after=plan['after'][name]
   files[name]={'kind':'source','before':native.pack(text.encode() if text is not None else None),'after':native.pack(after.encode() if after is not None else None),'mode':stat.S_IMODE(file.stat().st_mode) if file.exists() else 0o644}
  record={'schema':2,'kind':'native-workspace','state':'prepared','files':files,'moves':request.get('moves',{}),'sha256':native.digest(json.dumps(files,sort_keys=True).encode())}
 native.validate_record(project,record);check()
 payload={'id':identity,'native':is_native,'plan':plan,'record':record,'catalog_stat':catalog,'request_sha256':request_hash,'owner':owner,'expires':time.time()+300}
 save_ticket(project,identity,payload)
 try:check()
 except BaseException:discard(project,identity);raise
 return identity

def commit(project,identity,request_hash):
 ticket=load_ticket(project,identity)
 if ticket['request_sha256']!=request_hash:raise RuntimeError('Prepared operation does not match this request')
 owner=ticket.get('owner')
 if owner and birth(owner['pid'])!=owner['birth']:raise Cancelled('Editor session ended; prepared operation discarded')
 check_catalog(project,ticket.get('catalog_stat'))
 if ticket['native']:native.source_plan(project,ticket['plan'])
 else:
  legacy.check_plan(project,ticket['plan'])
  if not legacy.matches(project,ticket['plan']['before']):raise RuntimeError('Files changed during preparation')
 record=ticket['record'];native.validate_record(project,record)
 if not native.matches(project,record['files'],'before'):raise RuntimeError('Files/UIDs/dependencies changed during preparation')
 root=native.storage(project);path=root/(identity+'.json')
 if path.exists():raise RuntimeError('Prepared operation already committed')
 if len(list(root.glob('*.json')))>=64 or sum(p.stat().st_size for p in root.glob('*.json'))+len(encoded(record))>32*1024*1024:raise RuntimeError('Workspace history retention limit reached')
 native.transition(project,path,record,'after');ticket_path(project,identity).unlink();return identity

def discard(project,identity):ticket_path(project,identity).unlink(missing_ok=True)

def cleanup_prepared(project):
 root=folder(project)
 for path in root.glob('*.json'):
  if path.is_symlink():raise ValueError('Prepared journal cannot be a symlink')
  value=json.loads(path.read_text(encoding='utf-8'));payload=value.get('payload',{})
  if value.get('sha256')!=seal(payload):raise ValueError('Prepared journal integrity failure')
  owner=payload.get('owner')
  if payload.get('expires',0)<time.time() or (owner and birth(owner['pid'])!=owner['birth']):path.unlink()

def main():
 p=argparse.ArgumentParser();p.add_argument('--project',required=True,type=Path);p.add_argument('--action',choices=['prepare','commit','discard'],required=True);p.add_argument('--request',type=Path);p.add_argument('--identity',required=True);p.add_argument('--request-sha256');p.add_argument('--godot');p.add_argument('--cancel-file',type=Path);p.add_argument('--owner-pid',type=int);a=p.parse_args();project=a.project.resolve()
 try:
  if a.action=='prepare':
   if not a.request or a.request.is_symlink() or a.request.stat().st_size>24*1024*1024:raise ValueError('Invalid workspace preparation request')
   stamp=birth(a.owner_pid) if a.owner_pid else None
   if a.owner_pid and stamp is None:raise Cancelled('Editor already closed')
   if a.cancel_file:
    os.environ.update(RUST_WORKSPACE_CANCEL_FILE=str(a.cancel_file),RUST_WORKSPACE_OWNER_PID=str(a.owner_pid),RUST_WORKSPACE_OWNER_BIRTH=stamp or '',RUST_WORKSPACE_DEADLINE=str(time.monotonic()+120))
   from build_editor import file_lock
   with file_lock(project/'.godot/rust_scripting/.build-editor.lock',wait=False):legacy.recover(project)
   request=json.loads(a.request.read_text(encoding='utf-8'));identity=prepare(project,request,a.godot,a.identity,{'pid':a.owner_pid,'birth':stamp} if stamp else None,hashlib.sha256(a.request.read_bytes()).hexdigest())
  elif a.action=='discard':discard(project,a.identity);identity=a.identity
  else:
   from build_editor import file_lock
   with file_lock(project/'.godot/rust_scripting/.build-editor.lock',wait=False):identity=commit(project,a.identity,a.request_sha256)
  updates={};before_updates={}
  if a.action=='commit':
   _,record=native.load(project,identity)
   for name,row in record['files'].items():
    if row['kind']=='source' or Path(name).suffix in {'.gd','.gdshader','.gdshaderinc'}:
     data=native.unpack(row['after']);updates[name]=data.decode('utf-8') if data is not None else None
     data=native.unpack(row['before']);before_updates[name]=data.decode('utf-8') if data is not None else None
  print(json.dumps({'status':'ok','transaction':identity,'text_updates':updates,'text_before':before_updates}));return 0
 except Cancelled as error:
  discard(project,a.identity);print(json.dumps({'status':'cancelled','error':str(error)}));return 2
 except Exception as error:
  print(json.dumps({'status':'error','error':str(error)}));return 1
if __name__=='__main__':raise SystemExit(main())
