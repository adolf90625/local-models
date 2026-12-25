"""Shared limits for the CPU-only review. No launcher, HTTP listener, GPU or callable tool."""
import os,sys,json,hashlib,datetime,csv,io,contextlib
from pathlib import Path
sys.dont_write_bytecode=True
sys.modules['_wmi']=None
import platform,socket
# Suppress platform's cmd /c ver fallback and urllib3's import-time IPv6 bind.
platform._syscmd_ver=lambda system='',release='',version='',*a,**k:(system,release,version)
socket.has_ipv6=False
ROOT=Path(__file__).resolve().parents[1]
P=ROOT.parent
O=P/'04-双通道评测与G5沙箱工具/benchmark_bank/M5'
W=P/'03-CPU离线门禁套件'
CFG=ROOT/'config'
EV=ROOT/'evidence'
SCHED=ROOT/'schedule'
C=Path(sys.executable).resolve().parents[1]
STRATA=Path(os.environ['LOCALAPPDATA'])/'Strata'
V=C.name
assert V in ('0.1.78','0.1.92','0.1.93') and C==STRATA/'components/control'/V
assert (C/'VERSION').read_text().strip()==V and sys.flags.isolated
os.environ.update(STRATA_NO_ACQUIRE='1',CUDA_VISIBLE_DEVICES='-1',HF_HUB_OFFLINE='1',
                  STRATA_PROFILE_DIR=str(ROOT/'config/unused-profiles'),
                  STRATA_RUNTIME_DIR=str(ROOT/'config/unused-runtime'))
for var in ('STRATA_API_KEY','STRATA_ENGINE','STRATA_API_KEYS','STRATA_TOOL_MARKUP_RETRY'):
    os.environ.pop(var,None)
blocked=[]
def guard(event,a):
    forbidden=(event in ('subprocess.Popen','os.system','os.startfile','os.exec','os.spawn','socket.connect','socket.bind','socket.sendto','socket.getaddrinfo'))
    if event=='ctypes.dlopen':
        forbidden=any(n in str(a[0]).lower() for n in ['cuda','cublas','nvml','nvcuda'])
    if event=='open' and isinstance(a[0],(str,bytes)):
        p=Path(os.fsdecode(a[0]))
        if p.suffix.lower() in ('.gguf','.safetensors','.strata','.ckpt'):forbidden=True
        if a[2] & (os.O_WRONLY|os.O_RDWR|os.O_CREAT|os.O_APPEND|os.O_TRUNC):
            forbidden=forbidden or not p.resolve().is_relative_to(ROOT)
    if forbidden:
        blocked.append(event)
        raise PermissionError('Offline audit '+event)
sys.addaudithook(guard)
LOCAL=ROOT/'candidate'
assert V=='0.1.93' and sys.flags.optimize==0
sys.path[:0]=[str(LOCAL),str(C),str(C/'tools')]
def rd(p):
    return p.read_text(encoding='utf-8-sig')
def read(p):
    return json.loads(rd(p))
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def dump(p,obj):
    p.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def table(p,rows):
    with p.open('w',encoding='utf-8-sig',newline='') as fp:
        w=csv.DictWriter(fp,fieldnames=list(rows[0]))
        w.writeheader();w.writerows(rows)
def csvread(p):
    with p.open(encoding='utf-8-sig',newline='') as fp:return list(csv.DictReader(fp))
def stamp():
    return datetime.datetime.now().astimezone().isoformat(timespec='seconds')
def sources():
    from serve import server,frontend
    assert Path(server.__file__).resolve()==LOCAL/'serve/server.py'
    assert Path(frontend.__file__).resolve()==LOCAL/'serve/frontend.py'
    return server,frontend
def tokenizer():
    import strata_tokenizer as st
    server,_=sources()
    t=Path(read(O/'qwen4-1m.json')['tokenizer'])
    vocab=read(t/'vocab.json');tokens=[None]*len(vocab)
    for word,i in vocab.items():tokens[i]=word
    meta=read(t/'tokenizer.json')
    tok=st.Tokenizer(tokens,rd(t/'merges.txt').split('\n'),read(t/'token_type.json'),
                     meta.get('pre') or 'qwen35',meta.get('special_ids') or None,normalizer=meta.get('normalizer'))
    return tok,server.ChatTemplate(t/'chat_template.jinja')
def check_environment():
    assert not blocked,blocked
    assert not any(m in sys.modules for m in ('torch','cupy','pycuda'))
    return {'python':str(sys.executable),'control':V,'server_sha256':sha(LOCAL/'serve/server.py'),
            'frontend_sha256':sha(LOCAL/'serve/frontend.py'),'cpu_only':True,'forbidden_events':list(blocked),
            'stamp':stamp()}
def declared(name,params):
    return dict(type='function',function={'name':name,'description':'Synthetic, no implementation',
        'parameters':{'type':'object','properties':{p:{'type':'string'} for p in params},
                      'required':[params[0]],'additionalProperties':False}})
def xml(name,args):
    body=''.join('<parameter='+k+'>\n'+v+'\n</parameter>\n' for k,v in args.items())
    return '<tool_call>\n<function='+name+'>\n'+body+'</function>\n</tool_call>'
class Tape:
    """In-memory playback of fixed synthetic token IDs. Does not open an engine."""
    batch=False
    q4s_engine=True
    max_context=1048576
    gen=1
    last=None
    info={}
    def __init__(self,tok):
        self.tok=tok
        self.payload=''
        self.count=0
    def generate(self,prompt,room,sampling,cancel):
        self.count+=1
        self.prompt=list(prompt)
        yield from self.tok.encode(self.payload,parse_special=True)
        yield 248046
def service(cls,tok,tpl,recover):
    svc=cls(Tape(tok),tok,tpl,model_name='qwen4-35b-a3b-ud-q4_k_xl')
    svc.set_family('qwen4')
    svc.model_arch='qwen4exp_q4_lite'
    svc.answer_room=False;svc.repeat_stop_tokens=0
    svc.reasoning_loop_recovery=False;svc.tool_markup_retry=False;svc.tool_call_recovery=recover
    svc.ensure_loaded=lambda:None
    return svc
