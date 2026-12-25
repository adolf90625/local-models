"""CPU only. Test possible character cuts without generating or executing a command."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offline import *
from body_n0 import X,Z,CMD,xml,parser,server,run_case,request
def main():
    cases=[
      ('bare',Z,X,'exec_command',CMD),
      ('alias','检查后继续。\n',xml('exec',{'cmd':'MARKER_02'}),'exec_command',{'cmd':'MARKER_02'}),
      ('patch',Z,xml('apply_patch',{'input':'第 1 行\n第 1 行\n第 2 行'}),'apply_patch',{'input':'第 1 行\n第 1 行\n第 2 行'}),
      ('thinking','',X,'exec_command',CMD)]
    report=[]
    for shape,prefix,full,fn,params in cases:
        if shape=='alias':prefix=Z+prefix
        for stop in ('length','cancel','stop'):
            count=bad=early=tag=0;badcuts=[]
            for n in range(1,len(full)+1):
                x=dict(id=shape,family='check',mode='cut',body=prefix+full[:n],expected=fn,args=params,finish=stop,declarations='usual')
                row,_,txt=run_case(x,'char')
                expected=stop=='stop' and n==len(full)
                ok=(row['exact'] and row['complete']==1 and row['first']=='finish') if expected else not row['any_emit'] and not row['sim_received']
                count+=1;bad+=int(not ok);early+=int(row['first'].startswith('feed'));tag+=int('<tool_call>' in txt)
                if not ok:badcuts.append(n)
            report.append(dict(shape=shape,end=stop,positions=count,failures=bad,early=early,visible_tag=tag,failed_offsets=' '.join(map(str,badcuts))))
    table(EV/'cuts.csv',report)
    dump(EV/'cuts.json',dict(env=check_environment(),positions=sum(x['positions'] for x in report),failures=sum(x['failures'] for x in report)))
    print([(r['shape'],r['end'],r['positions'],r['failures'],r['early'],r['visible_tag']) for r in report])
if __name__=='__main__':main()
