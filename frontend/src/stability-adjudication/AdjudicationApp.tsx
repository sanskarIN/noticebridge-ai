/** Coordinator-only local inspection of blinded third-review outcomes.
 *
 * The adjudicator never uses this page. It contains earlier human outcomes,
 * private PDF quotes and source corrections. Import is explicit; data are held
 * only in browser memory and no API request transmits review artifacts.
 */
import {useMemo,useRef,useState,type ChangeEvent} from 'react';
import {
 importAdjudicationFiles,quoteFreeSummary,type VerifiedAdjudication,
 type AdjudicatedCase,type Outcome,
} from './audit.ts';
import './adjudication.css';

type State={index:File|null;first:File|null;blank:File|null;
 completed:File|null;result:File|null};
type Filter='all'|'human_review'|'source_issue'|'matched'|'uncertain';
const names=[
 ['index','Private adjudication coordinator index'],
 ['first','Earlier two-reviewer reconciliation'],
 ['blank','Original blank third-review packet'],
 ['completed','Completed independent third-review form'],
 ['result','Saved adjudication result'],
] as const;
const filterText:Record<Filter,string>={
 all:'All inspected cases',human_review:'Further review required',
 source_issue:'Source correction needed',matched:'Third reviewer found a source match',
 uncertain:'Third reviewer could not decide',
};
const statusText:Record<Outcome,string>={
 adjudicated_source_match:'Source match reported',
 adjudicated_source_issue:'Possible source defect',
 adjudicator_uncertain:'Unresolved human uncertainty',
};
const empty:State={index:null,first:null,blank:null,completed:null,result:null};
function save(name:string,data:unknown):void{
 const file=new Blob([JSON.stringify(data,null,2)+'\n'],
  {type:'application/json;charset=utf-8'});
 const url=URL.createObjectURL(file);
 const link=document.createElement('a');link.href=url;link.download=name;
 link.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function note(error:unknown):string{
 return error instanceof Error?error.message.slice(0,220):
  'Could not verify the private source-adjudication records';
}
function verdict(row:AdjudicatedCase,filter:Filter):boolean{
 if(filter==='all')return true;
 if(filter==='human_review')return row.needs_further_human_review;
 if(filter==='source_issue')return row.needs_source_correction;
 if(filter==='matched')return row.outcome==='adjudicated_source_match';
 return row.outcome==='adjudicator_uncertain';
}
export default function AdjudicationApp(){
 const [files,setFiles]=useState<State>(empty);
 const [audit,setAudit]=useState<VerifiedAdjudication|null>(null);
 const [loading,setLoading]=useState(false);
 const [error,setError]=useState('');
 const [selected,setSelected]=useState<Filter>('all');
 const [search,setSearch]=useState('');
 const [expanded,setExpanded]=useState<Set<string>>(()=>new Set());
 const [resetKey,setResetKey]=useState(0);
 const version=useRef(0);
 const filtered=useMemo(()=>audit?.result.outcomes.filter(row=>{
  if(!verdict(row,selected))return false;
  const term=search.trim().toLowerCase();
  return !term||row.case_id.includes(term)||row.evidence_sha256.includes(term);
 })??[],[audit,selected,search]);
 const allFiles=names.every(([key])=>files[key]!==null);
 function changeFile(key:keyof State,event:ChangeEvent<HTMLInputElement>){
  const file=event.currentTarget.files?.[0]??null;
  // Discard every previous conclusion immediately when any input changes.
  version.current+=1;
  setFiles(current=>({...current,[key]:file}));setAudit(null);setLoading(false);
  setError('');setExpanded(new Set());setSelected('all');setSearch('');
 }
 async function inspect(){
  if(!allFiles||loading)return;
  const current=++version.current;
  setLoading(true);setError('');setAudit(null);
  try{
   const source=names.map(([key])=>files[key]!);
   const result=await importAdjudicationFiles(source);
   if(current===version.current)setAudit(result);
  }catch(cause){if(current===version.current)setError(note(cause));}
  finally{if(current===version.current)setLoading(false);}
 }
 function toggle(id:string){setExpanded(current=>{
  const updated=new Set(current);
  if(updated.has(id))updated.delete(id);else updated.add(id);
  return updated;
 });}
 return <div className="adj-shell">
  <header className="adj-top"><strong>NoticeBridge AI</strong><span>Third-review coordinator</span>
   <a href="/stability-inspection.html">Blinded reviewer workbench</a></header>
  <main>
   <div className="adj-hero"><p className="adj-eyebrow">Local evidence assurance</p>
    <h1>Reconcile unresolved source inspection</h1>
    <p>This is a coordinator-only workbench. Do not share it with the third
     reviewer: it includes the earlier review outcomes and private source mapping.
     All five JSON files remain in this browser tab.</p>
   </div>
   <section className="adj-alert" aria-label="Review boundary">
    <strong>Human judgments are not issuer authentication.</strong>
    <p>Even a unanimous source match does not establish that a notice was issued by
     the claimed organization or that an action is officially required. A source
     defect must be corrected independently; release approval is always manual.</p>
   </section>
   <section className="adj-panel" aria-labelledby="adj-import-title">
    <h2 id="adj-import-title">Import five linked private records</h2>
    <p>Choose each file by its role, not by filename. A saved result is accepted
     only if the entire source chain, completed third review and calculated
     decisions pass independent checks.</p>
    <div className="adj-inputs">{names.map(([key,label],index)=><label key={`${key}-${resetKey}`}>
     <span>{index+1}. {label}</span>
     <input type="file" accept=".json,application/json"
      aria-label={label} onChange={e=>changeFile(key,e)}/>
     <small>{files[key]?'Selected local JSON':'Not selected'}</small>
    </label>)}</div>
    <div className="adj-actions"><button type="button" disabled={!allFiles||loading}
      onClick={()=>void inspect()}>{loading?'Checking source chain…':'Verify adjudication chain'}</button>
     <button type="button" onClick={()=>{
      version.current+=1;setResetKey(v=>v+1);
      setFiles(empty);setAudit(null);setError('');setLoading(false);
      setExpanded(new Set());
      setSelected('all');setSearch('');
     }}>Clear private workbench</button></div>
    {error&&<p role="alert" className="adj-error">{error}</p>}
    {loading&&<p role="status">Replaying source hashes and human outcomes locally…</p>}
   </section>
   {audit&&<>
    <section className="adj-panel" aria-labelledby="adj-summary-title">
     <h2 id="adj-summary-title" tabIndex={-1}>Verified private adjudication</h2>
     <p role="status">All five files passed source-linked consistency checks.
      The findings below are human source observations, not verified official changes.</p>
     <div className="adj-metrics">
      <div><strong>{audit.result.case_count}</strong><span>Third-review cases</span></div>
      <div><strong>{audit.result.counts.adjudicated_source_match}</strong><span>Source matches reported</span></div>
      <div><strong>{audit.result.counts.adjudicated_source_issue}</strong><span>Needs source correction</span></div>
      <div><strong>{audit.result.counts.adjudicator_uncertain}</strong><span>Still uncertain</span></div>
     </div>
     <p className="adj-fingerprint">Original PDF SHA-256: <code>{audit.index.source_fingerprints.original}</code></p>
     <p className="adj-fingerprint">Updated PDF SHA-256: <code>{audit.index.source_fingerprints.revised}</code></p>
     <p>Further human work: <strong>{audit.human_review_required?'Required':'No unresolved third-round source observations'}</strong>.</p>
     <div className="adj-actions">
      <button type="button" onClick={()=>save('noticebridge-adjudication-summary.json',
       quoteFreeSummary(audit))}>Export quote-free summary</button>
      <button type="button" onClick={()=>save('noticebridge-private-adjudication-result.json',
       audit.result)}>Export private result</button>
     </div>
    </section>
    <section className="adj-panel" aria-labelledby="adj-cases-title">
     <div className="adj-heading"><h2 id="adj-cases-title">Linked human source cases</h2>
      <p>Showing {filtered.length} of {audit.result.case_count} cases</p></div>
     <div className="adj-filters">
      <label>Review outcome <select value={selected} aria-label="Filter adjudication outcome"
       onChange={e=>setSelected(e.currentTarget.value as Filter)}>
       {Object.entries(filterText).map(([value,label])=><option key={value}
        value={value}>{label}</option>)}</select></label>
      <label>Source case ID or evidence digest <input type="search" value={search}
       aria-label="Search private source IDs" maxLength={72}
       onChange={e=>setSearch(e.currentTarget.value.toLowerCase())}/></label>
     </div>
     {filtered.length===0&&<p role="status">No source cases match these filters.</p>}
     <ol className="adj-case-list">{filtered.map(item=>{
      const original=audit.blank.cases.find(row=>row.case_id===item.case_id);
      const earlier=audit.first.outcomes.find(row=>row.case_id===item.case_id);
      const answer=audit.completed.answers.find(row=>row.case_id===item.case_id);
      const isOpen=expanded.has(item.case_id);
      return <li key={item.case_id}>
       <div className="adj-case-heading"><div><strong>{statusText[item.outcome]}</strong>
        <small>{item.case_id}</small></div>
        <button type="button" aria-expanded={isOpen}
         aria-label={`${isOpen?'Hide':'Inspect'} case ${item.case_id}`}
         onClick={()=>toggle(item.case_id)}>{isOpen?'Hide details':'Inspect details'}</button>
       </div>
       <p>First two reviewers: {earlier?.outcome.replaceAll('_',' ')}.
        {' '}Third reviewer: {answer?.quotation_check} quotation,
        {' '}{answer?.meaning_check.replaceAll('_',' ')} scope.</p>
       {item.needs_source_correction&&<p className="adj-defect">Source correction required before relying on this finding.</p>}
       {item.needs_further_human_review&&<p className="adj-defect">This source question remains open.</p>}
       {isOpen&&<div className="adj-case-detail">
        <p>Source evidence identity: <code>{item.evidence_sha256}</code></p>
        <ul>{original?.source_references.map((ref,i)=><li key={`${ref.role}-${ref.page}-${i}`}>
         <strong>{ref.role} PDF · page {ref.page}</strong>
         {ref.extraction==='ocr'&&<small>Machine OCR; manually verify text</small>}
         <blockquote>{ref.quote}</blockquote>
        </li>)}</ul>
        <p><strong>Private reviewer note:</strong> {answer?.note||'No note recorded'}</p>
       </div>}
      </li>;
     })}</ol>
    </section>
   </>}
  </main>
  <footer>Local coordinator review · No automatic release · No official source verification</footer>
 </div>;
}
