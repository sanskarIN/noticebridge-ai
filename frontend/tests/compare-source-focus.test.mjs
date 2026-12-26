// Focused source-contract checks; these do not replace native browser tests.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';
const app=fs.readFileSync(new URL('../src/App.tsx',import.meta.url),'utf8');
const findings=fs.readFileSync(new URL('../src/ReviewFindings.tsx',import.meta.url),'utf8');
const between=(str,start,end)=>{const left=str.indexOf(start),right=str.indexOf(end,left);assert(left>=0&&right>left);return str.slice(left,right).trim();};
const original={name:'same-name.pdf',size:12}, replacement={name:'same-name.pdf',size:19};
function inputFixture({report=true,busy=false}={}){
  const calls=[];
  const set=(key)=>(value)=>calls.push([key,value]);
  const src=between(app,'  function setSource(', '  function onDropSource(')
    .replace('role: DocumentRole, file: File | null','role, file');
  const sandbox={report:report?{}:null, pending:busy,original,revised:{name:'rev.pdf',size:12},
    MAX_FILE_BYTES:30, t:{original:'Original notice',revised:'Updated notice', invalidFile:'invalid'},
    rejectUpload:(...args)=>calls.push(['reject',...args]), clearComparison:()=>calls.push(['clear']),
    setSourcesChangedNotice:set('notice'),setUploadErrors:set('errors'),setSourceProblems:set('problems'),
    setOcrPages:set('pages'),setOriginal:set('original'),setRevised:set('revised')};
  vm.createContext(sandbox);
  vm.runInContext(src,sandbox);
  return {calls,sandbox};
}
test('valid same-name update clears old report and announces exact role, without touching the other file',()=>{
  const {calls,sandbox}=inputFixture(); sandbox.setSource('original',replacement);
  assert.equal(calls[0][0],'clear');
  assert.match(calls[1][1],/^Original notice replaced\. Previous comparison cleared\. Run Compare again\.$/);
  assert.deepEqual(calls.at(-1),['original',replacement]);
  assert(!calls.some(([k])=>k==='revised'));
});
test('remove gives the next action for the missing slot',()=>{
  const {calls,sandbox}=inputFixture(); sandbox.setSource('revised',null);
  assert.deepEqual(calls.at(-1),['revised',null]);
  assert.equal(calls[1][1],'Updated notice removed. Previous comparison cleared. Select a replacement before comparing.');
});
test('bad or canceled input cannot claim invalidation; initial upload is not replacement',()=>{
  const bad=inputFixture(); bad.sandbox.setSource('original',{name:'invalid.txt',size:1});
  assert.deepEqual(bad.calls,[['reject','original','invalid']]);
  const clean=inputFixture({report:false});clean.sandbox.setSource('original',replacement);
  assert(!clean.calls.some(([k])=>k==='notice'));
  assert.match(app,/if \(selected\) setSource\(id, selected\);/);
});
test('swap follows clear and announces it; pending swap changes nothing',()=>{
  const valid=inputFixture();valid.sandbox.swapSources();
  assert.equal(valid.calls[0][0],'clear');
  assert.equal(valid.calls[1][1],'Notices swapped. Previous comparison cleared. Run Compare again.');
  assert.equal(valid.calls.find(([k])=>k==='revised')[1],original);
  const busy=inputFixture({busy:true});busy.sandbox.swapSources();
  assert.equal(busy.calls.length,0);
});
test('real modal cleanup branch restores a connected opener only when focus is lost',()=>{
  const snippet=between(app,'      if (previousFocus?.isConnected','    };\n  }, [activePreview]);');
  const body={}; let restored=0;
  const evaluate=(isConnected,activeElement)=>vm.runInNewContext(snippet,{
    previousFocus:{isConnected,focus:()=>restored++},document:{activeElement,body}});
  evaluate(true,body);
  evaluate(false,body);
  evaluate(true,{replacementInput:true});
  assert.equal(restored,1);
});
test('onOpen passes the explicit source button and distinct screen reader destination',()=>{
  const expr=between(findings,'  const sourceLabel = ', ';\n  return <div className="evidence-card">').replace('const sourceLabel = ','');
  const t={open:'Open PDF page',original:'Original notice',revised:'Updated notice',page:'Page'};
  assert.equal(vm.runInNewContext(expr,{t,evidence:{document_id:'original',page:1},category:'Deadline'}),
    'Open PDF page: Original notice, Page 1, Deadline');
  assert.equal(vm.runInNewContext(expr,{t,evidence:{document_id:'revised',page:2},category:'Fee'}),
    'Open PDF page: Updated notice, Page 2, Fee');
  assert.match(findings,/aria-label=\{sourceLabel\}\s+onClick=\{event => onOpen\(event\.currentTarget, evidence\)\}/);
  assert.match(findings,/aria-description=.*original Page.*updated Page/);
  assert.match(findings,/onCompareSources\(event\.currentTarget, original, revised\)/);
  assert.match(app,/previewReturnFocusRef\.current = opener;/);
  assert.match(app,/onOpen=\{openSourceFrom\} onCompareSources=\{openSourceFrom\}/);
});
test('invalidation copy occupies existing persistent comparison live region; report remains gated',()=>{
  assert.match(app,/className="upload-readiness" role="status">\s+\{sourcesChangedNotice \|\| readiness\}/);
  assert.match(app,/setReport\(null\);[\s\S]*?setChecked\(new Set\(\)\);[\s\S]*?setPreview\(null\);/);
  assert.match(app,/else clearComparison\(\);[\s\S]*?setPending\(true\);/);
  assert.match(app,/\{report && <section className="results"/);
});
