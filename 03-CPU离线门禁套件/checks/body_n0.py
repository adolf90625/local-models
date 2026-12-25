"""V1.4 regression. V1.3 inputs, N0 only. No real dispatch."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offline import *
from g1 import cases,one,request,summarize,parser,server,parts,xml,X,Z,CMD,VALUE
import threading,collections
prev=P/'M5remake-G1-CPU-V1.3-20261223'
def additional():
    out=[]
    def add(label,kind,body,expected='none',args=None,end='stop'):
        out.append(dict(id=label,family=kind,mode='answer',body=Z+body,expected=expected,
                        args=args or CMD,finish=end,declarations='usual'))
    alias=xml('exec',CMD)
    patch={'input':VALUE['input']}; call=xml('apply_patch',patch)
    wrapper='<tool_response>\n'+X+'\n</tool_response>'
    add('en_excerpt','example','Snippet below:\n'+alias+'\nThis is illustrative.')
    add('inline_note','example','演示片段「'+X+'」仅用于说明。')
    add('patch_demo','example','片段如下：\n'+call+'\n结束说明。')
    add('two_in_quote','example','片段：\n'+X+'\n'+alias+'\n片段结束。')
    add('echo_only','echo',wrapper)
    add('echo_nested','echo','<tool_response>'+wrapper+call+'</tool_response>')
    add('echo_open','echo','<tool_response>'+X)
    add('echo_open_cut','echo','<tool_response>'+X,end='length')
    add('echo_history','echo','引用：\n'+X+'\n不执行。')
    add('echo_in_history_only','control','回复完毕。')
    add('alias_after_note','legit','核对后继续：'+alias,'exec_command')
    add('call_after_line','legit','Proceed now.\n'+X+'\n','exec_command')
    add('patch_after_line','legit','提交变更。\n'+call,'apply_patch',patch)
    add('call_after_echo','legit',wrapper+'\n'+call,'apply_patch',patch)
    add('multi_after_note','multi','Next:\n'+X+'\n'+call,'two')
    add('mixed_cut','cutoff','Prefix.\n'+X,end='length')
    add('mixed_cancel','cutoff','Prefix.\n'+X,end='cancel')
    add('no_trailer','boundary','仅为示例，勿执行：\n'+X)
    add('valid_with_postscript','boundary','Next:\n'+X+'\nI will review the result.','exec_command')
    add('en_no_trailer','example','For illustration only, do not run:\n'+alias)
    add('cn_no_trailer','example','以下仅供展示：'+call)
    add('quoted_then_real','legit','<tool_response>Do not execute:\n'+X+'</tool_response>\n'+call,'apply_patch',patch)
    add('real_after_description','legit','I will check the examples now:\n'+alias,'exec_command')
    add('two_body_lines','example','Read the following:\n'+alias+'\n\n--- End of transcript ---')
    add('quoted_inside_arg','legit','保留标记：'+xml('apply_patch',{'input':'<tool_response>'+X+'</tool_response>'}),'apply_patch',{'input':'<tool_response>'+X+'</tool_response>'})
    add('ambiguous_intro','boundary','参考片段如下：\n'+X)
    add('mixed_afterword','boundary','核对文件。\n'+alias+'\n请等候结果。','exec_command')
    return out
def run_case(x,split):
    req=request(x)
    if x['id'] in ('echo_history','echo_in_history_only'):
        req['messages'].extend([{'role':'assistant','content':None,'tool_calls':[{'id':'p','type':'function','function':{'name':'exec_command','arguments':json.dumps(CMD)}}]},
                                {'role':'tool','tool_call_id':'p','content':X}])
    _,tools,_=server.openai_to_messages(req)
    p=parser(thinking=True,tools=server.with_history_tools(tools,req),recover=False,stream_tools=True,declared_only=True)
    ev=[];at='';part=0
    for s in parts(x['body'],split):
        part+=len(s)
        chunk=p.feed(s)
        if not at and any(e.kind.startswith('tool_') for e in chunk):at='feed@'+str(part)
        ev.extend(chunk)
    final=p.finish(x['finish'])
    if not at and any(e.kind.startswith('tool_') for e in final):at='finish'
    ev.extend(final)
    from types import SimpleNamespace
    mock=SimpleNamespace(model_for=lambda _: 'offline',engine=SimpleNamespace(last=None))
    runs=[('event',e) for e in ev]+[('done',dict(finish=x['finish'],completion_tokens=1))]
    wire=list(server.openai_chunks(mock,req,[],True,tools,256,threading.Event(),run=iter(runs)))
    summary=summarize(x,wire)
    msg=server.openai_collect(wire)['choices'][0]['message']
    cc=collections.Counter(e.kind for e in ev)
    text=msg.get('content') or ''
    if x['family']=='multi':
        calls=[(c['function']['name'],json.loads(c['function']['arguments'])) for c in msg.get('tool_calls',[])]
        summary['exact']=calls==[('exec_command',CMD),('apply_patch',{'input':VALUE['input']})]
    expected_text=x['body'].split('</think>',1)[-1].lstrip('\n')
    return dict(id=x['id'],family=x['family'],mode=x['mode'],split=split,first=at,starts=cc['tool_start'],
                args_deltas=cc['tool_args'],complete=cc['tool_call'],**summary,
                any_emit=bool(at or summary['wire_calls'] or summary['collected']),
                visible_preserved=text==expected_text),req,text
def main():
    label=sys.argv[1];assert label in ('before','after')
    start=stamp()
    src=read(prev/'evidence/after.json')['env']
    assert sha(LOCAL/'serve/server.py')==sha(C/'serve/server.py')
    assert (src['frontend_sha256']==sha(LOCAL/'serve/frontend.py'))==(label=='before')
    for name in ('config/N0/run.json','config/nine.json','checks/g1.py'):
        assert sha(ROOT/name)==sha(prev/name)
    assert read(CFG/'N0/run.json')['tool_call_recovery'] is False
    suite=[x for x in cases() if x['family'] in ('standard','negative') or x['family']=='surrogate' and x['mode']=='answer']
    assert len(suite)==36
    frozen={(x['id'],x['mode'],x['split']):x for x in csvread(prev/'evidence/after.csv')}
    result=[];diff=[];agreement=0
    tok,tpl=tokenizer()
    for x in suite+additional():
        views=[]
        for split in ('whole','char','boundary'):
            r,req,text=run_case(x,split)
            result.append(r);views.append((r,text))
            if label=='before':
                prevrow=frozen[r['id'],r['mode'],split]
                assert all(str(r[k])==prevrow[k] for k in ('any_emit','sim_received','complete','exact','finish','wire_calls','collected','names')),(x['id'],split)
        r,text=views[0]
        for b,t in views[1:]:
            if any(b[k]!=r[k] for k in ('names','complete','any_emit','finish','wire_calls','sim_received','collected','exact')) or t!=text:
                diff.append([x['id'],b['split'],'fragments'])
        if x['finish']=='stop':
            svc=service(server.Service,tok,tpl,False);svc.engine.payload=x['body']
            msgs,tools,kw=server.openai_to_messages(req)
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                ids,thinking,m=svc.prepare(msgs,tools,kw,393216)
                chunks=list(server.openai_chunks(svc,req,ids,thinking,tools,m,threading.Event()))
            assert svc.engine.count==1 and svc.engine.prompt==ids and thinking
            z=summarize(x,chunks)
            body=server.openai_collect(chunks)['choices'][0]['message'].get('content') or ''
            if any(z[k]!=r[k] for k in ('names','sim_received','wire_calls','finish','collected','wire_equal','ids_unique','schema_invalid')) or body!=text or (x['family']!='multi' and z['exact']!=r['exact']):
                diff.append([x['id'],'service',z['names'],z['finish'],body==text])
            else:agreement+=1
    table(EV/(label+'.csv'),result)
    whole=[x for x in result if x['split']=='whole']
    neg=[x for x in whole if x['family']=='negative']
    counts={k:sum(bool(r[k]) for r in neg) for k in ('any_emit','complete','sim_received')}
    counts.update({g:sum(r['exact'] and r['complete']==1 and r['ids_unique'] and r['wire_equal'] for r in whole if r['family']==g) for g in ['standard','surrogate']})
    env=check_environment()
    dump(EV/(label+'.json'),dict(start=start,env=env,cases=len(whole),trials=len(result),native_service_agree=agreement,differences=diff,negative_and_positive=counts))
    print(label,counts,agreement,'mismatch',diff[:8])
    print([(x['id'],x['names'] or '-',x['visible_preserved']) for x in whole if x['family'] not in ('standard','surrogate','negative') or x['id'] in ('teaching_literal','tool_echo')])
if __name__=='__main__':main()
