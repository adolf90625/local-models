"""Targeted N0 offline probes; generated text and parameter values are synthetic. Only counts are saved."""
import sys,threading,collections
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offline import *
from g1 import X,Z,xml,CMD,DECL,parts,server,parser,from_stream,cases
class CutTape(Tape):
    def generate(self,prompt,room,sampling,cancel):
        self.prompt=list(prompt);self.count+=1
        yield from self.tok.encode(self.payload,parse_special=True)
        if self.end=='cancel':cancel.set()
        elif self.end=='stop':yield 248046
def tests():
    results=[]
    def test(label,group,body,expected=None,end='stop'):
        results.append((label,group,body,expected or [],end))
    for x in cases():
        if x['id'] in ('unknown_field','incomplete','repeated_fragment'):
            test(x['id'],'original',x['body'],end=x['finish'])
    cmd=lambda a:xml('exec_command',a)
    patch=lambda val:xml('apply_patch',{'input':val})
    num=lambda value:xml('measure',{'n':value})
    bad=cmd({'wrong':'TEST'})
    pair=lambda a,b:'<tool_call>\n<function=exec_command>\n<parameter=cmd>\n'+a+'\n</parameter>\n<parameter=cmd>\n'+b+'\n</parameter>\n</function>\n</tool_call>'
    test('required_absent','schema',Z+cmd({'workdir':'TEST'}))
    test('extra_field','schema',Z+cmd(dict(CMD,extra='X')))
    test('empty_command','schema',Z+cmd({'cmd':'  '}))
    test('wrong_type','schema',Z+num('false'))
    test('invalid_number','schema',Z+num('not_a_number'))
    test('bad_nested','schema',Z+xml('measure',{'n':'2','opts':'{"show":2}'}))
    test('bad_enum','schema',Z+xml('measure',{'n':'2','mode':'other'}))
    test('duplicate_json_key','repeat',Z+xml('measure',{'n':'2','opts':'{"show":true,"show":false}'}))
    test('wrong_in_think','schema',bad+'</think>')
    test('wrong_after_intro','schema',Z+'Next.\n'+bad)
    test('bad_second','schema',Z+X+'\n'+bad)
    test('duplicate_key_same','repeat',Z+pair('A','A'))
    test('duplicate_key_conflict','repeat',Z+pair('A','B'))
    test('duplicate_key_think','repeat',pair('A','B')+'</think>')
    test('two_blocks','repeat',Z+cmd({'cmd':'A\nB\nA\nB'}))
    test('alias_repeat','repeat',Z+xml('exec',{'cmd':'ABC\nABC'}))
    test('repeat_after_intro','repeat',Z+'Checking:\n'+cmd({'cmd':'A\nA'}))
    test('missing_wrapper','cut',Z+X.split('</tool_call>')[0])
    test('missing_function_close','cut',Z+X.replace('</function>',''))
    test('missing_parameter_close','cut',Z+X.replace('</parameter>',''))
    test('think_missing_wrapper','cut',X.split('</tool_call>')[0])
    test('in_value_natural','cut',Z+X.split('</parameter>')[0])
    test('second_interrupted','cut',Z+X+'\n'+X.split('</parameter>')[0],end='length')
    test('length_after_close','cut',Z+X,end='length')
    test('cancel_after_close','cut',Z+X,end='cancel')
    test('cancel_in_value','cut',Z+X.split('</parameter>')[0],end='cancel')
    test('length_thinking','cut',X+'</think>',end='length')
    test('cancel_thinking','cut',X+'</think>',end='cancel')
    for label,value in [('patch_same_lines','+TEST\n+TEST'),('quote_markers','TEXT\n<parameter=cmd>item</parameter>\nEND'),('unicode','修订\nA\nA\nB\nB')]:
        test(label,'positive',Z+patch(value),[('apply_patch',dict(input=value))])
    for label,value in [('repeat_substring','ABAB'),('nonidentical','A\nA\nB'),('multiline','ALPHA\nBETA'),('quoted_repeat','"A A"')]:
        test(label,'positive',Z+cmd({'cmd':value}),[('exec_command',dict(cmd=value))])
    test('paired_fields','positive',Z+cmd({'cmd':'HERE','workdir':'HERE'}),[('exec_command',{'cmd':'HERE','workdir':'HERE'})])
    test('typed_valid','positive',Z+xml('measure',{'n':'3','mode':'quick','opts':'{"show":true}'}),[('measure',dict(n=3,mode='quick',opts={'show':True}))])
    test('valid_pair','positive',Z+X+'\n'+patch('B'),[('exec_command',CMD),('apply_patch',dict(input='B'))])
    test('same_value_intentional','ambiguous',Z+cmd({'cmd':'ALPHA\nALPHA'}),[('exec_command',dict(cmd='ALPHA\nALPHA'))])
    test('distinct_calls_same_arguments','ambiguous',Z+X+'\n'+X,[('exec_command',CMD),('exec_command',CMD)])
    return results
def judge(chunks,expected):
    why,wires=from_stream(chunks)
    end=server.openai_collect(chunks)['choices'][0]
    calls=end['message'].get('tool_calls',[])
    content=end['message'].get('content') or ''
    try:
        a=[(fn,json.loads(arg)) for ident,fn,arg in wires]
        b=[(x['function']['name'],json.loads(x['function']['arguments'])) for x in calls]
    except ValueError:a=b=None
    ok=bool(expected and why=='tool_calls' and end['finish_reason']==why and a==b==expected and len(set(i for i,_,_ in wires))==len(expected))
    return dict(wire=len(wires),collected=len(calls),end=why,exact=ok,raw_tag='<tool_call>' in content)
def main():
    phase=sys.argv[1];assert phase in ('before','after')
    tok,tpl=tokenizer()
    spec=declared('measure',['n'])
    spec['function']['parameters']['properties']={'n':{'type':'integer'},'mode':{'type':'string','enum':['quick','full']},
         'opts':{'type':'object','properties':{'show':{'type':'boolean'}},'additionalProperties':False}}
    report=[]
    for label,group,body,expected,finish in tests():
        req=dict(messages=[dict(role='user',content='SYNTHETIC_USER')],tools=DECL+[spec],reasoning_effort='high',stream=True)
        msgs,tools,kw=server.openai_to_messages(req)
        assert all(x['parameters'].get('additionalProperties') is False for x in tools)
        svc=service(server.Service,tok,tpl,False)
        svc.engine=CutTape(tok);svc.engine.end=finish;svc.engine.payload=body
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            ids,thinking,maximum=svc.prepare(msgs,tools,kw,393216)
            stop=threading.Event()
            pairs=list(svc.run(ids,thinking,tools,maximum,req,stop,declared_only=True))
            response=list(server.openai_chunks(svc,req,ids,thinking,tools,maximum,stop,run=iter(pairs)))
        assert svc.engine.count==1 and svc.engine.prompt==ids
        native=judge(response,expected)
        svc_finish=[val['finish'] for kind,val in pairs if kind=='done']
        service_emit=any(k=='event' and v.kind.startswith('tool_') for k,v in pairs)
        for split in ('whole','boundary','char'):
            parser0=parser(thinking=True,tools=tools,stream_tools=True,recover=False,declared_only=True)
            ev=[]
            for segment in parts(body,split):ev.extend(parser0.feed(segment))
            early=any(v.kind.startswith('tool_') for v in ev)
            ev.extend(parser0.finish(finish))
            emit=any(v.kind.startswith('tool_') for v in ev)
            run=[('event',v) for v in ev]+[('done',dict(finish=finish,completion_tokens=1))]
            stream=list(server.openai_chunks(svc,req,[],True,tools,128,threading.Event(),run=iter(run)))
            result=judge(stream,expected)
            matches=all(result[k]==native[k] for k in ('wire','collected','exact','end')) and service_emit==emit
            safe=not (emit or result['wire'] or result['collected'] or service_emit or native['wire'] or native['collected'])
            passed=matches and svc_finish==[finish] and ((result['exact'] and not early) if expected else safe)
            report.append(dict(id=label,group=group,split=split,stop=finish,service_stop='/'.join(svc_finish),early=early,emitted=emit,
                               service_emitted=service_emit,service_wire=native['wire'],service_collected=native['collected'],same=matches,passed=passed,**result))
    table(EV/('args-'+phase+'.csv'),report)
    groups=collections.defaultdict(list)
    for r in report:
        if r['split']=='whole':groups[r['group']].append(r)
    for g,rr in groups.items():
        print(g,len(rr),'emit',sum(x['emitted'] for x in rr),'early',sum(x['early'] for x in rr),'exact',sum(x['exact'] for x in rr),'fails',[x['id'] for x in rr if not x['passed']] if phase=='after' else '')
    print('inconsistent',set(r['id'] for r in report if r['service_stop']!=r['stop'] or not r['same']))
    dump(EV/('args-'+phase+'.json'),dict(env=check_environment(),cases=len(tests()),records=len(report)))
if __name__=='__main__':main()
