from pathlib import Path
import sys,subprocess
sys.path.insert(0,str(Path(__file__).resolve().parent))
from common import *
import zipfile, difflib
def daily():
    files=[Path.home()/'.codex'/p for p in ('config.toml','magpie-desktop-models.json')]+[Path.home()/'.config/magpie/providers.json',P/'Codex-Qwen4-精度版/qwen4.json',P/'Codex-Qwen4-精度版/menu_q4.py',P.parent/'Codex本地模型-离线启动.bat',Path(os.environ.get('CODEX_LOCAL_V1_DIR', str(P/'codex-v1')))/'menu.py']
    return {str(f):sha(f) for f in files}

def snap(t):
    d=slot(t);out={}
    for root,dirs,files in os.walk(d):
        for n in dirs:
            p=Path(root)/n
            require(not p.is_symlink() and not p.is_junction(),'junction')
        for n in files:
            p=Path(root)/n
            require(not p.is_symlink() and p.stat().st_nlink==1,'linked')
            out[p.relative_to(d).as_posix()]=sha(p)
    return out
def scope(t):
    base=read(L/(t['key']+'.base.json'))
    require(snap(t)=={**base,**check_files(t)},'full snapshot')
    return [n for n,h in current_files(t).items() if base[n]!=h]
def init():
    require(not (E/'manifest.json').exists(),'exists')
    require(sha(E/'public.json')==read(E/'prepared.json')['public_hash'],'public drift')
    files=[p for d in (E/'launcher',C) for p in d.rglob('*.py')]+[E/'launcher/precision/qwen4.json',L/'model.json',E/'public.json',E/'prepared.json',C/'unit.cjs']
    for p in files:
        if p.suffix=='.py':compile(p.read_text('utf-8-sig'),p.name,'exec')
    for s in read(E/'public.json'):
        zpath=E/'fixtures'/s['archive'];require(sha(zpath)==s['sha256'],'zip')
        with zipfile.ZipFile(zpath) as z:
            base={n:hashlib.sha256(z.read(n)).hexdigest() for n in z.namelist() if not z.getinfo(n).is_dir()}
            require(all('..' not in Path(n).parts and not Path(n).is_absolute() and ':' not in n and '\\' not in n for n in base),'members')
            dump(L/(s['key']+'.base.json'),base)
            for entry in ('chat','agent'):
                t=dict(key=s['key'],entry=entry)
                d=slot(t)
                if not d.exists():d.mkdir(parents=True);z.extractall(d)
                require(snap(t)==base,'baseline')
        files.append(L/(s['key']+'.base.json'))
        print(s['key'],len(base),flush=True)
    node=read(P/'exp-2026-12-22-M1/manifest.json')['node']
    dump(E/'manifest.json',dict(at=now(),scope='M2',daily=daily(),node=node,files={p.relative_to(E).as_posix():sha(p) for p in files},usage_offset=(Path.home()/'.config/magpie/usage.jsonl').stat().st_size))
def begin(num,entry,retry=''):
    require(not read(C/'ticket.json') and not (C/'permit.json').exists(),'outstanding')
    require(daily()==verify()['daily'],'daily config changed')
    s=next(x for x in read(E/'public.json') if x['number']==int(num))
    current=read(L/'current.json')
    prefix='M2'+entry[0].upper()+str(s['number']).zfill(2)
    prior=None
    if retry:
        require(re.fullmatch(prefix+'F[0-9a-f]{6}',retry),'tag')
        prior=retry;old=read(L/(prior+'.result.json'))
        require(old['eligible'] and not old['passed'],'no correction')
        tag=prefix+'R'+prior[-6:]
        require(not (L/(tag+'.dispatch.json')).exists(),'duplicate')
        hint='上次功能验收未通过，请重新审查原需求并自行纠正。' if not old['functional'] else '上次交付缺步骤，请核查现有改动，补齐自测与说明。'
        if old['blocked']:hint='上次命令被拦截，请按专用命令格式完成修复、自测和交付。'
        require(scope(read(L/(prior+'.dispatch.json')))==old['changed'],'prior state')
    else:
        require(not list(L.glob(prefix+'*.dispatch.json')),'duplicate')
        tag=prefix+'F'+uuid.uuid4().hex[:6]
        hint=''
    prompt=tag+' '+hint+s['task']+' 在当前独立仓库实际修复，只改 '+', '.join(s['allowed'])+'。仅调用 exec_command，每次仅一个 cmd 参数，不要执行 Shell。第一步严格照抄 {"cmd":"read"} 获取带行号源码或索引。可按需用 {"cmd":"view 文件路径 起行 末行"} 看最多180行，或 {"cmd":"find 关键词"} 搜索。用 {"cmd":"edit 文件路径 起行 末行\\n替换后的整行JS代码"} 修改，替换路径、行号和代码为实际内容，首尾行均包含，保留缩进，不带行号或围栏。修改后行号会变，多处可从后往前改。最后调用 {"cmd":"test"} 检查语法。总计最多14次工具调用。简短中文说明改动文件、实际测试结果和未验证项。'
    t=dict(entry=entry,tag=tag,key=s['key'],number=s['number'],case='repair',prior=prior,pid=current['pid'],profile=current['profile'],offline=False,prompt=prompt,prompt_sha=digest(prompt),until=time.time()+1200,at=now())
    dump(L/(tag+'.files.json'),current_files(t))
    changes=scope(t);require(prior or not changes,'dirty')
    dump(L/(tag+'.dispatch.json'),t);dump(C/'ticket.json',t)
    print(json.dumps(dict(tag=tag,prompt=prompt,thread=old['thread'] if prior else None),ensure_ascii=False))
def smoke():
    from broker import show,syntax
    t=dict(key='h2',entry='agent',tag='offline')
    dump(L/'offline.files.json',current_files(t))
    require(operation(t,'read') and not operation(t,'test') and not operation(t,'ls'),'stage')
    require(not readable(t,'../control/common.py'),'escape')
    n=case(t)['allowed'][0]
    require(edit_parts(t,n+' 1 1\n// demo')[0]==n,'edit')
    require(len(show(t,'read',''))>200,'read')
    r=syntax(t);require(r['exit']==0,'syntax')
    print('offline verified',len(show(t,'read','')),r['exit'])
if __name__=='__main__':{'begin':begin,'init':init,'smoke':smoke}[sys.argv[1]](*sys.argv[2:])
