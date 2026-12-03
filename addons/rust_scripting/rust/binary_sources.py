"""Bounded, non-executing RustScript source discovery in Godot 4.7 binary resources.

Format reference: Godot 4.7.2 core/io/resource_format_binary.cpp (format 6).
No resources, external dependencies, user scripts or extension libraries are loaded.
Compressed blocks use only PackedByteArray.decompress in an isolated empty project.
"""
from __future__ import annotations
import argparse, base64, json, os, shutil, struct, subprocess, sys, tempfile
from pathlib import Path

MAX_BYTES=64*1024*1024
MAX_SOURCE=2*1024*1024
MAX_ITEMS=1_000_000
MAX_CODEC_BLOCKS=65_536
DECOMPRESS=r'''extends SceneTree
func _initialize():
    var args=OS.get_cmdline_user_args()
    var request=JSON.parse_string(FileAccess.get_file_as_string(args[0]))
    var output=[]
    for block in request:
        if int(block.size)==0:output.append("");continue
        var bytes=Marshalls.base64_to_raw(block.data)
        var result:PackedByteArray=bytes.decompress(int(block.size),int(block.mode))
        if result.size()!=int(block.size):quit(1);return
        output.append(Marshalls.raw_to_base64(result))
    FileAccess.open(args[1],FileAccess.WRITE).store_string(JSON.stringify(output))
    quit(0)
'''

class Reader:
    def __init__(self,data:bytes):
        self.data=data;self.pos=0;self.end=len(data);self.order='<';self.real=4;self.strings=[];self.steps=MAX_ITEMS
    def take(self,n):
        if n<0 or n>self.end-self.pos:raise ValueError('Truncated/out-of-bounds Godot binary resource')
        result=self.data[self.pos:self.pos+n];self.pos+=n;return result
    def skip(self,n):
        if n<0 or n>self.end-self.pos:raise ValueError('Truncated/out-of-bounds Godot binary resource')
        self.pos+=n
    def u16(self):return struct.unpack(self.order+'H',self.take(2))[0]
    def u32(self):return struct.unpack(self.order+'I',self.take(4))[0]
    def u64(self):return struct.unpack(self.order+'Q',self.take(8))[0]
    def count(self,minimum=4):
        n=self.u32()
        if n>MAX_ITEMS or n*minimum>self.end-self.pos:raise ValueError('Invalid binary resource item count')
        return n
    def string(self):
        n=self.u32()
        if n>MAX_BYTES:raise ValueError('Binary resource string exceeds budget')
        data=self.take(n)
        # Godot writes a terminator; inline string IDs may omit it.
        return data.removesuffix(b'\0').decode('utf-8')
    def name(self):
        n=self.u32()
        if n&0x80000000:return self.take(n&0x7fffffff).removesuffix(b'\0').decode('utf-8')
        if n>=len(self.strings):raise ValueError('Invalid Godot binary property/string index')
        return self.strings[n]
    def variant(self,depth=0,want_string=False):
        self.steps-=1
        if depth>64 or self.steps<0:raise ValueError('Binary resource nesting/work budget exceeded')
        kind=self.u32()
        if want_string:
            if kind!=5:raise ValueError('RustScript source property is not a String')
            value=self.string()
            if len(value.encode())>MAX_SOURCE:raise ValueError('Embedded Rust source exceeds 2 MiB')
            return value
        fixed={1:0,2:4,3:4,4:self.real,40:8,41:8,10:2*self.real,11:4*self.real,
               12:3*self.real,13:4*self.real,14:4*self.real,15:6*self.real,16:9*self.real,
               17:12*self.real,18:6*self.real,20:16,23:4,42:0,43:0,45:8,46:16,
               47:12,50:4*self.real,51:16,52:16*self.real}
        if kind in fixed:self.skip(fixed[kind])
        elif kind in (5,44):self.string()
        elif kind==22:
            names=self.u16();subs=self.u16()&0x7fff
            for _ in range(names+subs):self.name()
        elif kind==24:
            subtype=self.u32()
            if subtype in (2,3):self.skip(4)
            elif subtype==1:self.string();self.string()
            elif subtype!=0:raise ValueError('Unknown binary resource object reference')
        elif kind in (26,30):
            n=self.u32()&0x7fffffff;count=n*(2 if kind==26 else 1)
            if count>MAX_ITEMS or count*4>self.end-self.pos:raise ValueError('Invalid binary container count')
            for _ in range(count):self.variant(depth+1)
        elif kind==34:
            for _ in range(self.count()):self.string()
        elif kind in (31,32,33,35,36,37,48,49,53):
            n=self.count(1);size={31:1,32:4,33:4,35:3*self.real,36:16,37:2*self.real,48:8,49:8,53:4*self.real}[kind]
            self.skip(n*size)
            if kind==31:self.skip((-n)%4)
        else:raise ValueError('Unsupported binary Variant tag: '+str(kind))
        return None

def decompress(data:bytes,godot:str|None=None)->bytes:
    if len(data)<20:raise ValueError('Truncated compressed resource header')
    mode,block_size,total=struct.unpack_from('<III',data,4)
    if mode>4 or not 0<block_size<=MAX_BYTES or total>MAX_BYTES:raise ValueError('Compressed resource exceeds format/budget limits')
    count=total//block_size+1
    if count>MAX_CODEC_BLOCKS or 16+4*count>len(data):raise ValueError('Invalid compressed block table')
    sizes=struct.unpack_from('<'+'I'*count,data,16);offset=16+4*count;blocks=[]
    for i,size in enumerate(sizes):
        expected=block_size if i<count-1 else total%block_size
        if offset+size>len(data)-4:raise ValueError('Truncated compressed resource block')
        blocks.append({'mode':mode,'size':expected,'data':base64.b64encode(data[offset:offset+size]).decode('ascii')});offset+=size
    if offset!=len(data)-4 or data[-4:]!=b'RSCC':raise ValueError('Invalid compressed resource trailer')
    executable=godot or os.environ.get('GODOT_BIN') or shutil.which('godot') or shutil.which('godot4')
    if not executable:raise ValueError('Set GODOT_BIN for bounded compressed .res/.scn source discovery')
    with tempfile.TemporaryDirectory(prefix='rust-binary-codec-') as directory:
        root=Path(directory);(root/'project.godot').write_text('config_version=5\n', encoding='utf-8')
        (root/'decode.gd').write_text(DECOMPRESS, encoding='utf-8');(root/'request.json').write_text(json.dumps(blocks), encoding='utf-8')
        from workspace_control import run as controlled_run
        result=controlled_run([executable,'--headless','--path',str(root),'--script','res://decode.gd','--',str(root/'request.json'),str(root/'result.json')],capture_output=True,text=True,timeout=30)
        if result.returncode or not (root/'result.json').is_file():raise ValueError('Isolated Godot binary codec failed: '+(result.stdout+result.stderr)[-1500:])
        output=json.loads((root/'result.json').read_text(encoding='utf-8'))
        if not isinstance(output,list) or len(output)!=len(blocks):raise ValueError('Invalid binary codec result')
        decoded=[]
        for block,text in zip(blocks,output):
            value=base64.b64decode(text,validate=True)
            if len(value)!=block['size']:raise ValueError('Binary codec size mismatch')
            decoded.append(value)
        return b''.join(decoded)

def sources(data:bytes,*,godot:str|None=None)->list[tuple[str,str]]:
    if len(data)>MAX_BYTES:raise ValueError('Binary resource exceeds 64 MiB discovery budget')
    compressed=data[:4]==b'RSCC'
    if compressed:data=decompress(data,godot)
    elif data[:4]!=b'RSRC':raise ValueError('Unrecognized Godot binary resource header')
    if data[-4:]!=b'RSRC':raise ValueError('Invalid binary resource trailer')
    r=Reader(data);r.pos=0 if compressed else 4
    endian=r.u32();r.u32()
    if endian not in (0,1):raise ValueError('Invalid binary byte order')
    r.order='>' if endian else '<'
    major=r.u32();minor=r.u32();version=r.u32()
    if major!=4 or minor>7 or not 3<=version<=6:raise ValueError('Binary source reader requires Godot 4.x formats 3 through 6, through 4.7')
    r.string();r.u64();flags=r.u32();r.u64()
    if flags&~15:raise ValueError('Unknown binary resource flags')
    r.real=8 if flags&4 else 4
    if flags&8:r.string()
    r.skip(11*4)
    r.strings=[r.string() for _ in range(r.count())]
    for _ in range(r.count()):
        r.string();r.string()
        if flags&2:r.u64()
    resources=[(r.string(),r.u64()) for _ in range(r.count(12))]
    start=r.pos;offsets=[offset for _,offset in resources]
    if len(set(offsets))!=len(offsets) or any(offset<start or offset>=len(data)-4 for offset in offsets):raise ValueError('Invalid/overlapping binary resource offsets')
    ordered=sorted(offsets)+[len(data)-4];ends=dict(zip(ordered,ordered[1:]));result=[]
    for i,(path,offset) in enumerate(resources):
        r.pos=offset;r.end=ends[offset]
        if r.string()!='RustScript':continue
        found=None
        for _ in range(r.count(8)):
            name=r.name();source=r.variant(want_string=name in ('rust_source_code','source_code'))
            if source is not None:
                if found is not None:raise ValueError('Duplicate Rust source storage property')
                found=source
        if found is not None and found.split('\n',1)[0].strip()=='// godot-rust-script':
            identity='' if i==len(resources)-1 else path.removeprefix('local://')
            if i!=len(resources)-1 and (not path.startswith('local://') or not identity or any(c in identity for c in '/\\:')):raise ValueError('Unsafe embedded Rust scene ID')
            result.append((identity,found))
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--file',type=Path);a=p.parse_args()
    paths=[a.file] if a.file else [Path(path) for path in json.load(sys.stdin)]
    result={}
    for path in paths:
        if path.stat().st_size>MAX_BYTES:raise ValueError(str(path)+': binary resource exceeds 64 MiB discovery budget')
        result[str(path)]=sources(path.read_bytes())
    # ASCII escapes keep stdout decodable under any console code page (cp1252 on Windows).
    print(json.dumps(result))
if __name__=='__main__':main()
