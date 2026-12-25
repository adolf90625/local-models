'use strict';
const writer=process.stdout.write.bind(process.stdout);
const Mocha=require('mocha');
const tests=JSON.parse(process.argv[1]);
const failures=[],pass=[],skip=[];
const m=new Mocha({timeout:5000,reporter:function(r){
  r.on('pass',t=>pass.push(t.fullTitle()));
  r.on('pending',t=>skip.push(t.fullTitle()));
  r.on('fail',(t,e)=>failures.push([t.fullTitle(),String(e.message).slice(0,300)]));
}});
if(process.argv[2]==='should') require('should');
for (const name of tests) {
  m.suite.emit('pre-require',global,name,m);
  const a=require('./'+name);
  m.suite.emit('require',a,name,m);
  m.suite.emit('post-require',global,name,m);
}
m.run(n=>{
  writer('\n@@RESULT@@'+JSON.stringify({passed:pass.length,skipped:skip.length,failed:failures.length,reasons:failures.slice(0,5)})+'\n');
  process.exitCode=n?1:0;
});
