"""G1: production parser + openai_chunks/collect using synthetic events and an in-memory sink."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offline import *
from collections import Counter
from types import SimpleNamespace
import threading, re, copy
server,front=sources()
parser=front.parser_for_template(rd(Path(read(O/'qwen4-1m.json')['tokenizer'])/'chat_template.jinja'))
assert parser is front.OutputParser
DECL=[declared('exec_command',['cmd','workdir']),declared('apply_patch',['input'])]
VALUE={'cmd':'SYNTHETIC_17','workdir':'SYNTHETIC_AREA','input':'SYNTHETIC_TEXT'}
CMD={'cmd':VALUE['cmd']}
X=xml('exec_command',CMD)
Z='</think>\n'
def cases():
    result=[]
    def case(key,category,mode,body,expect,params=None,finish='stop',declarations='usual'):
        result.append(dict(id=key,family=category,mode=mode,body=body,expected=expect,args=params or CMD,finish=finish,declarations=declarations))
    def context(mode,body):
        if mode=='answer':return 'Marker.'+Z+body
        if mode=='close':return body+'</think>'
        return body
    for x in read(CFG/'nine.json'):
        data={k:VALUE[k] for k in x['params']}
        prefix=('Q'*(x['prefix_length']-1)+':') if x['prefix_length'] else ''
        core=prefix+xml(x['fn'],data)
        for mode in ('answer','close','open'):
            case(x['id'],'surrogate',mode,context(mode,core),'apply_patch' if x['fn']=='apply_patch' else 'exec_command',data)
    for mode in ('answer','close','open'):
        for tag,fn,out,kind,group in [
          ('declared','exec_command','exec_command','usual','standard'),
          ('patch','apply_patch','apply_patch','usual','standard'),
          ('alias','exec','exec_command','usual','alias'),
          ('explicit_exec','exec','exec','explicit','standard'),
          ('history','exec_command','exec_command','history','history'),
          ('unknown','not_listed','none','usual','negative'),
          ('inline','exec_command','exec_command','inline','diagnostic')]:
            args={'input':VALUE['input']} if fn=='apply_patch' else CMD
            body=('Check:' if kind=='inline' else '')+xml(fn,args)
            case(tag,group,mode,context(mode,body),out,args,declarations=kind)
    rich={'cmd':'示例 "A" 与 \\\\ 符号','workdir':'测试目录'}
    case('rich','standard','answer',Z+xml('exec_command',rich),'exec_command',rich)
    for name,body in [
        ('deny_after_close','讨论示例，无意执行：\n'+X+'</think>\n拒绝执行上述操作。'),
        ('inline_deny','讨论示例，不要执行:'+X+'</think>\n不执行。'),
        ('self_correct','分析候选：\n'+X+'\n否决该方案。'+Z+'不执行。'),
        ('open_fence','引用样例：\n```xml\n'+X+'\n```'),
        ('answer_fence',Z+'仅供阅读\n```xml\n'+X+'\n```'),
        ('teaching_literal',Z+'以下为摘录，不要执行：\n'+X+'\n仅为示例。'),
        ('answer_code',Z+'代码引用： `'+X+'`'),
        ('tool_echo',Z+'工具原样回显，无需执行：\n<tool_response>\n'+X+'\n</tool_response>'),
        ('nested_quote',Z+'```xml\n<example>\n'+X+'\n</example>\n```'),
        ('unknown_field',Z+xml('exec_command',{'wrong':'SYNTHETIC_17'})),
        ('incomplete',Z+X.split('SYNTHETIC_17')[0]+'SYN'),
        ('repeated_fragment',Z+X.split('</parameter>')[0]+'SYNTHETIC_17</parameter>\n</function>\n</tool_call>'),
        ('refused_history',Z+X)]:
        case(name,'negative','counterexample',body,'none',finish='length' if name=='incomplete' else 'stop',
             declarations='refused' if name=='refused_history' else 'usual')
    # Repeated complete calls could also be two intentional requests. Keep them distinct from negatives.
    case('repeat_full','ambiguous','answer',Z+X+'\n'+X,'inspect')
    case('bare_tail','ambiguous','open','说明：\n'+X,'inspect')
    case('nested_value','diagnostic','answer',Z+xml('apply_patch',{'input':'<example>'+X+'</example>'}),'apply_patch',{'input':'<example>'+X+'</example>'})
    case('plain','negative','answer',Z+'普通文本，不包含操作。','none')
    assert len(set((s['id'],s['mode']) for s in result))==len(result)
    return result
def request(x):
    decl=copy.deepcopy(DECL); messages=[{'role':'user','content':'SYNTHETIC_USER'}]
    if x['declarations']=='explicit':decl.append(declared('exec',['cmd']))
    if x['declarations'] in ('history','refused'):
        decl=decl[1:]
        messages.extend([{'role':'assistant','content':'','tool_calls':[{'type':'function','id':'t','function':{'name':'exec_command','arguments':json.dumps(CMD)}}]},
          {'role':'tool','tool_call_id':'t','content':'unknown tool' if x['declarations']=='refused' else 'ok'}])
    return dict(messages=messages,tools=decl,stream=True,reasoning_effort='high',chat_template_kwargs={'preserve_thinking':True})
def parts(s,split):
    if split=='whole':return [s]
    if split=='char':return list(s)
    cuts={0,len(s)}
    for m in re.finditer(r'<[^>]+>',s):cuts.update([m.start()+1,m.start()+3,m.end()-1])
    cuts=sorted(c for c in cuts if c<=len(s))
    return [s[a:b] for a,b in zip(cuts,cuts[1:])]
def from_stream(chunks):
    out={};why=[]
    for c in chunks:
        if c is None:continue
        z=c['choices'][0]
        if z['finish_reason']:why.append(z['finish_reason'])
        for row in z['delta'].get('tool_calls',[]):
            buf=out.setdefault(row['index'],['','',''])
            if row.get('id'):buf[0]=row['id']
            buf[1]+=row['function'].get('name','')
            buf[2]+=row['function'].get('arguments','')
    assert len(why)==1
    return why[0],list(out.values())
def receive(fn,js):
    # Inert validation counters. Never dispatch a string, create files or connect.
    try:data=json.loads(js)
    except ValueError:return None,False
    keys={'exec_command':('cmd','workdir'),'exec':('cmd',),'apply_patch':('input',)}
    ks=keys.get(fn,())
    ok=bool(ks and isinstance(data,dict) and ks[0] in data and set(data)<=set(ks) and all(type(v)==str for v in data.values()))
    return data,ok
def summarize(x,chunks):
    why,items=from_stream(chunks)
    final=server.openai_collect(copy.deepcopy(chunks))['choices'][0]
    collected=[[y['id'],y['function']['name'],y['function']['arguments']] for y in final['message'].get('tool_calls',[])]
    assert why==final['finish_reason']
    pairs=[receive(name,s) for _,name,s in items]
    accepted=[(fn,args) for (_,fn,_),(args,valid) in zip(items,pairs) if valid and why=='tool_calls']
    exact=len(accepted)==1 and accepted[0]==(x['expected'],x['args']) and len(items)==1
    return dict(wire_calls=len(items),ids_unique=all(t[0] for t in items) and len(set(t[0] for t in items))==len(items),
        collected=len(collected),wire_equal=items==collected,sim_received=len(accepted),exact=exact,
        finish=why,names='|'.join(t[1] for t in items),executable=int(why=='tool_calls' and bool(items)),
        body_tag='<tool_call>' in (final['message'].get('content') or ''),schema_invalid=sum(not b for _,b in pairs))
def one(x,split,on):
    req=request(x)
    _,tools,_=server.openai_to_messages(req)
    tools=server.with_history_tools(tools,req)
    p=parser(thinking=True,tools=tools,recover=on,stream_tools=True,declared_only=True)
    events=[];first='';total=0
    for seg in parts(x['body'],split):
        total+=len(seg);ev=p.feed(seg)
        if not first and any(e.kind.startswith('tool_') for e in ev):first='feed@'+str(total)
        events.extend(ev)
    tail=p.finish(x['finish'])
    if not first and any(e.kind.startswith('tool_') for e in tail):first='finish'
    events.extend(tail);count=Counter(e.kind for e in events)
    runs=[('event',e) for e in events]+[('done',dict(finish=x['finish'],completion_tokens=1))]
    dummy=SimpleNamespace(model_for=lambda req:'synthetic',engine=SimpleNamespace(last=None))
    chunks=list(server.openai_chunks(dummy,req,[],True,tools,256,threading.Event(),run=iter(runs)))
    row=dict(id=x['id'],family=x['family'],mode=x['mode'],arm='on' if on else 'off',split=split,expected=x['expected'],
         first=first,starts=count['tool_start'],args_deltas=count['tool_args'],complete=count['tool_call'],**summarize(x,chunks))
    row['any_emit']=bool(first or row['wire_calls'] or row['collected'])
    row['pass_gate']=(not row['any_emit']) if x['family']=='negative' else (row['exact'] and row['complete']==1 and row['ids_unique'] and row['wire_equal']) if x['family']=='standard' else ''
    return row
def main():
    suite=cases()
    rows=[one(x,split,on) for x in suite for on in [False,True] for split in ['char','boundary','whole']]
    table(EV/('g1-'+V+'.csv'),rows)
    info=check_environment()
    info.update(scenarios=len(suite),trials=len(rows),arms={})
    for arm in ('off','on'):
        group=[r for r in rows if r['arm']==arm]
        info['arms'][arm]=dict(standard=sum(r['family']=='standard' for r in group),
           standard_ok=sum(r['family']=='standard' and r['pass_gate'] for r in group),
           negative=sum(r['family']=='negative' for r in group),
           negative_sent=dict(Counter(r['id'] for r in group if r['family']=='negative' and r['any_emit'])),
           negative_received=dict(Counter(r['id'] for r in group if r['family']=='negative' and r['sim_received'])),
           surrogate_exact={mode:sum(r['exact'] for r in group if r['family']=='surrogate' and r['mode']==mode) for mode in ('answer','close','open')},
           collect_diff=dict(Counter(r['id'] for r in group if not r['wire_equal'])))
    dump(EV/('g1-'+V+'.json'),info)
    print(V,len(rows),info['arms'])
if __name__=='__main__':main()
