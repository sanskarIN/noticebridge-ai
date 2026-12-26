/** Local browser checker for exported NoticeBridge chat references.
 *
 * This viewer intentionally avoids treating a successful report-level match
 * as evidence of an issuer's official authority or answer correctness.
 */
import {useEffect,useMemo,useRef,useState,type ChangeEvent} from 'react';
import {importChatAudit,safeChatSummary,type Audit,
 type CheckedCitation,type CheckedExchange} from './replay.ts';
import './chat-audit.css';

type Loaded={audit:Audit;reportName:string;transcriptName:string};
type CitationView='all'|'exact'|'unsupported';
type RoleFilter='all'|'original'|'revised';
const STATUS_LABEL={exact_report_citation:'Exact saved-report quotation',
 report_excerpt_citation:'Saved-report display excerpt',
 unknown_report_finding:'Unknown report finding ID',
 citation_not_in_finding:'Citation not present in this finding',
 unsupported_citation:'Unsupported evidence link'};
function brief(hash:string){return `${hash.slice(0,12)}…${hash.slice(-9)}`;}
function errorText(error:unknown){return error instanceof Error?
 error.message.slice(0,220):'Invalid local chat evidence';}
function download(value:unknown,name:string){
 const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+'\n'],
  {type:'application/json;charset=utf-8'}));
 try{
  const anchor=document.createElement('a');anchor.href=url;
  anchor.download=name;anchor.click();
 }finally{window.setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
function Input({label,description,onImport,disabled}:{label:string;
 description:string;onImport:(file:File)=>void;disabled?:boolean}){
 return <label className="chat-audit-import"><span><strong>{label}</strong>
  <small>{description}</small></span>
  <input type="file" accept=".json,application/json" disabled={disabled}
   onChange={(event:ChangeEvent<HTMLInputElement>)=>{
    const file=event.currentTarget.files?.[0];event.currentTarget.value='';
    if(file)onImport(file);
   }}/></label>;
}
function Metrics({value}:{value:Audit}){
 const rows:[string,number][]=[
  ['Question exchanges',value.exchange_count],
  ['Recorded citations',value.citation_count],
  ['Exact report quotations',value.exact_report_citation_count],
  ['Display excerpts',value.report_excerpt_citation_count],
  ['Unsupported citations',value.unsupported_citation_count],
  ['Unknown finding IDs',value.unrecognized_finding_id_count],
 ];
 return <div className="chat-audit-metrics">{rows.map(([label,amount])=><div key={label}>
  <strong>{amount}</strong><span>{label}</span>
 </div>)}</div>;
}
function CitationCard({row}:{row:CheckedCitation}){
 const exact=row.citation_result==='exact_report_citation';
 const excerpt=row.citation_result==='report_excerpt_citation';
 return <li className={`chat-audit-citation ${exact||excerpt?'exact':'unsupported'}`}>
  <div className="chat-audit-citation-head"><strong>{STATUS_LABEL[row.citation_result]}</strong>
   <span>Exchange {row.exchange_index} · source {row.citation_index}</span></div>
  <p>Finding <code>{row.finding_id}</code> · {row.source_role} PDF · page {row.page}</p>
  <p>SHA-256 of quoted text <code title={row.quote_sha256}>{brief(row.quote_sha256)}</code></p>
  <small>{exact?
   'This quotation and source location match the saved comparison. Not a PDF-byte replay.':
   excerpt?'The displayed excerpt and its location match the saved comparison, not a full quotation.':
   'This citation is unsupported by the saved comparison and requires review.'}</small>
 </li>;
}
function ExchangeCard({item}:{item:CheckedExchange}){
 return <article className="chat-audit-exchange">
  <div className="chat-audit-exchange-head">
   <h3>Question {item.exchange_index}</h3>
   <span>{item.kind} · {item.certainty}</span>
  </div>
  <p>Question SHA-256 <code title={item.question_sha256}>{brief(item.question_sha256)}</code></p>
  <dl><div><dt>Recorded citations</dt><dd>{item.citation_count}</dd></div>
   <div><dt>Exact report matches</dt><dd>{item.exact_citation_count}</dd></div>
   <div><dt>Display excerpts</dt><dd>{item.report_excerpt_citation_count}</dd></div>
   <div><dt>Unsupported</dt><dd>{item.unsupported_citation_count}</dd></div></dl>
  {item.unrecognized_finding_ids.length>0&&<p className="chat-audit-danger">
   Unrecognized finding IDs: {item.unrecognized_finding_ids.join(', ')}</p>}
  <small>Answer text is not independently validated, even if every citation matches.</small>
 </article>;
}
export default function ChatAuditApp(){
 const [reportFile,setReportFile]=useState<File|null>(null);
 const [transcriptFile,setTranscriptFile]=useState<File|null>(null);
 const [loaded,setLoaded]=useState<Loaded|null>(null);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState('');
 const [citationView,setCitationView]=useState<CitationView>('all');
 const [role,setRole]=useState<RoleFilter>('all');
 const [questionFilter,setQuestionFilter]=useState(0);
 const [showExchanges,setShowExchanges]=useState(true);
 const heading=useRef<HTMLHeadingElement>(null);
 const filtered=useMemo(()=>loaded?.audit.citations.filter(item=>{
  if(citationView==='exact'&&item.citation_result!=='exact_report_citation')return false;
  if(citationView==='unsupported'&&(item.citation_result==='exact_report_citation'||
   item.citation_result==='report_excerpt_citation'))return false;
  if(role!=='all'&&item.source_role!==role)return false;
  if(questionFilter!==0&&item.exchange_index!==questionFilter)return false;
  return true;
 })??[],[loaded,citationView,role,questionFilter]);
 useEffect(()=>{if(loaded)heading.current?.focus();},[loaded]);
 function changeReport(file:File){
  setReportFile(file);setLoaded(null);setError('');
 }
 function changeTranscript(file:File){
  setTranscriptFile(file);setLoaded(null);setError('');
 }
 async function verify(){
  if(!reportFile||!transcriptFile)return;
  setBusy(true);setError('');setLoaded(null);
  try{
   const result=await importChatAudit(reportFile,transcriptFile);
   setLoaded({audit:result.audit,reportName:reportFile.name,
    transcriptName:transcriptFile.name});
  }catch(cause){setError(errorText(cause));}
  finally{setBusy(false);}
 }
 return <div className="chat-audit-shell">
  <header className="chat-audit-header"><strong>NoticeBridge AI <span>· Chat evidence audit</span></strong>
   <a href="https://github.com/sanskarIN/noticebridge-ai">Project source</a></header>
  <main>
   <section className="chat-audit-hero">
    <p>Privacy-preserving offline review</p>
    <h1>Inspect the evidence behind exported PDF chat answers</h1>
    <p>Every reported quotation is checked against the saved comparison's actual
     finding, PDF role, page, words, and bounding box. The tool does not re-read
     PDFs or independently verify the answer's conclusions.</p>
   </section>
   <section className="chat-audit-workspace" aria-labelledby="chat-audit-import-title">
    <h2 id="chat-audit-import-title">1. Import your saved local artifacts</h2>
    <Input label="Comparison report JSON" description="Original NoticeBridge engine evidence"
     onImport={changeReport} disabled={busy}/>
    <Input label="Exported chat transcript JSON" description="Questions and citations from the chat workbench"
     onImport={changeTranscript} disabled={busy}/>
    <button type="button" disabled={!reportFile||!transcriptFile||busy}
     onClick={()=>void verify()}>{busy?'Auditing source citations…':'Verify recorded citations'}</button>
    {reportFile&&<p className="chat-audit-files">Report file selected: {reportFile.name}</p>}
    {transcriptFile&&<p className="chat-audit-files">Chat export selected: {transcriptFile.name}</p>}
    {error&&<p className="chat-audit-error" role="alert">{error}</p>}
   </section>
   {loaded&&<section className="chat-audit-workspace" aria-labelledby="chat-audit-results-title">
    <h2 id="chat-audit-results-title" ref={heading} tabIndex={-1}>
     2. Citation verification results</h2>
    <p role="status">Checked the local saved comparison and chat transcript.
     These results do not independently inspect PDF bytes or establish authority.</p>
    <Metrics value={loaded.audit}/>
    <div className="chat-audit-actions">
     <button type="button" onClick={()=>download(loaded.audit,
      'noticebridge-private-chat-citation-audit.json')}>
      Save private citation audit</button>
     <button type="button" onClick={()=>download(safeChatSummary(loaded.audit),
      'noticebridge-quote-free-chat-summary.json')}>
      Save quote-free summary</button>
    </div>
    <div className="chat-audit-filter">
     <label>Citation review status<select value={citationView}
      onChange={event=>setCitationView(event.target.value as CitationView)}>
      <option value="all">All citations</option>
      <option value="exact">Exact report matches</option>
      <option value="unsupported">Needs manual source review</option>
     </select></label>
     <label>PDF source role<select value={role} onChange={event=>setRole(event.target.value as RoleFilter)}>
      <option value="all">Both PDFs</option><option value="original">Original</option>
      <option value="revised">Updated</option>
     </select></label>
     <label>Question<select value={questionFilter}
      onChange={event=>setQuestionFilter(Number(event.target.value))}>
      <option value={0}>All questions</option>
      {loaded.audit.exchanges.map(item=><option value={item.exchange_index}
       key={item.exchange_index}>Question {item.exchange_index}</option>)}
     </select></label>
    </div>
    <p className="chat-audit-counter">Displaying {filtered.length} citation(s)</p>
    <ul className="chat-audit-citations">{filtered.map((item,i)=><CitationCard
     row={item} key={`${item.exchange_index}-${item.citation_index}-${i}`}/>)}</ul>
    <div className="chat-audit-section-heading"><h3>Per-question inspection</h3>
     <button type="button" onClick={()=>setShowExchanges(value=>!value)}
      aria-expanded={showExchanges} aria-controls="chat-audit-exchanges">
      {showExchanges?'Hide':'Show'} details</button></div>
    {showExchanges&&<div className="chat-audit-exchanges" id="chat-audit-exchanges">
     {loaded.audit.exchanges.map(item=><ExchangeCard key={item.exchange_index} item={item}/>)}
    </div>}
    <div className="chat-audit-limitations"><h3>What these results cannot establish</h3>
     <ul>{loaded.audit.limitations.map((message,i)=><li key={i}>{message}</li>)}</ul>
    </div>
   </section>}
   <aside className="chat-audit-warning">
    <strong>No issuer authentication or release approval</strong>
    <p>An exact quotation match means only that the exported answer matches the
     saved report data. Source PDFs may omit scanned content, the report may be
     outdated, and the PDF may not be an authentic issuer publication.</p>
   </aside>
  </main><footer>NoticeBridge AI · Apache-2.0 · Local citation inspection</footer>
 </div>;
}
