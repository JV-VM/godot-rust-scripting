"""Small lexical adapters: edit only reference literals and owned autoload values."""
from __future__ import annotations
import json,posixpath,re

def strings_and_words(source,comments="#"):
 i=0
 while i<len(source):
  c=source[i]
  if c.isspace():i+=1;continue
  if c in comments:
   end=source.find('\n',i);i=len(source) if end<0 else end;continue
  if c in '\"\'':
   start=i;quote=c*3 if source.startswith(c*3,i) else c;i+=len(quote);chars=[]
   while i<len(source) and not source.startswith(quote,i):
    if source[i]=='\\':
     i+=1
     if i>=len(source):raise ValueError('Unterminated source escape')
     escape=source[i];table={'n':'\n','r':'\r','t':'\t','b':'\b','f':'\f','v':'\v','a':'\a','0':'\0','\\':'\\','\"':'\"',"'":"'"}
     if escape in ('u','U'):
      count=4 if escape=='u' else 6;text=source[i+1:i+1+count]
      if len(text)!=count or not re.fullmatch('[0-9a-fA-F]+',text):raise ValueError('Invalid source Unicode escape')
      chars.append(chr(int(text,16)));i+=count
     elif escape in table:chars.append(table[escape])
     else:raise ValueError('Unsupported source escape; use native editor refactor')
    else:chars.append(source[i])
    i+=1
   if i>=len(source):raise ValueError('Unterminated source literal')
   i+=len(quote);yield ('string',start,i,''.join(chars));continue
  word=re.match(r'[A-Za-z_][A-Za-z_0-9]*',source[i:])
  if word:
   end=i+len(word[0]);yield ('word',i,end,word[0]);i=end
  else:yield ('symbol',i,i+1,c);i+=1

def absolute(container,path):
 return path if path.startswith(('res://','uid://')) else 'res://'+posixpath.normpath(posixpath.join(str(posixpath.dirname(container[6:])),path))

def shader_literals(source):
 # Preserve offsets while masking C-style comments; comment tokens in a string
 # are left intact. Both reference discovery and rewriting use this scanner.
 masked=list(source);i=0
 while i<len(source):
  if source[i]=='"':
   i+=1
   while i<len(source):
    if source[i]=='\\':i+=2;continue
    if source[i]=='"':i+=1;break
    i+=1
  elif source.startswith('//',i):
   end=source.find('\n',i);end=len(source) if end<0 else end
   for j in range(i,end):masked[j]=' '
   i=end
  elif source.startswith('/*',i):
   end=source.find('*/',i+2)
   if end<0:raise ValueError('Unterminated shader comment')
   end+=2
   for j in range(i,end):
    if source[j]!='\n':masked[j]=' '
   i=end
  else:i+=1
 for match in re.finditer(r'(?m)^\s*#include\s+("(?:\\.|[^"\\])*")',''.join(masked)):
  yield match.start(1),match.end(1),json.loads(match.group(1))

def rewrite_script(data,container,moves):
 source=data.decode('utf-8')
 if container.endswith(('.gdshader','.gdshaderinc')):
  edits=[(start,end,json.dumps(moves[absolute(container,literal)],ensure_ascii=False)) for start,end,literal in shader_literals(source) if absolute(container,literal) in moves]
  for start,end,text in reversed(edits):source=source[:start]+text+source[end:]
  return source.encode()
 tokens=list(strings_and_words(source));edits=[]
 for index,token in enumerate(tokens):
  if token[0]!='string':continue
  previous=tokens[index-1][3] if index else ''
  method=tokens[index-2][3] if index>1 else ''
  if previous!='extends' and not (previous=='(' and method in ['preload','load','load_threaded_request','exists','get_dependencies']):continue
  path=absolute(container,token[3])
  if path in moves:edits.append((token[1],token[2],json.dumps(moves[path],ensure_ascii=False)))
 for start,end,text in reversed(edits):source=source[:start]+text+source[end:]
 return source.encode()

def rust_parent(data,container,moves):
 source=data.decode('utf-8')
 def replace(match):
  path=match.group(2).strip();return match.group(1)+moves.get(path,path)+match.group(3)
 return re.sub(r'(?m)^(\s*// godot-rust-extends:\s*)([^\r\n]*?)([ \t]*\r?$)',replace,source).encode()

def autoload_entries(data):
 source=data.decode('utf-8');tokens=list(strings_and_words(source,comments='#;'));section=None;entries={};i=0
 while i<len(tokens):
  token=tokens[i]
  if token[3]=='[' and i+2<len(tokens) and tokens[i+2][3]==']':section=tokens[i+1][3];i+=3;continue
  if section=='autoload' and token[0]=='word' and i+2<len(tokens) and tokens[i+1][3]=='=':
   name=token[3];value=tokens[i+2]
   if value[0]!='string' or name in entries:raise ValueError('Invalid or duplicate autoload entry')
   line_start=source.rfind('\n',0,token[1])+1;line_end=source.find('\n',value[2]);line_end=len(source) if line_end<0 else line_end+1
   entries[name]={'value':value[3],'start':value[1],'end':value[2],'line_start':line_start,'line_end':line_end};i+=3;continue
  i+=1
 return source,entries

def rewrite_autoloads(data,changes):
 source,entries=autoload_entries(data);edits=[]
 for name,change in changes.items():
  if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*',name) or name not in entries or entries[name]['value']!=change['before']:raise RuntimeError('Autoload changed during preparation: '+name)
  entry=entries[name];after=change['after']
  if after is None:edits.append((entry['line_start'],entry['line_end'],''))
  elif isinstance(after,str):edits.append((entry['start'],entry['end'],json.dumps(after,ensure_ascii=False)))
  else:raise ValueError('Invalid autoload destination')
 for start,end,text in sorted(edits,reverse=True):source=source[:start]+text+source[end:]
 return source.encode()

def validate_settings_delta(before,after,changes):
 if before is None or after is None or rewrite_autoloads(before,changes)!=after:raise ValueError('Settings journal can only modify declared autoload entries')


def script_references(data,container):
 source=data.decode('utf-8')
 if container.endswith(('.gdshader','.gdshaderinc')):
  return {absolute(container,literal) for _,_,literal in shader_literals(source)}
 if container.endswith('.rs'):return {match.strip() for match in re.findall(r'(?m)^\s*// godot-rust-extends:\s*([^\r\n]+)',source)}
 tokens=list(strings_and_words(source));result=set()
 for index,token in enumerate(tokens):
  if token[0]!='string':continue
  previous=tokens[index-1][3] if index else '';method=tokens[index-2][3] if index>1 else ''
  if previous=='extends' or (previous=='(' and method in ['preload','load','load_threaded_request','exists','get_dependencies']):result.add(absolute(container,token[3]))
 return result
