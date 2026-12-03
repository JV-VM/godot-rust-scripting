#!/usr/bin/env python3
"""Pinned standalone CodeLLDB SDK for native DAP tests; no VS Code installation needed."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import stat
import urllib.request
import zipfile

VERSION='1.12.3'
ASSETS={
 ('Windows','AMD64'):('codelldb-win32-x64.vsix','a916e509308dac817732f63ca604a8b93ed29cd16f38a2fa9f0b64ed58e8f51a'),
 ('Darwin','arm64'):('codelldb-darwin-arm64.vsix','2f114a990e1b368dd1dbd33c80c0e719767af2d228391ec0df0571c957f9ac91'),
 ('Linux','x86_64'):('codelldb-linux-x64.vsix','1cd7f386598022b51a5b93b9ffa23e812b23f519cfe1833384ec4bef4bfd1be1')}

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True);a=p.parse_args();root=a.output.resolve();root.mkdir(parents=True,exist_ok=True)
 name,expected=ASSETS[(platform.system(),platform.machine())];archive=root/name
 if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest()!=expected:urllib.request.urlretrieve('https://github.com/vadimcn/codelldb/releases/download/v'+VERSION+'/'+name,archive)
 if hashlib.sha256(archive.read_bytes()).hexdigest()!=expected:raise RuntimeError('CodeLLDB SDK hash mismatch')
 with zipfile.ZipFile(archive) as z:
  for info in z.infolist():
   target=root/info.filename
   if not target.resolve().is_relative_to(root):raise RuntimeError('Unsafe debugger archive entry')
   mode=info.external_attr>>16
   if stat.S_ISLNK(mode):
    link=z.read(info).decode();target.parent.mkdir(parents=True,exist_ok=True)
    if not (target.parent/link).resolve().is_relative_to(root):raise RuntimeError('Debugger symlink escapes SDK')
    if not target.exists() and not target.is_symlink():target.symlink_to(link)
   else:
    z.extract(info,root)
    if target.is_file() and os.name!='nt':target.chmod(mode&0o777 or 0o644)
 adapter=root/'extension/adapter'/('codelldb.exe' if os.name=='nt' else 'codelldb')
 if not adapter.is_file():raise RuntimeError('Pinned debugger executable missing')
 (root/'debugger-sdk.json').write_text(json.dumps({'version':VERSION,'sha256':expected,'asset':name,'adapter':str(adapter),'host':platform.platform()},indent=2)+'\n', encoding='utf-8')
 if os.environ.get('GITHUB_ENV'):
  with open(os.environ['GITHUB_ENV'],'a',encoding='utf-8') as f:f.write('RUST_SCRIPTING_LLDB='+str(adapter)+'\n')
 print(adapter)
if __name__=='__main__':main()
