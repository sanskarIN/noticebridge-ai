/** Browser-only source anomaly log. This UI never edits the source PDFs, review
 * packet, machine findings, publisher metadata, or another reviewer's labels.
 * A closed entry means a person recorded a page inspection, not that the source
 * was official, authenticated, or semantically correct.
 */
import {lazy,Suspense,useEffect,useMemo,useRef,useState,type ChangeEvent} from 'react';
import {getDocument,GlobalWorkerOptions} from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import {loadReviewPacket,verifySourceFile} from '../independent-review/crypto.ts';
import type {DocumentFile,PacketSession,Role} from '../independent-review/types.ts';
import {
  ISSUE_KINDS, ISSUE_NAMES, RESOLUTIONS, RESOLUTION_NAMES,
  appendCorrectionLedger, correctionSummary, importCorrectionLedger,
  newCorrectionLedger, restoreCorrectionLedger,
  type LedgerState, type IssueKind, type Resolution,
  type SourceIssue,
} from './ledger.ts';
import './corrections.css';

const PdfEvidencePreview=lazy(()=>import('../PdfEvidencePreview'));
GlobalWorkerOptions.workerSrc=workerUrl;
const LABELS:Record<Role,string>={original:'Original notice',revised:'Updated notice'};
const STATUS_FILTERS=['all','open','closed'] as const;
type StatusFilter=typeof STATUS_FILTERS[number];
type Preview={role:Role;page:number};

function errorMessage(cause:unknown):string {
  return cause instanceof Error?cause.message.slice(0,220):'The private source record was rejected';
}
function shortHash(value:string):string{return `${value.slice(0,12)}…${value.slice(-9)}`;}
function downloadPrivate(value:unknown,name:string){
  const blob=new Blob([JSON.stringify(value,null,2)+'\n'],{type:'application/json;charset=utf-8'});
  const url=URL.createObjectURL(blob);
  try {
    const link=document.createElement('a');link.href=url;link.download=name;link.click();
  }finally{window.setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
async function openPdf(bytes:Uint8Array){
  const task=getDocument({data:bytes,useSystemFonts:false,enableXfa:false,
    isEvalSupported:false});
  try{return await task.promise;}
  catch(cause){await task.destroy();throw cause;}
}
function Pick({label,accept,disabled,onLoad}:{label:string;accept:string;
  disabled?:boolean;onLoad:(file:File)=>Promise<void>}){
  const [error,setError]=useState('');const [busy,setBusy]=useState(false);
  async function changed(event:ChangeEvent<HTMLInputElement>){
    const file=event.currentTarget.files?.[0];event.currentTarget.value='';
    if(!file)return;
    setError('');setBusy(true);
    try{await onLoad(file);}catch(cause){setError(errorMessage(cause));}finally{setBusy(false);}
  }
  return <div className="correction-file-pick"><label>{label}
    <input type="file" accept={accept} disabled={disabled||busy}
      onChange={event=>void changed(event)}/></label>
    {busy&&<p role="status">Checking local source file…</p>}
    {error&&<p role="alert" className="correction-error">{error}</p>}
  </div>;
}
function SourceQuote({source,ordinal,onInspect}: {
  source:PacketSession['packet']['cases'][number]['source_references'][number];
  ordinal:number;onInspect:(role:Role,page:number)=>void;
}){
  return <article className="correction-source-quote">
    <div className="correction-quote-heading"><strong>{LABELS[source.role]}</strong>
      <span>Reference {ordinal+1} · page {source.page} · {source.extraction.toUpperCase()}</span>
    </div>
    <blockquote>{source.quote}</blockquote>
    <code title={source.quote_sha256}>{shortHash(source.quote_sha256)}</code>
    {source.extraction==='ocr'&&<p className="correction-ocr">OCR may misread the source page.
      Inspect the original page before marking the transcription correct.</p>}
    <button type="button" onClick={()=>onInspect(source.role,source.page)}>
      Open exact source PDF page</button>
  </article>;
}
function NewIssue({session,onCreate,disabled,onInspect}:{session:PacketSession;
  onCreate:(request:{case_id:string;reference_index:number;issue_kind:IssueKind;note:string})=>Promise<boolean>;
  disabled:boolean;onInspect:(role:Role,page:number)=>void;
}){
  const [caseId,setCaseId]=useState(session.packet.cases[0]?.case_id??'');
  const [sourceIndex,setSourceIndex]=useState(0);
  const [kind,setKind]=useState<IssueKind>('missing_surrounding_context');
  const [note,setNote]=useState('');
  const item=session.packet.cases.find(row=>row.case_id===caseId);
  const quotes=item?.source_references??[];
  const active=quotes[sourceIndex];
  return <section className="correction-add" aria-labelledby="correction-add-heading">
    <h2 id="correction-add-heading">Flag one exact PDF source quotation</h2>
    <p>An anomaly is a request for manual source review, not an assertion that the
      original or updated notice is incorrect. Original evidence remains unchanged.</p>
    <form onSubmit={event=>{
      event.preventDefault();if(!item||!active||!note.trim()||disabled)return;
      void onCreate({case_id:caseId,reference_index:sourceIndex,issue_kind:kind,note})
        .then(success=>{if(success)setNote('');});
    }}>
      <div className="correction-fields">
        <label>Source case
          <select value={caseId} disabled={disabled}
            onChange={event=>{setCaseId(event.target.value);setSourceIndex(0);}}>
            {session.packet.cases.map(row=><option key={row.case_id} value={row.case_id}>
              {row.case_id}</option>)}
          </select>
        </label>
        <label>Quoted source
          <select value={sourceIndex} disabled={disabled}
            onChange={event=>setSourceIndex(Number(event.target.value))}>
            {quotes.map((ref,index)=><option key={index} value={index}>
              {LABELS[ref.role]} · page {ref.page} · excerpt {index+1}</option>)}
          </select>
        </label>
        <label>Issue category
          <select value={kind} disabled={disabled}
            onChange={event=>setKind(event.target.value as IssueKind)}>
            {ISSUE_KINDS.map(issue=><option key={issue} value={issue}>{ISSUE_NAMES[issue]}</option>)}
          </select>
        </label>
      </div>
      {active&&<SourceQuote source={active} ordinal={sourceIndex} onInspect={onInspect}/>}
      <label className="correction-note">Manual source-review note (private)
        <textarea rows={3} value={note} maxLength={900} disabled={disabled}
          placeholder="Describe the observed source inconsistency, page context or OCR doubt."
          onChange={event=>setNote(event.target.value)}/>
      </label>
      <button type="submit" disabled={disabled||!note.trim()||!active}>Record source anomaly</button>
    </form>
  </section>;
}
function ExistingIssue({issue,onNote,onClose,onReopen,canInspect,onInspect,busy}:{
  issue:SourceIssue;onNote:(id:string,note:string)=>Promise<boolean>;
  onClose:(id:string,resolution:Resolution,note:string)=>Promise<boolean>;
  onReopen:(id:string,note:string)=>Promise<boolean>;canInspect:boolean;
  onInspect:(role:Role,page:number)=>void;busy:boolean;
}){
  const [editing,setEditing]=useState(false);
  const [note,setNote]=useState('');
  const [resolution,setResolution]=useState<Resolution>('requires_new_extraction');
  const [inspected,setInspected]=useState(false);
  const state=issue.status;
  async function finish(callback:()=>Promise<boolean>){
    if(await callback()){setNote('');setInspected(false);setEditing(false);}
  }
  return <article className={`correction-issue ${state}`}>
    <div className="correction-issue-header">
      <div><strong>{issue.correction_id}</strong>
        <span>{ISSUE_NAMES[issue.issue_kind]}</span>
        <small>{LABELS[issue.anchor.role]} · page {issue.anchor.page} ·
          {issue.anchor.case_id}</small></div>
      <span className={`correction-status ${state}`}>{state==='open'?'Needs review':'Recorded as closed'}</span>
    </div>
    <p>Quoted source SHA-256: <code title={issue.anchor.quote_sha256}>
      {shortHash(issue.anchor.quote_sha256)}</code></p>
    <button type="button" onClick={()=>onInspect(issue.anchor.role,issue.anchor.page)}>
      Inspect exact source page</button>
    <details className="correction-history">
      <summary>{issue.notes.length} private inspection note(s)</summary>
      <ol>{issue.notes.map((entry,index)=><li key={index}>{entry}</li>)}</ol>
    </details>
    {state==='closed'&&<p>Last recorded resolution: {RESOLUTION_NAMES[issue.resolution!]}
      <strong> This is not an official source verification.</strong></p>}
    <button type="button" className="correction-secondary" aria-expanded={editing}
      onClick={()=>setEditing(value=>!value)}>
      {editing?'Cancel edit':'Add manual follow-up'}
    </button>
    {editing&&<div className="correction-follow-up">
      {state==='open'&&<label>Manual resolution
        <select value={resolution} disabled={busy}
          onChange={e=>setResolution(e.target.value as Resolution)}>
          {RESOLUTIONS.map(value=><option key={value} value={value}>
            {RESOLUTION_NAMES[value]}</option>)}
        </select></label>}
      <label>Review note
        <textarea rows={3} value={note} maxLength={900} disabled={busy}
          onChange={e=>setNote(e.target.value)}/></label>
      {state==='open'&&<label className="correction-checkbox">
        <input type="checkbox" checked={inspected}
          disabled={busy||!canInspect}
          onChange={e=>setInspected(e.target.checked)}/>
        I personally inspected the matching source PDF page and recorded my reasons.
      </label>}
      {!canInspect&&state==='open'&&<p className="correction-uncertain">
        Load and verify the matching source PDF before closing this anomaly.
      </p>}
      <div className="correction-follow-actions">
        <button type="button" disabled={!note.trim()||busy}
          onClick={()=>void finish(()=>onNote(issue.correction_id,note))}>Add private note</button>
        {state==='open'?<button type="button" disabled={!note.trim()||!inspected||!canInspect||busy}
          onClick={()=>void finish(()=>onClose(issue.correction_id,resolution,note))}>
          Record manual closure</button>:
          <button type="button" disabled={!note.trim()||busy}
            onClick={()=>void finish(()=>onReopen(issue.correction_id,note))}>
            Reopen for inspection</button>}
      </div>
    </div>}
  </article>;
}
function Queue({state,canInspect,onNote,onClose,onReopen,onInspect,busy}:{
  state:LedgerState;canInspect:(role:Role)=>boolean;
  onNote:(id:string,note:string)=>Promise<boolean>;
  onClose:(id:string,resolution:Resolution,note:string)=>Promise<boolean>;
  onReopen:(id:string,note:string)=>Promise<boolean>;
  onInspect:(role:Role,page:number)=>void;busy:boolean;
}){
  const [filter,setFilter]=useState<StatusFilter>('all');
  const [query,setQuery]=useState('');
  const [page,setPage]=useState(0);
  const size=15;
  const filtered=state.issues.filter(issue=>{
    if(filter!=='all'&&issue.status!==filter)return false;
    if(!query.trim())return true;
    const needle=query.trim().toLowerCase();
    return `${issue.correction_id} ${issue.anchor.case_id} ${issue.issue_kind}`
      .toLowerCase().includes(needle);
  });
  const pages=Math.max(1,Math.ceil(filtered.length/size));
  const current=Math.min(page,pages-1);
  const visible=filtered.slice(current*size,(current+1)*size);
  return <section className="correction-queue" aria-labelledby="correction-queue-heading">
    <h2 id="correction-queue-heading">Recorded source anomalies</h2>
    <div className="correction-metrics">
      <div><strong>{state.issues.length}</strong><span>Source anomalies</span></div>
      <div><strong>{state.open}</strong><span>Open for review</span></div>
      <div><strong>{state.closed}</strong><span>Manually closed</span></div>
      <div><strong>{state.ledger.events.length}</strong><span>Chained events</span></div>
    </div>
    <div className="correction-queue-filters">
      <label>Find source issue
        <input type="search" value={query} onChange={e=>{setQuery(e.target.value);setPage(0);}}/>
      </label>
      <label>Review status
        <select value={filter} onChange={e=>{setFilter(e.target.value as StatusFilter);setPage(0);}}>
          <option value="all">All issues</option><option value="open">Needs review</option>
          <option value="closed">Recorded closed</option>
        </select></label>
    </div>
    <p className="correction-counter" role="status">{filtered.length} matching anomaly records</p>
    {visible.map(issue=><ExistingIssue key={issue.correction_id} issue={issue}
      onNote={onNote} onClose={onClose} onReopen={onReopen}
      canInspect={canInspect(issue.anchor.role)} onInspect={onInspect} busy={busy}/>)}
    {!visible.length&&<p>No matching source anomaly records have been created.</p>}
    {pages>1&&<nav className="correction-page-controls" aria-label="Anomaly pages">
      <button type="button" disabled={current===0} onClick={()=>setPage(p=>p-1)}>Previous</button>
      <span>Page {current+1} of {pages}</span>
      <button type="button" disabled={current+1>=pages} onClick={()=>setPage(p=>p+1)}>Next</button>
    </nav>}
  </section>;
}

export default function CorrectionsApp(){
  const [session,setSession]=useState<PacketSession|null>(null);
  const [state,setState]=useState<LedgerState|null>(null);
  const [sources,setSources]=useState<Partial<Record<Role,DocumentFile>>>({});
  const [preview,setPreview]=useState<Preview|null>(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  // A new packet or restored ledger starts a fresh human-review UI context.
  // Do not carry unsaved notes, filters, or manual inspection checkboxes across it.
  const [reviewEpoch,setReviewEpoch]=useState(0);
  const [sourceEpoch,setSourceEpoch]=useState(0);
  const sourceAttemptRef=useRef<Record<Role,number>>({original:0,revised:0});
  const resetRef=useRef(0);
  const previewDialogRef=useRef<HTMLElement|null>(null);
  const previewCloseRef=useRef<HTMLButtonElement|null>(null);
  const previewOpenerRef=useRef<HTMLElement|null>(null);
  // A render-state flag is not synchronous: reject competing ledger mutations
  // before their first await, and isolate them by packet generation.
  const updateInFlightRef=useRef<number|null>(null);
  const canInspect=(role:Role)=>Boolean(sources[role]?.pageCountVerified);
  async function loadPacket(file:File){
    const token=++resetRef.current;
    setSession(null);setState(null);setSources({});setPreview(null);setError('');
    setBusy(false);
    const loaded=await loadReviewPacket(file);
    const ledger=await newCorrectionLedger(loaded);
    const restored=await restoreCorrectionLedger(ledger,loaded);
    // A later file selection wins even when an older read finishes last.
    if(token!==resetRef.current)return;
    setSession(loaded);
    setState(restored);
    setReviewEpoch(epoch=>epoch+1);
  }
  async function loadSource(role:Role,file:File){
    if(!session)return;
    const token=resetRef.current;
    const attempt=++sourceAttemptRef.current[role];
    // A new file selection immediately revokes the prior attestation. An
    // invalid replacement must never leave its previously trusted PDF active.
    setSources(current=>({...current,[role]:undefined}));
    setSourceEpoch(epoch=>epoch+1);
    setPreview(null);
    setBusy(true);setError('');
    try{
      const checked=await verifySourceFile(session,role,file,openPdf);
      if(token===resetRef.current&&attempt===sourceAttemptRef.current[role])
        setSources(current=>({...current,[role]:checked}));
    }catch(cause){
      if(token===resetRef.current&&attempt===sourceAttemptRef.current[role])
        setError(errorMessage(cause));
    }finally{
      if(token===resetRef.current&&attempt===sourceAttemptRef.current[role])
        setBusy(false);
    }
  }
  async function loadLedger(file:File){
    if(!session)return;
    const token=resetRef.current;
    if(busy||updateInFlightRef.current===token){
      throw new Error('Finish the current source review operation before restoring a ledger');
    }
    // A ledger import is a state mutation, just like flag/close/reopen.
    // Prevent a slow import from clobbering a newly recorded inspection.
    updateInFlightRef.current=token;
    setBusy(true);setError('');
    try{
      const loaded=await importCorrectionLedger(file,session);
      if(token!==resetRef.current)return;
      setState(loaded);setPreview(null);
      setReviewEpoch(epoch=>epoch+1);
    }finally{
      if(updateInFlightRef.current===token)updateInFlightRef.current=null;
      if(token===resetRef.current)setBusy(false);
    }
  }
  async function update(request:Parameters<typeof appendCorrectionLedger>[2]){
    const token=resetRef.current;
    if(!session||!state||busy||updateInFlightRef.current===token)return false;
    updateInFlightRef.current=token;
    setBusy(true);setError('');
    try{
      const next=await appendCorrectionLedger(session,state.ledger,
        request,state.ledger.head_sha256);
      if(token!==resetRef.current)return false;
      const restored=await restoreCorrectionLedger(next,session);
      if(token!==resetRef.current)return false;
      setState(restored);
      return true;
    }catch(cause){
      if(token===resetRef.current)setError(errorMessage(cause));
      return false;
    }finally{
      if(updateInFlightRef.current===token)updateInFlightRef.current=null;
      if(token===resetRef.current)setBusy(false);
    }
  }
  function exportLedger(){if(state)downloadPrivate(state.ledger,'noticebridge-source-corrections.json');}
  function exportSummary(){if(state)downloadPrivate(correctionSummary(state),
    'noticebridge-source-correction-summary.json');}
  function openPreview(role:Role,page:number){
    previewOpenerRef.current=document.activeElement instanceof HTMLElement
      ?document.activeElement:null;
    setPreview({role,page});
  }
  function closePreview(){
    setPreview(null);
    const opener=previewOpenerRef.current;
    previewOpenerRef.current=null;
    if(opener?.isConnected)opener.focus();
  }
  useEffect(()=>{
    if(!preview)return;
    previewCloseRef.current?.focus();
    const onKey=(event:KeyboardEvent)=>{
      if(event.key==='Escape'){event.preventDefault();closePreview();return;}
      if(event.key!=='Tab')return;
      const dialog=previewDialogRef.current;
      if(!dialog)return;
      const focusable=Array.from(dialog.querySelectorAll<HTMLElement>(
        'a[href],button:not(:disabled),input:not(:disabled),select:not(:disabled),'+
        'textarea:not(:disabled),[tabindex]:not([tabindex="-1"])'));
      if(!focusable.length){event.preventDefault();dialog.focus();return;}
      const first=focusable[0],last=focusable[focusable.length-1];
      const active=document.activeElement;
      if(event.shiftKey&&(active===first||!dialog.contains(active))){
        event.preventDefault();last.focus();
      }else if(!event.shiftKey&&(active===last||!dialog.contains(active))){
        event.preventDefault();first.focus();
      }
    };
    document.addEventListener('keydown',onKey);
    return()=>document.removeEventListener('keydown',onKey);
  },[preview]);
  const selectedFile=preview?sources[preview.role]?.file:null;
  const packetCaseCount=useMemo(()=>session?.packet.cases.length??0,[session]);
  return <div className="correction-shell">
    <header className="correction-topbar"><strong>NoticeBridge AI</strong>
      <span>Independent source anomaly review</span></header>
    <main>
      <section className="correction-hero">
        <p className="correction-eyebrow">PRIVATE • SOURCE-BOUND • NO AUTOMATIC VERDICT</p>
        <h1>Flag source evidence for manual correction.</h1>
        <p>Attach page-specific human notes without changing the original PDF,
          recorded comparison or previous review history. Each update forms
          a verifiable append-only chain tied to the exact blinded packet.</p>
      </section>
      <aside className="correction-warning" role="note">
        <strong>Evidence is not issuer authority.</strong> Hashes reveal source substitution,
        not official authenticity. A closed issue only records a manual inspection.
        This workspace does not verify reviewer identity, prove source accuracy or approve releases.
      </aside>
      <section className="correction-setup" aria-labelledby="correction-setup-heading">
        <h2 id="correction-setup-heading">Open private review material</h2>
        <div className="correction-file-grid">
          <Pick label="1. Blinded source packet" accept=".json,application/json"
            onLoad={loadPacket}/>
          <Pick key={`ledger-${reviewEpoch}`} label="2. Restore a previous anomaly ledger (optional)"
            accept=".json,application/json" disabled={!session||busy}
            onLoad={loadLedger}/>
          {(['original','revised'] as const).map(role=><Pick key={`${reviewEpoch}-${role}`}
            label={`${LABELS[role]} PDF (hash and page count checked)`}
            accept=".pdf,application/pdf" disabled={!session||busy}
            onLoad={file=>loadSource(role,file)}/>)}
        </div>
        {session&&<p className="correction-source-checks" role="status">
          {packetCaseCount} source cases · source packet {shortHash(session.packetSha256)}
          {' · '}{(['original','revised'] as const).map(role=>
            `${role} PDF ${canInspect(role)?'verified':'not verified'}`).join(' · ')}
        </p>}
        {error&&<p role="alert" className="correction-error">{error}</p>}
      </section>
      {session&&state&&<>
        <NewIssue key={reviewEpoch} session={session} disabled={busy}
          onCreate={request=>update({action:'flag',...request})}
          onInspect={openPreview}/>
        <Queue key={`${reviewEpoch}-${sourceEpoch}`} state={state} busy={busy}
          onNote={(correction_id,note)=>update({action:'note',correction_id,note})}
          onClose={(correction_id,resolution,note)=>update({
            action:'close_after_manual_check',correction_id,resolution,note,
            source_manually_inspected:true,
          })}
          onReopen={(correction_id,note)=>update({action:'reopen',correction_id,note})}
          canInspect={canInspect} onInspect={openPreview}/>
        <section className="correction-export">
          <h2>Save your source inspection record</h2>
          <p>Export the private ledger only through an explicitly selected channel.
            A machine-readable summary contains no source quotation or private notes.
            Neither artifact is proof of issuer authenticity.</p>
          <button type="button" onClick={exportLedger}>Save private anomaly ledger</button>
          <button type="button" onClick={exportSummary}>Save quote-free count summary</button>
          <p>Head digest: <code>{state.ledger.head_sha256}</code></p>
        </section>
      </>}
      {!session&&<p className="correction-no-session">No private source review packet loaded.
        Importing documents does not send them to any server.</p>}
    </main>
    {preview&&<div className="correction-preview-backdrop" role="presentation"
      onMouseDown={e=>{if(e.currentTarget===e.target)closePreview();}}>
      <section ref={previewDialogRef} tabIndex={-1}
        className="correction-preview-dialog" role="dialog" aria-modal="true"
        aria-labelledby="correction-preview-heading">
        <h2 id="correction-preview-heading">{LABELS[preview.role]} · page {preview.page}</h2>
        {selectedFile?<Suspense fallback={<p role="status">Rendering source PDF…</p>}>
          <PdfEvidencePreview file={selectedFile} pageNumber={preview.page}/>
        </Suspense>:<p>Upload the matching source PDF before inspecting its page.
          Do not close the anomaly based solely on extracted quotation text.</p>}
        <button ref={previewCloseRef} type="button"
          onClick={closePreview}>Close page preview (Esc)</button>
      </section>
    </div>}
    <footer>NoticeBridge AI · PDF source checks require independent human judgment</footer>
  </div>;
}
