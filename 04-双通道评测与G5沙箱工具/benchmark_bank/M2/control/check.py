from pathlib import Path
import sys,subprocess as sub,shutil,io,zipfile,concurrent.futures as cf
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import *
from box import Box
D=E/'fixtures';R=E/'results'
projects={'ex':'express','h':'hessian.js','es':'eslint'}
def git(proj,*args):
    return sub.check_output(['git','-C',E/'sources'/proj,*args],timeout=30)
def snap(key):
    kind,num=re.fullmatch('(ex|es|h)([0-9]+)',key).groups()
    proj=projects[kind];tag='Bug-'+num
    load=lambda *a:git(proj,*a).decode('utf8').strip()
    deps='h22' if key=='h2' else 'h2' if kind=='h' else kind
    tests=load('diff','--name-only',tag,tag+'-test').splitlines()
    fixed=load('diff','--name-only',tag,tag+'-fix').splitlines()
    require(all(x.startswith(('tests/','test/')) and x.endswith('.js') for x in tests),'test selection')
    refs={k:load('rev-parse',tag+k+'^{commit}') for k in ('','-test','-fix','-full','-original')}
    orig=load('show','-s','--format=%s',tag+'-original')
    return dict(key=key,proj=proj,tag=tag,refs=refs,tests=tests,fixed=fixed,description=orig,deps=deps)
def checked(name):
    q=Path(name)
    require(not q.is_absolute() and not q.drive and not any(x in ('.','..') or x.lower()=='.git' or (x.lower()=='node_modules' and not name.startswith('tests/fixtures/')) or x.endswith((' ','.')) or ':' in x or x.upper().split('.')[0] in ('NUL','PRN','AUX','CON') for x in q.parts),'unsafe name')
    return q
def archive(meta):
    key=meta['key']
    z=D/(key+'.zip')
    if not z.exists():
        proj=meta['proj']
        listing=git(proj,'ls-tree','-rz',meta['refs']['']).split(b'\0')[:-1]
        records=[]
        seen=set()
        for item in listing:
            mode,path=item.decode().split('\t',1)
            flags,kind,oid=mode.split()
            require(kind=='blob' and flags in ('100644','100755'),'tree mode')
            if path in ('test/fixtures/v1/list/untyped_<String>[foo,bar].bin','test/fixtures/v2/list/untyped_<String>[foo,bar].bin'):continue
            require(path.lower() not in seen and not any(x in path for x in '<>"|?*'),'path collision')
            seen.add(path.lower())
            records.append((path,oid))
        blobs=io.BytesIO(sub.check_output(['git','-C',E/'sources'/proj,'cat-file','--batch'],input=''.join(oid+'\n' for _,oid in records).encode()))
        output=io.BytesIO()
        with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as f:
            for name,oid in records:
                ident,typ,size=blobs.readline().decode().split()
                require(ident==oid and typ=='blob','blob')
                f.writestr(name,blobs.read(int(size)))
                require(blobs.read(1)==b'\n','end')
        data=output.getvalue()
        with zipfile.ZipFile(io.BytesIO(data)) as f:
            for i in f.infolist():
                checked(i.filename)
                require((i.external_attr>>16)&0o170000 in (0,0o100000,0o040000),'file type')
        z.write_bytes(data)
    return z
def source(m,f,which):
    checked(f)
    return git(m['proj'],'show',m['refs'][which]+':'+f)
def box(m):
    b=Box(False)
    try:
        require(b.node_hash=='86fc4785327db5f5c7558dc6156c543b433c313e813a222e088086222ab4afa6','node drift')
        deps=E/'deps'/m['deps']/'node_modules'
        require(all(not p.is_symlink() and not p.is_junction() for p in deps.rglob('*')),'deps link')
        shutil.copytree(deps,b.jobroot/'node_modules')
        with zipfile.ZipFile(archive(m)) as z:z.extractall(chr(92)*2+'?'+chr(92)+str(b.jobroot))
        return b
    except Exception:b.close();raise
def suite(b,m):
    args=['--preserve-symlinks','--preserve-symlinks-main','--permission','--allow-fs-read='+str(b.jobroot),'-e',(C/'unit.cjs').read_text('utf8'),json.dumps(m['tests']),'should' if m['proj']!='eslint' else '']
    r=b.run(args,20000)
    output=r.pop('output')
    require(r['appcontainer'] and not r['capabilities'],'box')
    if '@@RESULT@@' in output:
        data=json.loads(output.split('@@RESULT@@')[-1].splitlines()[0])
        require(r['exit']==(1 if data['failed'] else 0),'exit mismatch')
        r.update(data)
    else:r['err']=output[:900]
    return r
def stage(b,m,which):
    for name in m['tests'] if which=='-test' else m['fixed']:
        if which=='-fix' and name=='Makefile' and m['key']=='h3':continue
        f=b.jobroot/checked(name)
        f.parent.mkdir(exist_ok=True,parents=True)
        f.write_bytes(source(m,name,which))
def calibrate(key):
    try:
        p=R/(key+'.json')
        if p.exists():return
        m=snap(key)
        m['zip_sha']=sha(archive(m));m['deps_sha']=sha(E/'deps'/m['deps']/'package-lock.json')
        b=box(m)
        try:
            m['box']=b.id
            m['public']=[f for f in m['tests'] if (b.jobroot/f).exists()] or ['test/list.test.js']
            m['old']=suite(b,dict(m,tests=m['public']))
            stage(b,m,'-test')
            m['red']=suite(b,m)
            stage(b,m,'-fix')
            m['green']=suite(b,m)
            m['valid']=m['red'].get('failed',0)>0 and m['green'].get('failed')==0 and m['green']['passed']>m['red']['passed'] and m['old'].get('failed')==0
        finally:b.close()
        dump(p,m)
        print(key,m['valid'],[(m[k].get('passed'),m[k].get('failed'),m[k].get('err','')[:65]) for k in ('old','red','green')],flush=True)
    except Exception as ex:print(key,type(ex).__name__,str(ex)[:170],flush=True)
if __name__=='__main__':
    with cf.ThreadPoolExecutor(3) as pool:list(pool.map(calibrate,sys.argv[1:]))
