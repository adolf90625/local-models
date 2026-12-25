"""Audit the recorded N0 trials. No generation or serving."""
from pathlib import Path
import sys,difflib,collections
sys.path.insert(0,str(Path(__file__).resolve().parent))
from offline import *
prev=P/'M5remake-G1-CPU-V1.2-20261223'
def main():
    v12=read(prev/'evidence/review.json')
    for k,v in v12['files'].items():assert sha(prev/k)==v,k
    src=csvread(EV/'sources.csv')
    for row in src:assert sha(Path(row['Path']))==row['Hash'].lower()
    module=LOCAL/'serve/frontend.py'
    changed=[str(p.relative_to(LOCAL).as_posix()) for p in LOCAL.rglob('*.py') if sha(p)!=sha(prev/p.relative_to(ROOT))]
    assert changed==['serve/frontend.py']
    afterhash=sha(module);beforehash=sha(prev/'candidate/serve/frontend.py')
    assert beforehash==read(prev/'evidence/after.json')['env']['frontend_sha256']
    patch=''.join(difflib.unified_diff(rd(prev/'candidate/serve/frontend.py').splitlines(True),rd(module).splitlines(True),
                  fromfile='V1.2/serve/frontend.py',tofile='V1.3/serve/frontend.py',n=2))
    (EV/'frontend.diff').write_text(patch,encoding='utf8')
    for part in ('before','args-before','after','args-after','cuts','spot'):
        doc=read(EV/(part+'.json'));env=doc.get('env',doc)
        assert not env['forbidden_events'] and env['cpu_only'] and env['control']=='0.1.92'
        assert env['server_sha256']==sha(C/'serve/server.py')==sha(LOCAL/'serve/server.py')
        assert env['frontend_sha256']==(beforehash if 'before' in part else afterhash)
        if part in ('before','after'):
            assert doc['native_service_agree']==59 and not doc['differences']
    index={}
    def read_pairs(prefix,n):
        old=csvread(EV/(prefix+'before.csv'));new=csvread(EV/(prefix+'after.csv'))
        assert len(old)==len(new)==3*n
        pairs=[]
        for a,b in zip(old,new):
            assert (a['id'],a.get('mode'),a['split'])==(b['id'],b.get('mode'),b['split'])
            if prefix:
                assert a['group']==b['group'] and a['same']==b['same']=='True'
                assert a['stop']==a['service_stop']==b['stop']==b['service_stop']
                if b['group']!='ambiguous':assert b['passed']=='True' and b['early']=='False'
            if b['split']=='whole':pairs.append((a,b))
        assert len(pairs)==n
        return pairs
    original=read_pairs('',63);targets=read_pairs('args-',43)
    def count(group,k):
        return [sum(p[i][k]=='True' for p in group) for i in [0,1]]
    for kind in ('standard','negative','surrogate','example','echo','legit','multi','control','boundary','cutoff'):
        group=[x for x in original if x[0]['family']==kind]
        index[kind]=dict(n=len(group),emit=count(group,'any_emit'),exact=count(group,'exact'))
    assert index['standard']['exact']==[10,10] and index['negative']['emit']==[3,0] and index['surrogate']['exact']==[9,9]
    assert [x[1]['id'] for x in original if x[0]['any_emit']!=x[1]['any_emit']]==['unknown_field','incomplete','repeated_fragment']
    for x,y in original:
        if x['family'] in ('standard','surrogate','legit','multi'):
            assert x['exact']==y['exact']=='True' and y['wire_equal']==y['ids_unique']=='True'
        if y['family'] in ('negative','example','echo'):
            assert y['any_emit']=='False' and int(y['sim_received'])==int(y['complete'])==0
    table(EV/'pairs.csv',[dict(id=b['id'],group=b['group'],stop=b['stop'],before_emit=a['emitted'],after_emit=b['emitted'],
        before_early=a['early'],after_early=b['early'],before_wire=a['wire'],after_wire=b['wire'],before_complete=a['collected'],
        after_complete=b['collected'],exact_before=a['exact'],exact_after=b['exact'],service_matches=b['same'],passed=b['passed']) for a,b in targets])
    bytype={}
    for key in ('original','schema','repeat','cut','positive','ambiguous'):
        pairs=[x for x in targets if x[1]['group']==key]
        bytype[key]=dict(n=len(pairs),emit=count(pairs,'emitted'),exact=count(pairs,'exact'),early=count(pairs,'early'))
    cut=csvread(EV/'cuts.csv')
    assert len(cut)==12 and all(int(r['failures'])==int(r['early'])==int(r['visible_tag'])==0 for r in cut)
    assert csvread(EV/'spot.csv')==csvread(prev/'evidence/spot.csv')
    result=dict(start='2026-12-23T22:47:55+08:00',audit=stamp(),source_files_unchanged=len(src),v12_artifacts_unchanged=len(v12['files']),
        changed=changed,base_frontend=beforehash,candidate_frontend=afterhash,legacy=index,target=bytype,
        cut_checks=sum(int(r['positions']) for r in cut),held_out_spot_unchanged=True,arm='N0',g4='untouched',gpu=False,dispatch=0)
    result['files']={p.relative_to(ROOT).as_posix():sha(p) for folder in (EV,CFG,ROOT/'checks') for p in folder.rglob('*')
                     if p.is_file() and p.name!='review.json'}
    dump(EV/'review.json',result)
    print('OK',result['audit'],result['cut_checks'],changed,bytype)
if __name__=='__main__':main()
