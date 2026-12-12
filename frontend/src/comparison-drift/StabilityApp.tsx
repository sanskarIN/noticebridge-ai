/**
 * Private, browser-only multi-run comparison stability workbench.
 *
 * This is not a real-notice timeline or an issuer authentication system.
 * Each run is a reanalysis of exactly the same pair of PDF byte hashes.
 */
import {useEffect, useMemo, useRef, useState, type FormEvent} from 'react';
import {
 importStability,stabilitySummary,RISK_FLAGS,
 type StabilityAudit,type StabilityRow,type PageQueue,type RiskFlag,
} from './stability.ts';
import './stability.css';

type RiskFilter='all'|'any'|'stable'|RiskFlag;
type SourceFilter='all'|'original'|'revised'|'both'|'ocr';
type SortMode='severity'|'first'|'last'|'status'|'digest';
const PAGE_SIZE=20;
const FLAGS:Record<RiskFlag,string>={
 intermittent_evidence:'Evidence missing in some runs',
 duplicate_evidence:'Duplicate or ambiguous evidence pairing',
 changed_machine_conclusion:'Machine conclusion changed',
 status_changed:'Finding classification changed',
 matching_method_changed:'Matching method changed',
 ocr_needs_review:'OCR source needs visual review',
 checklist_membership_changed:'Review checklist membership changed',
};
const ZERO_FILES:File[]=[];
function compactHash(value:string){return `${value.slice(0,12)}…${value.slice(-8)}`;}
function explainError(error:unknown){
 return error instanceof Error?error.message.slice(0,220):'The imported analysis series is not valid';
}
function saveFile(filename:string,value:unknown){
 const payload=JSON.stringify(value,null,2)+'\n';
 const url=URL.createObjectURL(new Blob([payload],{type:'application/json;charset=utf-8'}));
 const link=document.createElement('a');
 link.href=url;link.download=filename;link.click();
 window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function matchRow(row:StabilityRow,risk:RiskFilter,source:SourceFilter,query:string){
 if(risk==='stable'&&!row.stable_in_all_runs)return false;
 if(risk==='any'&&row.stable_in_all_runs)return false;
 if(risk!=='all'&&risk!=='stable'&&risk!=='any'&&!row.flags.includes(risk))return false;
 const roles=new Set(row.source_pages.map(p=>p.role));
 if(source==='ocr'&&!row.source_pages.some(p=>p.extraction==='ocr'))return false;
 if(source==='both'&&roles.size!==2)return false;
 if(source==='original'&&!(roles.size===1&&roles.has('original')))return false;
 if(source==='revised'&&!(roles.size===1&&roles.has('revised')))return false;
 if(!query)return true;
 const values=[row.evidence_sha256,row.category,...row.status_history.flatMap(x=>[
  x.finding_id,x.status,x.match_method,String(x.run)]),
 ...row.source_pages.map(x=>`${x.role} ${x.page} ${x.extraction}`)];
 return values.some(v=>v.toLowerCase().includes(query));
}
function sortedRows(rows:StabilityRow[],mode:SortMode):StabilityRow[]{
 const result=[...rows];
 return result.sort((a,b)=>{
  if(mode==='severity')return b.review_priority-a.review_priority||
   a.evidence_sha256.localeCompare(b.evidence_sha256);
  if(mode==='first')return (a.status_history[0]?.run??0)-(b.status_history[0]?.run??0)||
   a.evidence_sha256.localeCompare(b.evidence_sha256);
  if(mode==='last')return (b.status_history.at(-1)?.run??0)-(a.status_history.at(-1)?.run??0)||
   a.evidence_sha256.localeCompare(b.evidence_sha256);
  if(mode==='status')return (a.status_history.at(-1)?.status??'').localeCompare(
   b.status_history.at(-1)?.status??'')||a.evidence_sha256.localeCompare(b.evidence_sha256);
  return a.evidence_sha256.localeCompare(b.evidence_sha256);
 });
}
function SourcePages({pages}:{pages:StabilityRow['source_pages']}){
 return <ul className="stability-sources">{pages.map((ref,i)=><li key={`${ref.role}-${ref.page}-${i}`}>
  {ref.role==='original'?'Original':'Updated'} · page {ref.page}
  {ref.extraction==='ocr'&&<strong> · OCR</strong>}
 </li>)}</ul>;
}
function Timeline({row}:{row:StabilityRow}){
 return <div className="stability-timeline" role="group" aria-label="Run-by-run conclusion history">
  <table><caption>Analysis history for {compactHash(row.evidence_sha256)}</caption>
   <thead><tr><th scope="col">Run</th><th scope="col">Finding ID</th>
    <th scope="col">Classification</th><th scope="col">Method</th>
    <th scope="col">In checklist</th><th scope="col">OCR citations</th></tr></thead>
   <tbody>{row.status_history.map((state,i)=><tr key={`${state.run}-${state.finding_id}-${i}`}>
    <td>{state.run}</td><td><code>{state.finding_id}</code></td>
    <td>{state.status.replaceAll('_',' ')}</td><td>{state.match_method.replaceAll('_',' ')}</td>
    <td>{state.checklist?'Yes':'No'}</td><td>{state.ocr_citation_count}</td>
   </tr>)}</tbody>
  </table>
  <p>These are machine findings, not verified amendments. Check both PDFs and
   their issuing organizations before acting.</p>
 </div>;
}
function ResultRow({row,expanded,onToggle}:{row:StabilityRow;expanded:boolean;
 onToggle:()=>void}){
 const id=`stability-${row.evidence_sha256}`;
 return <article className="stability-item">
  <div className="stability-item-head">
   <div><strong>{row.category} · {row.stable_in_all_runs?'Stable analysis':'Review analysis drift'}</strong>
    <p>Evidence identity <code>{compactHash(row.evidence_sha256)}</code>
     {' '}· in {row.presence_count} run(s), {row.occurrence_count} occurrence(s)</p>
    <SourcePages pages={row.source_pages}/>
   </div>
   <button type="button" aria-expanded={expanded} aria-controls={id}
    onClick={onToggle}>{expanded?'Hide history':'Inspect run history'}</button>
  </div>
  {row.flags.length>0&&<ul className="stability-flags">
   {row.flags.map(flag=><li key={flag}>{FLAGS[flag]}</li>)}
  </ul>}
  {expanded&&<div id={id} className="stability-details"><Timeline row={row}/></div>}
 </article>;
}
function FilePanel({files,onChange}: {files:File[];onChange:(files:File[])=>void}){
 function move(index:number,next:number){
  if(next<0||next>=files.length)return;
  const updated=[...files];[updated[index],updated[next]]=[updated[next],updated[index]];
  onChange(updated);
 }
 return <div className="stability-files">
  <label><strong>Comparison JSON reports · ordered runs 1–16</strong>
   <input aria-label="Select analysis run JSON files" type="file" accept=".json,application/json"
    multiple onChange={e=>onChange([...e.currentTarget.files??ZERO_FILES])} />
  </label>
  <p>Choose at least two saved comparisons of the <strong>same exact PDF pair</strong>.
   File order determines the sequence. Reorder below when necessary.</p>
  <ol aria-label="Comparison run order">{files.map((file,index)=><li key={`${file.name}-${index}`}>
    <div><strong>Run {index+1}</strong><span>{file.name}</span>
     <small>{(file.size/1024).toFixed(1)} KiB</small></div>
    <div className="stability-order-actions">
     <button type="button" aria-label={`Move run ${index+1} earlier`}
      disabled={index===0} onClick={()=>move(index,index-1)}>↑</button>
     <button type="button" aria-label={`Move run ${index+1} later`}
      disabled={index===files.length-1} onClick={()=>move(index,index+1)}>↓</button>
     <button type="button" aria-label={`Remove run ${index+1}`}
      onClick={()=>onChange(files.filter((_,i)=>i!==index))}>Remove</button>
    </div>
   </li>)}</ol>
  {files.length>16&&<p className="stability-error" role="alert">At most 16 runs are supported.</p>}
 </div>;
}
function PageQueueList({items}:{items:PageQueue[]}){
 const [limit,setLimit]=useState(12);
 const shown=items.slice(0,limit);
 return <section className="stability-page-panel" aria-labelledby="stability-page-heading">
  <h3 id="stability-page-heading">Source pages to inspect</h3>
  <p>Page-level counts are not quote validation. This queue prioritizes checking
   text and OCR against the original PDFs.</p>
  <ol>{shown.map(row=><li key={`${row.role}-${row.page}`}>
   <strong>{row.role==='original'?'Original':'Updated'} · page {row.page}</strong>
   <span>{row.affected_distinct_evidence} evidence identities</span>
   <span>{row.ocr_evidence} OCR-based sources</span>
   {row.flags.length>0&&<small>{row.flags.map(f=>FLAGS[f]).join('; ')}</small>}
  </li>)}</ol>
  {limit<items.length&&<button type="button" onClick={()=>setLimit(x=>x+12)}>
   Show more source pages ({items.length-limit} remaining)
  </button>}
 </section>;
}
export default function StabilityApp(){
 const [files,setFiles]=useState<File[]>([]);
 const [review,setReview]=useState<File|null>(null);
 const [saved,setSaved]=useState<File|null>(null);
 const [audit,setAudit]=useState<StabilityAudit|null>(null);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState('');
 const [resultText,setResultText]=useState('');
 const [risk,setRisk]=useState<RiskFilter>('any');
 const [source,setSource]=useState<SourceFilter>('all');
 const [sort,setSort]=useState<SortMode>('severity');
 const [query,setQuery]=useState('');
 const [page,setPage]=useState(1);
 const [expanded,setExpanded]=useState<ReadonlySet<string>>(()=>new Set());
 const request=useRef(0);
 const heading=useRef<HTMLHeadingElement>(null);
 useEffect(()=>{if(audit)heading.current?.focus();},[audit]);
 useEffect(()=>()=>{request.current+=1;},[]);
 function invalidate(){
  request.current+=1;setAudit(null);setError('');setResultText('');setPage(1);
  setExpanded(new Set());setBusy(false);
 }
 function fileChange(setter:(value:File|null)=>void,value:File|null){
  invalidate();setter(value);
 }
 function listChange(next:File[]){invalidate();setFiles(next);}
 async function run(event:FormEvent<HTMLFormElement>){
  event.preventDefault();if(busy||files.length<2||files.length>16)return;
  const token=++request.current;
  setBusy(true);setError('');setAudit(null);
  try{
   const result=await importStability(files,review??undefined,saved??undefined);
   if(request.current!==token)return;
   setAudit(result.audit);setRisk('any');setSource('all');setSort('severity');
   setQuery('');setPage(1);setExpanded(new Set());
   setResultText(saved?'Saved assessment matched independent replay of every run.' :
    'Computed a new local assessment. Saved report SHA values were not checked against PDFs.');
  }catch(cause){
   if(request.current===token)setError(explainError(cause));
  }finally{
   if(request.current===token)setBusy(false);
  }
 }
 const rows=useMemo(()=>sortedRows((audit?.rows??[]).filter(row=>
  matchRow(row,risk,source,query.trim().toLowerCase())),sort),[audit,risk,source,query,sort]);
 const pages=Math.max(1,Math.ceil(rows.length/PAGE_SIZE));
 const currentPage=Math.min(page,pages);
 const shown=rows.slice((currentPage-1)*PAGE_SIZE,currentPage*PAGE_SIZE);
 function toggle(hash:string){
  setExpanded(current=>{
   const updated=new Set(current);
   if(updated.has(hash))updated.delete(hash);else updated.add(hash);
   return updated;
  });
 }
 return <div className="stability-app">
  <header><strong>NoticeBridge AI</strong><span>Offline source-analysis stability</span>
   <a href="/">Comparison workspace</a></header>
  <main><section className="stability-hero">
   <p className="stability-kicker">Private research &amp; evaluation</p>
   <h1>Spot unstable PDF-analysis findings across repeated runs</h1>
   <p>Compare up to sixteen saved analyses of the <em>same exact pair of source PDFs</em>.
    Find intermittent citations, changed classifications and OCR-only passages.
    Human review marks carry only when underlying evidence remains consistent in every run.</p>
  </section>
  <aside className="stability-warning" role="note"><strong>Use this as an audit, not a verdict.</strong>
   This page does not reopen the PDFs, authenticate their publishers, independently
   confirm any asserted change, identify reviewers or authorize a release.
   All imported files are handled locally in your browser.</aside>
  <section className="stability-panel" aria-labelledby="stability-import-heading">
   <h2 id="stability-import-heading">Import analysis series</h2>
   <form onSubmit={run}>
    <FilePanel files={files} onChange={listChange}/>
    <div className="stability-options">
     <label>Earlier reviewed finding IDs (optional)
      <input type="file" accept=".json,application/json" aria-label="Earlier review IDs"
       onChange={e=>fileChange(setReview,e.currentTarget.files?.[0]??null)}/>
      <small>JSON array, or an object containing only <code>review</code>.</small>
     </label>
     <label>Prior stability assessment to verify (optional)
      <input type="file" accept=".json,application/json" aria-label="Saved stability assessment"
       onChange={e=>fileChange(setSaved,e.currentTarget.files?.[0]??null)}/>
      <small>If selected, all fields must match independent browser replay.</small>
     </label>
    </div>
    <button type="submit" disabled={busy||files.length<2||files.length>16}>
     {busy?'Checking run evidence…':'Evaluate analysis stability'}
    </button>
    {error&&<p className="stability-error" role="alert">{error}</p>}
   </form>
  </section>
  {!audit&&<section className="stability-placeholder" aria-live="polite">
   Choose two or more ordered analysis JSON records to inspect stability.
  </section>}
  {audit&&<section className="stability-panel" aria-labelledby="stability-audit-heading">
   <div className="stability-heading"><div>
    <h2 id="stability-audit-heading" ref={heading} tabIndex={-1}>Source-analysis stability audit</h2>
    <p role="status">{resultText}</p>
   </div><div className="stability-actions">
    <button type="button" onClick={()=>saveFile('noticebridge-stability-summary.json',
     stabilitySummary(audit))}>Export quote-free summary</button>
    <button type="button" onClick={()=>saveFile('noticebridge-stability-private.json',
     audit)}>Export private detailed audit</button>
   </div></div>
   <div className="stability-metrics">
    <div><strong>{audit.run_count}</strong><span>Reanalysis runs</span></div>
    <div><strong>{audit.stable_evidence_count}</strong><span>Stable evidence identities</span></div>
    <div><strong>{audit.unstable_evidence_count}</strong><span>Unstable evidence identities</span></div>
    <div><strong>{audit.latest_review_tasks_pending}</strong><span>Latest checklist tasks pending</span></div>
   </div>
   <p className="stability-key">Run identity: <code>{compactHash(audit.series_sha256)}</code>
    {' '}· Human-review marks not carried: {audit.review_marks_not_carried}</p>
   <p className="stability-key">Coverage changed: {audit.coverage_changed?'Yes':'No'} ·
    Warnings changed: {audit.warnings_changed?'Yes':'No'} ·
    Semantic-assistance mode changed: {audit.semantic_assistance_changed?'Yes':'No'}</p>
   <aside className="stability-warning">
    {audit.human_review_required?'Unresolved review gates remain. Never treat machine consistency as verified issuer guidance.' :
     'These particular analysis outputs are stable. Their source authenticity and completeness remain unverified.'}
   </aside>
   <section className="stability-run-metrics"><h3>Run-level coverage</h3>
    <div className="stability-table-scroll"><table><thead><tr>
     <th scope="col">Run</th><th scope="col">Findings</th><th scope="col">Review tasks</th>
     <th scope="col">Coverage</th><th scope="col">Local AI</th><th scope="col">Warnings</th>
    </tr></thead><tbody>{audit.run_metrics.map(row=><tr key={row.run}>
     <th scope="row">{row.run}</th><td>{row.findings}</td><td>{row.review_tasks}</td>
     <td>{row.coverage}</td><td>{row.semantic_assistance}</td><td>{row.warning_count}</td>
    </tr>)}</tbody></table></div>
   </section>
   <section className="stability-review"><h3>Evidence review queue</h3>
    <div className="stability-filters">
     <label>Review signal
      <select aria-label="Review signal" value={risk} onChange={e=>{setRisk(e.target.value as RiskFilter);setPage(1);}}>
       <option value="any">Any unstable signal</option><option value="all">All evidence</option>
       <option value="stable">Stable evidence only</option>
       {RISK_FLAGS.map(flag=><option key={flag} value={flag}>{FLAGS[flag]}</option>)}
      </select>
     </label>
     <label>PDF source
      <select aria-label="PDF source" value={source} onChange={e=>{setSource(e.target.value as SourceFilter);setPage(1);}}>
       <option value="all">All source pages</option><option value="original">Original only</option>
       <option value="revised">Updated only</option><option value="both">Both PDFs</option>
       <option value="ocr">Any OCR source</option>
      </select>
     </label>
     <label>Search finding or page
      <input aria-label="Search source history" type="search" value={query}
       onChange={e=>{setQuery(e.target.value);setPage(1);}} placeholder="Finding ID, page, digest"/>
     </label>
     <label>Sort
      <select aria-label="Sort review queue" value={sort}
       onChange={e=>{setSort(e.target.value as SortMode);setPage(1);}}>
       <option value="severity">Review priority</option><option value="first">Earliest appearance</option>
       <option value="last">Most recent appearance</option><option value="status">Latest status</option>
       <option value="digest">Evidence digest</option>
      </select>
     </label>
    </div>
    <p role="status" className="stability-count">{rows.length} of {audit.evidence_count}
     {' '}evidence identities match the current filters.</p>
    {shown.map(row=><ResultRow key={row.evidence_sha256} row={row}
     expanded={expanded.has(row.evidence_sha256)} onToggle={()=>toggle(row.evidence_sha256)}/>) }
    {shown.length===0&&<p className="stability-placeholder">No evidence matches these filters.</p>}
    {pages>1&&<nav className="stability-pages" aria-label="Evidence history pages">
     <button type="button" disabled={currentPage===1}
      onClick={()=>setPage(value=>Math.max(1,value-1))}>Previous</button>
     <span>Page {currentPage} of {pages}</span>
     <button type="button" disabled={currentPage>=pages}
      onClick={()=>setPage(value=>Math.min(pages,value+1))}>Next</button>
    </nav>}
   </section>
   <PageQueueList key={audit.series_sha256} items={audit.review_page_queue}/>
   <details className="stability-limitations"><summary>Limitations and non-claims</summary>
    <ul>{audit.limitations.map(item=><li key={item}>{item}</li>)}</ul>
   </details>
  </section>}
  </main>
  <footer>Private source evidence · Offline · Never an official notice authority</footer>
 </div>;
}
