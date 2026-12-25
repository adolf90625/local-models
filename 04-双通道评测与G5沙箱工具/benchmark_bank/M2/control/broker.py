import sys,shutil
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import *
from box import Box
def syntax(t):
    b=Box(False)
    try:
        require(b.node_hash==verify()['node'],'node')
        files=check_files(t)
        for i,(n,h) in enumerate(files.items()):
            p=b.jobroot/(str(i)+'.js')
            shutil.copyfile(safe(t,n),p)
            require(sha(p)==h,'copy')
        args=['--preserve-symlinks','--preserve-symlinks-main','--permission','--allow-fs-read='+str(b.jobroot),'-e','for(const n of process.argv.slice(1))new (require("node:vm").Script)(require("node:fs").readFileSync(n,"utf8"));',*[str(i)+'.js' for i in range(len(files))]]
        r=b.run(args,10000)
        require(r['appcontainer'] and not r['capabilities'] and not r['timeout'],'sandbox')
        return r
    finally:b.close()
def show(t,op,body):
    paths=case(t)['allowed'];result=[]
    if op=='view':
        n,a,b=body.split();paths=[n];a=int(a);b=int(b)
    if op=='read':result+=['可改 '+', '.join(paths)+'；另可用view只读查看 lib 下的 JS、package.json 和旧测试 '+', '.join(case(t)['public'])+'。']
    allrows={n:content(t,n) for n in paths}
    compact=op=='read' and sum(sum(map(len,v))+len(v)*5 for v in allrows.values())>14000
    for n,rows in allrows.items():
        result+=['== '+n+' ('+str(len(rows))+' lines)'+(' 索引，用view查看实现' if compact else '')+' ==']
        for i,line in enumerate(rows,1):
            if op=='view' and not a<=i<=b:continue
            if op=='find' and body.casefold() not in line.casefold():continue
            if compact and not re.search(r'^\s*(?:function\s+\w+|(?:[a-zA-Z0-9_$]+\.)+[a-zA-Z0-9_$]+\s*=|(?:var|const|let)\s+\w+\s*=\s*require|[a-zA-Z0-9_$]+\s*\([^)]*\)\s*\{)',line):continue
            result.append(str(i)+'|'+line.rstrip('\r\n')[:700])
    s='\n'.join(result)
    return s if len(s)<16000 else s[:15900]+'\n[truncated, use view]'
def run(tag):
    t=active()
    require(t['tag']==tag,'wrong ticket')
    verify()
    permit=read(C/'permit.json')
    op=permit['op'];body=permit['source']
    require(permit['tag']==tag and time.time()<permit['expires'] and operation(t,op+(' '+body if body else ''))==(op,body),'permit')
    (C/'permit.json').rename(L/(permit['id']+'.spent'))
    before=check_files(t);r=dict(exit=0,appcontainer=None);change=None
    if op=='edit':
        n,text,a,b=edit_parts(t,body)
        with safe(t,n).open('r+b') as f:
            require(os.fstat(f.fileno()).st_nlink==1 and hashlib.sha256(f.read()).hexdigest()==before[n],'file')
            f.seek(0);f.write(text.encode());f.truncate();f.flush();os.fsync(f.fileno())
        after=current_files(t)
        require(after=={**before,n:digest(text)},'scope')
        dump(L/(tag+'.files.json'),after)
        msg=f'WROTE {n} lines {a}-{b} (line numbers now updated)';change=[n,a,b]
    elif op=='test':
        r=syntax(t);msg='Node syntax check only exit='+str(r['exit'])+' '+', '.join(before)
    else:msg=show(t,op,body)
    receipt=uuid.uuid4().hex[:12];thread=os.environ.get('CODEX_THREAD_ID','')
    append(L/'actions.jsonl',tag=tag,op=op,id=permit['id'],receipt=receipt,pid=os.getpid(),thread=thread if re.fullmatch('[a-f0-9-]{36}',thread) else None,before=before,after=check_files(t),exit=r['exit'],msg_sha=digest(msg),box=r['appcontainer'],change=change)
    print(msg+'\nRECEIPT='+receipt,flush=True)
    return r['exit']
if __name__=='__main__':
    try:sys.exit(run(*sys.argv[1:]))
    except Exception as e:
        append(L/'broker-failure.jsonl',kind=type(e).__name__,error_hash=digest(str(e)))
        print('M2_REJECTED');sys.exit(71)
