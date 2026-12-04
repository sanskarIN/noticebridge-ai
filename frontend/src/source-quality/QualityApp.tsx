/** Coordinator-local source-quality queue, not an official notice advisor.
 * This tool derives priorities from independent PDF references, append-only
 * source anomaly events, and optionally the coordinator's human-review index.
 * No file is uploaded; all PDF parsing occurs in this browser session.
 */
import {lazy,Suspense,useEffect,useMemo,useRef,useState,type ChangeEvent} from 'react';
import {getDocument,GlobalWorkerOptions} from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import {loadReviewPacket,verifySourceFile} from '../independent-review/crypto.ts';
import type {DocumentFile,PacketSession,Role} from '../independent-review/types.ts';
import {importCorrectionLedger,type LedgerState} from '../source-corrections/ledger.ts';
import type {Traceability} from '../traceability/index.ts';
import {
  computeSourceQuality,importSourceQuality,importSourceTraceability,
  PRIORITY_LABEL,RISK_LABEL,qualitySummary,
  type QualityCase,type QualityPriority,type QualityRisk,type SourceQuality,
} from './quality.ts';
import './quality.css';
const PdfEvidencePreview=lazy(()=>import('../PdfEvidencePreview'));
GlobalWorkerOptions.workerSrc=workerUrl;
const STATUS:QualityPriority[]=['blocked','reinspection_required','verify_source','source_review_pending'];
const ROLES:Role[]=['original','revised'];
const PAGE_SIZE=20;
type Preview={role:Role;page:number};
type Filters={query:string;priority:QualityPriority|'all';
             signal:QualityRisk|'all';role:Role|'all';page:number};
const BLANK:Filters={query:'',priority:'all',signal:'all',role:'all',page:0};
function short(value:string|null|undefined){return value?`${value.slice(0,12)}…${value.slice(-8)}`:'Not supplied';}
function errorText(error:unknown){return error instanceof Error?error.message.slice(0,220):'File rejected';}
function saveJson(value:unknown,name:string){
  const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+'\n'],
    {type:'application/json;charset=utf-8'}));
  try{const a=document.createElement('a');a.href=url;a.download=name;a.click();}
  finally{window.setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
async function parsePdf(bytes:Uint8Array){
  return getDocument({data:bytes,enableXfa:false,useSystemFonts:false}).promise;
}
function Uploader({label,disabled,required,onChange}:{label:string;disabled?:boolean;
  required?:boolean;onChange:(file:File)=>Promise<void>}){
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  async function changed(event:ChangeEvent<HTMLInputElement>){
    const file=event.currentTarget.files?.[0];event.currentTarget.value='';if(!file)return;
    setError('');setBusy(true);
    try{await onChange(file);}catch(cause){setError(errorText(cause));}
    finally{setBusy(false);}
  }
  return <div className="quality-upload">
    <label><span>{label}{required&&<strong> · required</strong>}</span>
      <input type="file" accept=".json,.pdf,application/json,application/pdf"
        disabled={disabled||busy} onChange={e=>void changed(e)}/>
    </label>
    {busy&&<p role="status">Validating local source integrity…</p>}
    {error&&<p role="alert" className="quality-error">{error}</p>}
  </div>;
}
function Warning(){
  return <aside className="quality-warning" role="note">
    <strong>Coordinator-only workflow. Never use this as an official notice source.</strong>
    The PDF author and reviewer identities are not authenticated. Source anomaly
    closure is a human statement, not cryptographic proof that any notice is
    accurate or current. This queue never grants release approval. Machine labels
    from an optional traceability import must not be shown to blinded reviewers.
  </aside>;
}
function Counters({quality}:{quality:SourceQuality}){
  const metrics:[string,number][]=[
    ['Source cases',quality.case_count],
    ['Open source anomalies',quality.open_anomaly_count],
    ['Cases blocked by source review',quality.priority_counts.blocked??0],
    ['Reinspection needed',quality.priority_counts.reinspection_required??0],
    ['Manual source check required',quality.priority_counts.verify_source??0],
    ['Source-review record missing',quality.priority_counts.source_review_pending??0],
  ];
  return <div className="quality-metrics">
    {metrics.map(([label,count])=><div key={label}>
      <strong>{count}</strong><span>{label}</span>
    </div>)}
  </div>;
}
function PreviewDialog({preview,file,onClose}:{preview:Preview;
  file:File|null;onClose:()=>void}){
  const closeRef=useRef<HTMLButtonElement>(null);
  useEffect(()=>{closeRef.current?.focus();
    function onKey(event:KeyboardEvent){if(event.key==='Escape')onClose();}
    document.addEventListener('keydown',onKey);
    return()=>document.removeEventListener('keydown',onKey);
  },[onClose]);
  return <div className="quality-backdrop" role="presentation">
    <section className="quality-dialog" role="dialog" aria-modal="true"
      aria-labelledby="quality-dialog-heading">
      <h2 id="quality-dialog-heading">{preview.role} source PDF · page {preview.page}</h2>
      {file?<Suspense fallback={<p role="status">Rendering PDF locally…</p>}>
        <PdfEvidencePreview file={file} pageNumber={preview.page}/>
      </Suspense>:<p>No verified PDF is loaded for this source role.
        The hash alone is not proof that a person inspected its page.</p>}
      <button type="button" ref={closeRef} onClick={onClose}>Close PDF preview (Esc)</button>
    </section>
  </div>;
}
function CaseCard({row,onInspect}:{row:QualityCase;
  onInspect:(role:Role,page:number)=>void}){
  const [expanded,setExpanded]=useState(false);
  const id=`quality-${row.case_id}`;
  return <article className={`quality-case ${row.source_audit_status}`} id={id}>
    <div className="quality-case-head">
      <div>
        <strong>{row.case_id}</strong>
        <p className="quality-status">{PRIORITY_LABEL[row.source_audit_status]}</p>
      </div>
      <button type="button" aria-expanded={expanded} aria-controls={`${id}-details`}
        onClick={()=>setExpanded(value=>!value)}>
        {expanded?'Hide source references':'Inspect source references'}
      </button>
    </div>
    <ul className="quality-flags" aria-label="Review priority reasons">
      {row.risk_flags.map(risk=><li key={risk}>{RISK_LABEL[risk]}</li>)}
    </ul>
    <div className="quality-case-counts">
      <span>{row.open_anomaly_count} open anomaly/anomalies</span>
      <span>{row.closed_anomaly_count} manually closed</span>
      <span>{row.traceability_present?'Review metadata imported':'No review metadata loaded'}</span>
    </div>
    {expanded&&<div className="quality-case-details" id={`${id}-details`}>
      <h3>Independent source quotation metadata</h3>
      <p>Hashes identify bytes. Only direct PDF inspection can confirm page context,
        OCR transcription, and the relation between different requirements.</p>
      {ROLES.map(role=><section key={role}>
        <h4>{role==='original'?'Original notice':'Updated notice'}</h4>
        {row.source_pages[role].length?<div className="quality-source-buttons">
          {row.source_pages[role].map(page=><button type="button" key={page}
            onClick={()=>onInspect(role,page)}>Inspect page {page}</button>)}
        </div>:<p>No matching quotation from this PDF role is associated with the case.</p>}
      </section>)}
      <h4>Quoted source SHA-256 fingerprints</h4>
      <ul className="quality-fingerprints">{row.source_quote_fingerprints.map((hash,i)=><li key={i}>
        Reference {i+1}: <code title={hash}>{short(hash)}</code>
      </li>)}</ul>
      {row.anomaly_ids.length>0&&<p>Related human correction records:{' '}
        {row.anomaly_ids.join(', ')}</p>}
      {row.traceability_human_outcome&&<p>Imported human-review status:{' '}
        <strong>{row.traceability_human_outcome}</strong>. This status has not
        independently authenticated the reviewers.</p>}
    </div>}
  </article>;
}
function QualityQueue({quality,onInspect}:{quality:SourceQuality;
  onInspect:(role:Role,page:number)=>void}){
  const [filter,setFilter]=useState<Filters>(BLANK);
  const countRef=useRef<HTMLParagraphElement>(null);
  const allSignals=useMemo(()=>Object.keys(quality.risk_flag_counts)
    .sort((a,b)=>a.localeCompare(b)) as QualityRisk[],[quality.risk_flag_counts]);
  const matching=useMemo(()=>quality.cases.filter(item=>{
    if(filter.priority!=='all'&&item.source_audit_status!==filter.priority)return false;
    if(filter.signal!=='all'&&!item.risk_flags.includes(filter.signal))return false;
    if(filter.role!=='all'&&!item.source_roles.includes(filter.role))return false;
    if(!filter.query.trim())return true;
    const query=filter.query.toLowerCase().trim();
    return item.case_id.toLowerCase().includes(query)||
      item.anomaly_ids.some(issue=>issue.toLowerCase().includes(query));
  }),[quality.cases,filter]);
  const pageCount=Math.max(1,Math.ceil(matching.length/PAGE_SIZE));
  const current=Math.min(filter.page,pageCount-1);
  const visible=matching.slice(current*PAGE_SIZE,(current+1)*PAGE_SIZE);
  const update=(next:Partial<Filters>)=>setFilter(previous=>({...previous,...next,page:0}));
  return <section className="quality-queue" aria-labelledby="quality-queue-heading">
    <h2 id="quality-queue-heading">Review priority queue</h2>
    <p>This is a source-audit workflow. An unreported anomaly is not proof of a
      complete inspection; a machine-derived status is not an official fact.</p>
    <div className="quality-filters">
      <label>Find case or anomaly
        <input type="search" value={filter.query}
          onChange={e=>update({query:e.target.value})}/>
      </label>
      <label>Review priority
        <select value={filter.priority}
          onChange={e=>update({priority:e.target.value as Filters['priority']})}>
          <option value="all">All priorities</option>
          {STATUS.map(value=><option value={value} key={value}>{PRIORITY_LABEL[value]}</option>)}
        </select>
      </label>
      <label>Source risk
        <select value={filter.signal}
          onChange={e=>update({signal:e.target.value as Filters['signal']})}>
          <option value="all">All source risks</option>
          {allSignals.map(value=><option value={value} key={value}>{RISK_LABEL[value]}</option>)}
        </select>
      </label>
      <label>Source role
        <select value={filter.role}
          onChange={e=>update({role:e.target.value as Filters['role']})}>
          <option value="all">Both PDF roles</option>
          <option value="original">Original PDF cited</option>
          <option value="revised">Updated PDF cited</option>
        </select>
      </label>
    </div>
    <div className="quality-filter-footer">
      <button type="button" onClick={()=>{setFilter(BLANK);countRef.current?.focus();}}>
        Clear filters</button>
      <p ref={countRef} tabIndex={-1} role="status">Showing {visible.length} of{' '}
        {matching.length} matching cases</p>
    </div>
    {visible.map(row=><CaseCard key={row.case_id} row={row} onInspect={onInspect}/>)}
    {!visible.length&&<p>No source cases match the selected review filters.</p>}
    {pageCount>1&&<nav className="quality-pager" aria-label="Review pages">
      <button type="button" disabled={current===0}
        onClick={()=>{setFilter(p=>({...p,page:Math.max(0,current-1)}));countRef.current?.focus();}}>
        Previous</button>
      <span>Page {current+1} of {pageCount}</span>
      <button type="button" disabled={current===pageCount-1}
        onClick={()=>{setFilter(p=>({...p,page:Math.min(pageCount-1,current+1)}));countRef.current?.focus();}}>
        Next</button>
    </nav>}
  </section>;
}
export default function QualityApp(){
  const [session,setSession]=useState<PacketSession|null>(null);
  const [ledger,setLedger]=useState<LedgerState|null>(null);
  const [trace,setTrace]=useState<Traceability|null>(null);
  const [traceHash,setTraceHash]=useState<string|null>(null);
  const [quality,setQuality]=useState<SourceQuality|null>(null);
  const [preview,setPreview]=useState<Preview|null>(null);
  const [files,setFiles]=useState<Partial<Record<Role,DocumentFile>>>({});
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  const epoch=useRef(0);
  const canCompute=Boolean(session&&ledger);
  async function openPacket(file:File){
    epoch.current++;
    setSession(null);setLedger(null);setTrace(null);setTraceHash(null);
    setQuality(null);setFiles({});setPreview(null);setError('');
    const snapshot=await loadReviewPacket(file);
    setSession(snapshot);
  }
  async function openLedger(file:File){
    if(!session)return;
    setError('');setQuality(null);setPreview(null);
    setLedger(await importCorrectionLedger(file,session));
  }
  async function openTrace(file:File){
    if(!session||!ledger)return;
    setError('');setQuality(null);setPreview(null);
    const value=await importSourceTraceability(file);
    // Ensure wrong-pair inputs fail before displaying coordinator metadata.
    await computeSourceQuality(session,ledger,value.value,value.sha256);
    setTrace(value.value);setTraceHash(value.sha256);
  }
  async function buildQuality(){
    if(!session||!ledger||busy)return;
    const token=epoch.current;setBusy(true);setError('');
    try{
      const result=await computeSourceQuality(session,ledger,trace??undefined,traceHash??undefined);
      if(token===epoch.current)setQuality(result);
    }catch(cause){setQuality(null);setError(errorText(cause));}finally{setBusy(false);}
  }
  async function checkQuality(file:File){
    if(!session||!ledger)return;
    setBusy(true);setError('');
    try{
      const result=await importSourceQuality(file,session,ledger,
        trace??undefined,traceHash??undefined);
      setQuality(result);
    }catch(cause){setError(errorText(cause));}finally{setBusy(false);}
  }
  async function openSource(role:Role,file:File){
    if(!session)return;
    const token=epoch.current;setBusy(true);setError('');
    try{
      const value=await verifySourceFile(session,role,file,parsePdf);
      if(token===epoch.current)setFiles(previous=>({...previous,[role]:value}));
    }catch(cause){setError(errorText(cause));}finally{setBusy(false);}
  }
  function exportQuality(){if(quality)saveJson(quality,'noticebridge-private-source-quality.json');}
  function exportCounts(){if(quality)saveJson(qualitySummary(quality),
    'noticebridge-source-quality-summary.json');}
  const selected=preview?files[preview.role]?.file:null;
  return <div className="quality-shell">
    <header className="quality-topbar"><strong>NoticeBridge AI</strong>
      <span>Private source-quality workspace</span></header>
    <main>
      <section className="quality-hero">
        <p className="quality-eyebrow">OFFLINE · SOURCE-BOUND · NON-AUTHORITATIVE</p>
        <h1>Find source evidence that still needs human attention.</h1>
        <p>Combine blinded PDF cases, source anomaly history, and optional review
          traceability into a reproducible priority queue without contacting a cloud API.</p>
      </section>
      <Warning/>
      <section className="quality-import" aria-labelledby="quality-import-heading">
        <h2 id="quality-import-heading">Import private evidence records</h2>
        <div className="quality-import-grid">
          <Uploader label="Blinded source packet JSON" required onChange={openPacket}/>
          <Uploader label="Human source anomaly ledger JSON" required disabled={!session}
            onChange={openLedger}/>
          <Uploader label="Coordinator traceability JSON (optional)" disabled={!session||!ledger}
            onChange={openTrace}/>
          <Uploader label="Verify previously exported quality JSON (optional)" disabled={!canCompute}
            onChange={checkQuality}/>
        </div>
        {session&&<p role="status" className="quality-source-state">
          Packet fingerprint {short(session.packetSha256)} · {session.packet.cases.length} cases ·{' '}
          {ledger?'Correction history loaded':'Waiting for correction history'} ·{' '}
          {trace?'Private traceability present':'No traceability imported'}
        </p>}
        <button type="button" className="quality-primary" disabled={!canCompute||busy}
          onClick={()=>void buildQuality()}>Build source inspection queue</button>
        {error&&<p role="alert" className="quality-error">{error}</p>}
      </section>
      {quality&&<>
        <section className="quality-summary" aria-labelledby="quality-summary-heading">
          <h2 id="quality-summary-heading">Evidence quality assessment</h2>
          <Counters quality={quality}/>
          <p>Packet {short(quality.packet_sha256)} · ledger{' '}
            {short(quality.ledger_head_sha256)} · imported review{' '}
            {short(quality.traceability_sha256)}. Every row remains pending manual
            source verification, even where no specific anomaly was recorded.</p>
          <div className="quality-exports">
            <button type="button" onClick={exportQuality}>Save private quality assessment</button>
            <button type="button" onClick={exportCounts}>Save quote-free summary</button>
          </div>
        </section>
        <section className="quality-sources" aria-label="Source PDFs for page inspection">
          <h2>Optional matching PDF files for direct page inspection</h2>
          <p>Source hashes and page counts are checked locally. Selecting a PDF
            does not make any evaluation or official-source assertion.</p>
          <div className="quality-import-grid">{ROLES.map(role=><Uploader key={role}
            label={`${role} PDF source`} onChange={file=>openSource(role,file)}/>)}</div>
          <p role="status">{ROLES.map(role=>`${role}: ${files[role]?.pageCountVerified?'verified bytes':'not loaded'}`)
            .join(' · ')}</p>
        </section>
        <QualityQueue quality={quality} onInspect={(role,page)=>setPreview({role,page})}/>
      </>}
      {!quality&&<p className="quality-no-source">No quality assessment loaded.
        Select a blinded packet and correction history, then build a local queue.</p>}
    </main>
    {preview&&<PreviewDialog preview={preview} file={selected??null}
      onClose={()=>setPreview(null)}/>}
    <footer>NoticeBridge AI · Independent source inspection is always required</footer>
  </div>;
}
