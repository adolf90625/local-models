from pathlib import Path
import os, sys, json, hashlib, uuid, time, datetime, re
C=Path(__file__).resolve().parent
E=C.parent
L=E/'logs'
W=E/'workdirs'
P=E.parent
MODEL='qwen4-35b-a3b-ud-q4_k_xl'
SLUG='strata-qwen4-1m/'+MODEL
def require(v,msg):
    if not v:raise ValueError(msg)
def sha(p):
    with Path(p).open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def digest(s):
    return hashlib.sha256(s.encode('utf8')).hexdigest()
def read(p):return json.loads(p.read_text('utf-8-sig'))
def now():return datetime.datetime.now().astimezone().isoformat()
def dump(p,obj):
    require(p.resolve().is_relative_to(E),'path')
    tmp=p.with_name(p.name+'.'+uuid.uuid4().hex+'.tmp')
    with tmp.open('xb') as f:
        f.write(json.dumps(obj,ensure_ascii=False,indent=2).encode()+b'\n')
        f.flush();os.fsync(f.fileno())
    os.replace(tmp,p)
def append(p,**obj):
    require(p.resolve().is_relative_to(E),'path')
    with p.open('ab') as f:
        f.write(json.dumps(dict(time=now(),**obj),ensure_ascii=False).encode()+b'\n')
        f.flush();os.fsync(f.fileno())
def lines(p):
    return [json.loads(v) for v in p.read_text('utf8').splitlines()] if p.exists() else []

def verify():
    manifest=read(E/'manifest.json')
    for n,h in manifest['files'].items():require(sha(E/n)==h,'changed '+n)
    return manifest
REPOS=P.parent/'Qwen4-主力机实测-20261222'
def active():
    t=read(C/'ticket.json')
    require(t and time.time()<t['until'],'no current ticket')
    check_files(t)
    return t
def broker_cmd(t):
    return "& '"+Path(sys.executable).as_posix()+"' -I -B -X utf8 '"+(C/'broker.py').as_posix()+"' "+t['tag']
def allow(t,op,body):
    path=C/'permit.json'
    require(not path.exists(),'outstanding command')
    nonce=uuid.uuid4().hex
    with path.open('x',encoding='utf8') as h:
        json.dump(dict(tag=t['tag'],op=op,source=body,id=nonce,expires=min(t['until'],time.time()+120)),h)
    return nonce


TOOL_DESC='专用命令，参数仅 cmd。read 读取许可文件（大文件列索引）；find 关键词 在许可文件查找字面文本；view 文件路径 起行 末行 读取最多180行；edit 文件路径 起行 末行 换行后紧接替换整行的JS源码，首尾均包含；test 仅做语法检查。每次一条，均为虚拟命令，禁止Shell。'
def case(t):return next(s for s in read(E/'public.json') if s['key']==t['key'])
def slot(t):
    require(t['entry'] in ('agent','chat') and re.fullmatch(r'[a-z0-9]+',t['key']),'slot')
    d=E/'runs'/t['key']/t['entry']
    require(d.resolve()==d,'slot dir')
    return d
def safe(t,n):
    p=slot(t)/n
    require(p.is_file() and p.resolve()==p and p.is_relative_to(slot(t)) and p.stat().st_nlink==1,'not regular')
    return p
def current_files(t):return {n:sha(safe(t,n)) for n in case(t)['allowed']}
def check_files(t):
    files=current_files(t)
    require(files==read(L/(t['tag']+'.files.json')),'files changed')
    return files
def acts(t):return [a for a in lines(L/'actions.jsonl') if a['tag']==t['tag']]
def content(t,n):return safe(t,n).read_bytes().decode('utf8').splitlines(keepends=True)
def readable(t,n):
    return n in case(t)['allowed']+case(t)['public'] or n=='package.json' or (n.startswith('lib/') and n.endswith('.js') and n in read(L/(t['key']+'.base.json')))
def edit_parts(t,body):
    header,sep,new=body.partition('\n')
    n,a,b=header.split()
    require(n in case(t)['allowed'] and sep and len(new)<6400 and '\0' not in new,'edit path')
    rows=content(t,n);a=int(a);b=int(b)
    require(1<=a<=b<=len(rows) and b-a<150,'edit range')
    eol='\r\n' if rows[a-1].endswith('\r\n') else '\n'
    new=new.replace('\r\n','\n').rstrip('\n').replace('\n',eol)
    text=''.join(rows[:a-1])+(new+eol if new else '')+''.join(rows[b:])
    require(len(text)<100000 and text!=''.join(rows),'empty edit')
    return n,text,a,b
def operation(t,c):
    try:
        if type(c)!=str or '\0' in c or len(c)>7000:return
        seq=acts(t)
        if len(seq)>=14 or any(a['exit'] for a in seq):return
        if not seq:return ('read','') if c.strip()=='read' else None
        if c.strip()=='test':return 'test',''
        if c.strip()=='read':return 'read',''
        op,_,body=c.replace('\r\n','\n').partition(' ')
        if op=='find' and re.fullmatch(r'[^\r\n]{1,100}',body):return op,body
        if op=='view':
            n,a,b=body.split()
            if readable(t,n) and 1<=int(a)<=int(b)<int(a)+180:return op,body
        if op=='edit':
            edit_parts(t,body)
            return op,body
    except (ValueError,IndexError,TypeError):return
def arguments(t,name,args):
    if name=='exec_command' and type(args)==dict and set(args)=={'cmd'}:return operation(t,args['cmd'])

