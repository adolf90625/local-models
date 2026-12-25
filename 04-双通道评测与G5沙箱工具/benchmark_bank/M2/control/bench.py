"""BugsJS M2 in-process coordinator API. Never expose this directory or the grader to the candidate."""
from pathlib import Path
import sys,concurrent.futures as cf
sys.path.insert(0,str(Path(__file__).resolve().parent))
from check import *
PLAN=[
 ('ex5','easy','Express 的路径判定工具把 Windows 盘符后接正斜杠的绝对路径误认为相对路径。修正识别，保留反斜杠、Unix 和相对路径原有行为。'),
 ('es1','easy','ESLint 的 no-obj-calls 在 ES2015 环境漏报将全局 Reflect 当函数调用的情况。应与类似的不可调用全局对象一致处理，不误报合法的局部同名函数。'),
 ('es6','easy','ESLint 的 arrow-spacing 遇到默认参数本身是箭头函数的嵌套声明时，可能漏报外层箭头间距。保持既有配置及自动修复行为。'),
 ('es11','medium','ESLint curly 规则使用 multi-or-nest 时，若代码块内单条语句前另起一行有注释，现有规则会错误要求去掉花括号。仅在控制结构外部的注释不应影响该判断。'),
 ('es24','medium','ESLint no-extra-boolean-cast 在取反 Boolean 调用时有错误自动修复。检查无参（包括括号包裹）、多参、展开参数、序列表达式的行为。保留冗余诊断，不要改变副作用或生成无效代码，无法安全修复时保留原文。'),
 ('h5','medium','Hessian 2.0 编码显式 long 类型、值为十进制字符串时会报 src.copy is not a function。让它正确处理长整数字符串，保持紧凑编码与完整精度，避免破坏已有数字输入。'),
 ('h8','medium','Hessian long 的安全整数边界与 ECMAScript 不一致。确保安全范围内返回数字，超出范围保持无损十进制字符串，特别检查正负 2 的 53 次幂附近的编解码。'),
 ('h2','hard','Hessian 解码 Map 为普通 JS 对象的兼容性回归。null 或复杂对象作为键时条目被丢弃。恢复按 JS 字符串键保留值的旧行为，同时保持两种协议版本及其他现有解码行为。'),
 ('h7','hard','Hessian 将 ES6 Map 当作 java.util.Map 或 HashMap 编码时会丢失带有 Java 类型的键。确保两种协议下能往返保持键值关联，保留简单 Map 与普通对象的行为。'),
 ('h6','hard','Hessian 解码 Java 内部类时，编译器产生的 this$数字 外部引用字段会造成循环，导致 JSON 序列化失败。处理两版协议，保持普通字段、对象引用与后续解码正确。')]
KEYS=[a[0] for a in PLAN]
def metadata(key):
    require(key in KEYS,'unknown item')
    m=read(R/(key+'.json'))
    require(m['valid'] and m['zip_sha']==sha(archive(m)) and m['deps_sha']==sha(E/'deps'/m['deps']/'package-lock.json'),'calibration')
    return m
def evaluate(key,edits,hidden=False,ref=False):
    """edits maps allowed relative paths to their complete replacement source as bytes, no shell."""
    m=metadata(key)
    allowed=[p for p in m['fixed'] if p.endswith('.js')]
    require(set(edits)<=set(allowed) and not (ref and edits),'edit scope')
    b=box(m)
    try:
        if ref:edits={p:source(m,p,'-fix') for p in allowed}
        for p,buf in edits.items():
            f=b.jobroot/checked(p)
            require(f.is_file() and not f.is_symlink() and isinstance(buf,bytes) and len(buf)<200000,'source')
            f.write_bytes(buf)
        if hidden:
            stage(b,m,'-test')
        else:
            m['tests']=m.get('public',m['tests'])
        r=suite(b,m)
        r['box']=b.id
        if hidden:r['pass_all']=r.get('failed')==0 and r.get('passed')==m['green']['passed'] and r.get('skipped')==m['green']['skipped'] and r['exit']==0
        return r
    finally:b.close()
def verify_reference(key):
    p=R/(key+'.reference.json')
    if p.exists():return
    result={'hidden':evaluate(key,{},True,True),'old':evaluate(key,{},False,True)}
    dump(p,result)
    print(key,result['hidden']['pass_all'],result['old'].get('failed'),flush=True)
def publish():
    public=[]
    for i,(key,tier,task) in enumerate(PLAN,1):
        m=metadata(key)
        ref=read(R/(key+'.reference.json'))
        require(ref['hidden']['pass_all'],'reference fail '+key)
        public.append(dict(number=i,key=key,project=m['proj'],tier=tier,task=task,allowed=[p for p in m['fixed'] if p.endswith('.js')],archive=key+'.zip',sha256=m['zip_sha'],public=m.get('public',m['tests']),old_conflict=bool(ref['old'].get('failed') or ref['old']['exit'])))
    dump(E/'public.json',public)
if __name__=='__main__':
    with cf.ThreadPoolExecutor(3) as pool:list(pool.map(verify_reference,KEYS))
    publish()
