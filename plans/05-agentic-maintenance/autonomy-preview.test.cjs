/* Run with node --test autonomy-preview.test.cjs. No dependencies or network. */
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const test = require('node:test');
const page = fs.readFileSync(require('node:path').join(__dirname, 'autonomy-preview.html'), 'utf8');
const scripts = Array.from(page.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g), x=>x[1]);
const evaluate = vm.runInNewContext(scripts[0]+'\npreview');
const base={mode:'delegate',trigger:'chat',server:'x10',cap:'1',budget:'1',condition:'ok',led:true,power:true};
const decision=(id,p)=>evaluate({...base,...p}).find(x=>x.id===id).state;
test('selected changes only, in displayed order',()=>{
 assert.equal(decision('power',{}),'Run');
 assert.equal(decision('led',{}),'Stop');
 assert.equal(decision('led',{budget:'2'}),'Run');
 assert.equal(decision('led',{power:false}),'Run');
 assert.equal(decision('power',{power:false}),'Ask');
 assert.equal(decision('power',{condition:'decline'}),'Stop');
 assert.equal(decision('clear',{trigger:'admin',cap:'2',server:'lab'}),'Ask');
 assert.equal(decision('clear',{trigger:'chat',cap:'2',server:'lab'}),'Stop');
 assert.equal(decision('power',{trigger:'timer',schedule:true}),'Run');
});
test('all combinations respect grants, caps, stop conditions and budget',()=>{
 let cases=0;
 for(const mode of ['off','observe','assist','delegate'])
 for(const trigger of ['chat','timer','admin'])
 for(const server of ['x9','x10','lab'])
 for(const cap of ['0','1','2'])
 for(const budget of ['1','2'])
 for(const condition of ['ok','stale','busy','window','expired','decline'])
 for(let flags=0;flags<16;flags++){
  const p={mode,trigger,server,cap,budget,condition,paused:!!(flags&1),led:!!(flags&2),power:!!(flags&4),schedule:!!(flags&8)};
  const rows=evaluate(p);
  if(p.paused||mode==='off'||condition==='expired'||(trigger==='timer'&&!p.schedule))
    assert.ok(rows.every(x=>x.state==='Stop'));
  const writes=rows.slice(2).filter(x=>x.state==='Run');
  assert.ok(writes.length<=Number(budget));
  for(const x of writes){
   assert.ok(['power','led'].includes(x.id)&&p[x.id]);
   assert.ok(mode==='delegate'&&cap!=='0'&&server!=='x9');
   assert.ok(condition==='ok'||(condition==='decline'&&x.id!=='power'));
  }
  cases++;
 }
 assert.equal(cases,20736);
});
test('preview opens with no delegation, changes scope and pauses',()=>{
 const el=()=>({append(){},replaceChildren(...children){this.children=children},setAttribute(){}});
 const fields=Object.fromEntries([...page.matchAll(/id="([\w-]+)"/g)].map(m=>[m[1],el()]));
 fields.prefs.elements=Object.entries(base).map(([id,value])=>Object.assign(fields[id],{id,value,type:typeof value==='boolean'?'checkbox':'select',checked:false}));
 fields.mode.value='off';
 fields.server.selectedOptions=[{textContent:'X10'}];
 vm.runInNewContext(scripts.join('\n'),{document:{getElementById:id=>fields[id],createElement:el},queueMicrotask});
 assert.match(fields.summary.textContent,/Stop 7/);
 fields.mode.value='delegate';fields.power.checked=true;fields.prefs.onchange();
 assert.match(fields.summary.textContent,/Run 3/);
 fields.pause.onclick();assert.match(fields.summary.textContent,/Stop 7/);
});
