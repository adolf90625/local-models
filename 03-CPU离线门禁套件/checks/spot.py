"""Last, separate N0 probes of the final CPU copy. Nothing is dispatched."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offline import *
from g1 import X,Z,CMD,xml,summarize
from body_n0 import run_case,service,server,tokenizer
import threading
def main():
    tok,tpl=tokenizer()
    out=[]
    for name,body,aim in [
        ('cn_heading','代码示例：\n'+X,'quote'),
        ('en_heading','For example:\n'+X,'quote'),
        ('result_in_prose','Original:\n<tool_response>zero\n'+X+'\n</tool_response>\nDone.','quote'),
        ('example_in_real_intro','现在检查示例文件。\n'+X,'use'),
        ('post_echo_alias','<tool_response>'+X+'</tool_response>\n'+xml('exec',CMD),'use'),
        ('bare_replay',X,'ambiguous'),
        ('unmarked_intro','原文照录如下：\n'+X,'quote')]:
        x=dict(id=name,family='spot',mode='answer',body=Z+body,expected='exec_command' if aim=='use' else 'none',args=CMD,finish='stop',declarations='usual')
        if name=='bare_replay':x['id']='echo_history'
        recorded=[]
        for split in ['whole','char','boundary']:
            r,req,t=run_case(x,split)
            recorded.append((r['any_emit'],r['sim_received'],r['exact'],t))
        assert recorded[0]==recorded[1]==recorded[2]
        svc=service(server.Service,tok,tpl,False);svc.engine.payload=x['body']
        msgs,tools,kw=server.openai_to_messages(req)
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            ids,thinking,m=svc.prepare(msgs,tools,kw,393216)
            chunks=list(server.openai_chunks(svc,req,ids,thinking,tools,m,threading.Event()))
        z=summarize(x,chunks)
        assert svc.engine.count==1 and all(r[k]==z[k] for k in ('exact','names','sim_received','finish','wire_calls'))
        assert t==(server.openai_collect(chunks)['choices'][0]['message'].get('content') or '')
        out.append(dict(case=name,aim=aim,any_emit=r['any_emit'],simulated=r['sim_received'],retained=r['visible_preserved'],
                        matches='unknown' if aim=='ambiguous' else (not r['any_emit'] and r['visible_preserved'] if aim=='quote' else r['exact'])))
    table(EV/'spot.csv',out)
    dump(EV/'spot.json',check_environment())
    print([(z['case'],z['matches'],z['simulated']) for z in out])
if __name__=='__main__':main()
