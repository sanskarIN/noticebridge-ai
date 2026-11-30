/** Private PDF quote locator — a human inspection workbench, not source repair.
 *
 * It never sends files to a server or adds an authoritative finding. The two
 * PDFs are read locally, hashed, and checked with PDF.js before viewing. The
 * comparison engine's original report remains immutable and unmodified.
 */
import {lazy,Suspense,useEffect,useMemo,useRef,useState,type ChangeEvent} from 'react';
import {getDocument,GlobalWorkerOptions} from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import {importLocatorExport,matchingProposals,locatorSummary,verifyLocatorPdf,
 type Candidate,type LocatorExport,type LocatorStatus,type Proposal,type Role} from './locator.ts';
import {blankHumanLog,fingerprintLocatorFile,humanInspectionSummary,
 loadHumanLog,updateHumanEntry,type HumanLog,type ReviewState} from './review.ts';
import './locator.css';
const PdfEvidencePreview=lazy(()=>import('../PdfEvidencePreview'));
GlobalWorkerOptions.workerSrc=workerUrl;
const ROLES:Role[]=['original','revised'];
const STATUSES:LocatorStatus[]=['native_candidate_locations','no_native_candidate',
 'manual_ocr_location_review'];
const STATES:ReviewState[]=['uninspected','page_inspected','candidate_rejected',
 'source_missing_text','ocr_visual_review_needed'];
const PAGE_SIZE=16;
const STATUS_NAME:Record<LocatorStatus,string>={
 native_candidate_locations:'Possible native text locations',
 no_native_candidate:'No native-text location found',
 manual_ocr_location_review:'OCR requires visual source review',
};
const STATE_NAME:Record<ReviewState,string>={uninspected:'Not inspected',
 page_inspected:'Source page inspected (not authenticated)',
 candidate_rejected:'Suggested location rejected',
 source_missing_text:'Readable source text was not found',
 ocr_visual_review_needed:'OCR needs direct visual review'};
type Source={file:File;pageCountVerified:true};
type Preview={role:Role;page:number;refId:string;candidate?:Candidate};
type Filters={role:Role|'all';status:LocatorStatus|'all';state:ReviewState|'all';
 query:string;page:number;minimumScore:number};
const DEFAULT:Filters={role:'all',status:'all',state:'all',query:'',page:0,minimumScore:0};
function short(value:string){return `${value.slice(0,14)}…${value.slice(-8)}`;}
function failure(cause:unknown){
 return cause instanceof Error?cause.message.slice(0,180):'Invalid private evidence input';
}
function exportJson(value:unknown,name:string){
 const url=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+'\n'],
  {type:'application/json;charset=utf-8'}));
 const anchor=document.createElement('a');anchor.href=url;anchor.download=name;
 try{anchor.click();}finally{window.setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
function formatBox(candidate:Candidate){
 return candidate.suggested_bbox.map(value=>value.toFixed(2)).join(', ');
}
function InputRow({label,help,accept,onFile,disabled}:{label:string;help:string;
 accept:string;onFile:(file:File)=>Promise<void>;disabled?:boolean}){
 const [loading,setLoading]=useState(false);const [error,setError]=useState('');
 async function receive(event:ChangeEvent<HTMLInputElement>){
  const file=event.currentTarget.files?.[0];event.currentTarget.value='';if(!file)return;
  setLoading(true);setError('');
  try{await onFile(file);}catch(cause){setError(failure(cause));}
  finally{setLoading(false);}
 }
 return <div className="locator-import">
  <label><span><strong>{label}</strong><small>{help}</small></span>
   <input type="file" accept={accept} disabled={disabled||loading}
    onChange={event=>void receive(event)} />
  </label>
  {loading&&<p role="status">Checking local evidence…</p>}
  {error&&<p className="locator-error" role="alert">{error}</p>}
 </div>;
}
function Metrics({report,log}:{report:LocatorExport;log:HumanLog}){
 const review=humanInspectionSummary(log);
 const rows=[['Source quotations',report.reference_count],
  ['Suggested locations',report.candidate_count],
  ['OCR manual checks',report.proposal_status_counts.manual_ocr_location_review],
  ['Uninspected',review.counts.uninspected],
  ['Pages inspected',review.counts.page_inspected],
  ['Suggestions rejected',review.counts.candidate_rejected]] as const;
 return <div className="locator-metrics">{rows.map(([label,n])=><div key={label}>
   <strong>{n}</strong><span>{label}</span></div>)}</div>;
}
function LocationCard({item,log,onInspect,onChange}:{item:Proposal;log:HumanLog;
 onInspect:(role:Role,page:number,refId:string,candidate?:Candidate)=>void;
 onChange:(id:string,state:ReviewState,selected:Candidate|null,note:string)=>void}){
 const current=log.entries.find(row=>row.reference_id===item.reference_id);
 const [expanded,setExpanded]=useState(false);
 const [note,setNote]=useState(current?.note??'');
 const [choice,setChoice]=useState<string>(()=>{
  if(!current?.selected_candidate_sha256)return '';
  const index=item.potential_locations.findIndex(candidate=>
   candidate.candidate_quote_sha256===current.selected_candidate_sha256&&
   candidate.suggested_page===current.selected_candidate_page);
  return index<0?'':String(index);
 });
 const [state,setState]=useState<ReviewState>(current?.state??'uninspected');
 const [error,setError]=useState('');
 const inspected=Boolean(current?.source_viewed);
 const selected=choice===''?null:item.potential_locations[Number(choice)]??null;
 function submit(){
  setError('');
  try{onChange(item.reference_id,state,selected,note);}catch(cause){setError(failure(cause));}
 }
 return <article className="locator-card" id={`locator-${item.reference_id}`}>
  <div className="locator-card-head">
   <div><h3>{short(item.reference_id)}</h3>
    <p><strong>{item.document_role==='original'?'Original':'Updated'} source</strong>
     {' · '}PDF page {item.reported_page}{' · '}{STATUS_NAME[item.status]}</p></div>
   <button type="button" aria-expanded={expanded}
    aria-controls={`${item.reference_id}-details`}
    onClick={()=>setExpanded(value=>!value)}>{expanded?'Hide':'Inspect'}</button>
  </div>
  <p className="locator-subtle">Quotation fingerprint: <code>{short(item.quote_sha256)}</code>
   {' · '}{item.potential_locations.length} possible location(s)</p>
  {item.native_page_limit_reached&&<p className="locator-alert">Native text budget was
    reached; unsearched content may exist.</p>}
  {expanded&&<div id={`${item.reference_id}-details`} className="locator-details">
   <p>Recorded bounding box: {item.reported_bbox.join(', ')}. PDF coordinates alone
    cannot establish source context or an official requirement.</p>
   <button type="button" onClick={()=>onInspect(item.document_role,item.reported_page,
    item.reference_id)}>Inspect recorded PDF page</button>
   <fieldset><legend>Source candidate locations</legend>
    {item.potential_locations.length===0?<p>No native-text candidate was found
      within the selected page window. This is not evidence of absence.</p>:
    item.potential_locations.map((candidate,index)=><div
     className="locator-candidate" key={`${candidate.candidate_quote_sha256}-${index}`}>
     <label><input type="radio" name={`${item.reference_id}-candidate`}
      checked={choice===String(index)} onChange={()=>setChoice(String(index))}/>
      Candidate {index+1} · page {candidate.suggested_page}
      {' · '}{(candidate.combined_score*100).toFixed(1)}% lexical similarity
     </label>
     <div><small>Coordinates: {formatBox(candidate)} ·
       SHA-256 {short(candidate.candidate_quote_sha256)}</small></div>
     <button type="button" onClick={()=>onInspect(item.document_role,
      candidate.suggested_page,item.reference_id,candidate)}>
      Open candidate PDF page</button>
    </div>)}
   </fieldset>
   <label className="locator-state">Human note state
    <select value={state} onChange={e=>setState(e.target.value as ReviewState)}>
     {STATES.map(kind=><option key={kind} value={kind}>{STATE_NAME[kind]}</option>)}
    </select>
   </label>
   <label className="locator-note">Private inspection note (not an issuer claim)
    <textarea value={note} rows={3} maxLength={900}
     onChange={event=>setNote(event.target.value)} />
   </label>
   <p className="locator-subtle">{inspected?
    'A human source inspection is recorded for this reference.':'No source inspection attested yet. Open the PDF and attest in the viewer first.'}</p>
   <button type="button" onClick={submit}>Save this human inspection note</button>
   {error&&<p role="alert" className="locator-error">{error}</p>}
  </div>}
 </article>;
}
function PreviewDialog({preview,source,onAttest,onClose}:{preview:Preview;
 source:Source;onAttest:()=>void;onClose:()=>void}){
 const closeRef=useRef<HTMLButtonElement>(null);
 useEffect(()=>{
  const before=document.activeElement as HTMLElement|null;
  closeRef.current?.focus();
  function key(event:KeyboardEvent){if(event.key==='Escape'){event.preventDefault();onClose();}}
  document.addEventListener('keydown',key);
  return()=>{document.removeEventListener('keydown',key);before?.focus();};
 },[onClose]);
 return <div className="locator-backdrop" role="presentation">
  <section className="locator-dialog" role="dialog" aria-modal="true"
   aria-labelledby="locator-preview-heading">
   <div className="locator-dialog-head"><h2 id="locator-preview-heading">
     {preview.role} source · page {preview.page}</h2>
    <button type="button" ref={closeRef} onClick={onClose}>Close (Esc)</button></div>
   {preview.candidate&&<p>Native text location suggestion · lexical match
    {(preview.candidate.combined_score*100).toFixed(1)}%. Suggested PDF box:
    {' '}{formatBox(preview.candidate)}. Inspect visible context independently.</p>}
   <Suspense fallback={<p role="status">Rendering PDF locally…</p>}>
    <PdfEvidencePreview file={source.file} pageNumber={preview.page}/>
   </Suspense>
   <div className="locator-dialog-actions"><p>Opening a source PDF is not itself
     verification of a claim. Confirm only that you inspected the visible page.</p>
    <button type="button" onClick={onAttest}>I have visually inspected this PDF page</button>
   </div>
  </section>
 </div>;
}
export default function LocatorApp(){
 const [report,setReport]=useState<LocatorExport|null>(null);
 const [rawFingerprint,setRawFingerprint]=useState<string|null>(null);
 const [sources,setSources]=useState<Partial<Record<Role,Source>>>({});
 const [log,setLog]=useState<HumanLog|null>(null);
 const [filters,setFilters]=useState<Filters>(DEFAULT);
 const [preview,setPreview]=useState<Preview|null>(null);
 const [banner,setBanner]=useState('');
 const headingRef=useRef<HTMLHeadingElement>(null);
 const rows=useMemo(()=>report&&log?matchingProposals(report,filters).filter(item=>{
  if(filters.state==='all')return true;
  return log.entries.find(entry=>entry.reference_id===item.reference_id)?.state===filters.state;
 }):[],[report,log,filters]);
 const currentPage=Math.min(filters.page,Math.max(0,Math.ceil(rows.length/PAGE_SIZE)-1));
 const visible=rows.slice(currentPage*PAGE_SIZE,(currentPage+1)*PAGE_SIZE);
 useEffect(()=>{if(report)headingRef.current?.focus();},[report]);
 function now(){return new Date().toISOString();}
 async function importReport(file:File){
  setReport(null);setRawFingerprint(null);setSources({});setLog(null);setPreview(null);
  const imported=await importLocatorExport(file);
  const digest=await fingerprintLocatorFile(file);
  setReport(imported);setRawFingerprint(digest);
  setLog(blankHumanLog(imported,digest,now()));setBanner('Local source locator imported. Load both PDFs before recording page inspection.');
 }
 async function importSource(role:Role,file:File){
  if(!report)throw new Error('Load the source-location JSON first');
  const tested=await verifyLocatorPdf(report,role,file);
  const source=await getDocument({data:new Uint8Array(await file.arrayBuffer()),
   enableXfa:false,useSystemFonts:false}).promise;
  try{
   if(source.numPages!==report.source_roles[role].source_page_count){
    throw new Error('PDF page count differs from the verified source-location record');
   }
  }finally{await source.destroy();}
  setSources(previous=>({...previous,[role]:{file:tested.file,pageCountVerified:true}}));
  setBanner(`${role} source PDF matches the exact recorded bytes and page count.`);
 }
 async function importHuman(file:File){
  if(!report||!rawFingerprint)throw new Error('Load source location data first');
  setLog(await loadHumanLog(file,report,rawFingerprint));
  setBanner('Private human observation notes were restored for the exact location report.');
 }
 function update(id:string,state:ReviewState,selected:Candidate|null,note:string){
  if(!report||!log||!rawFingerprint)throw new Error('No verified source report');
  const next=updateHumanEntry(log,report,rawFingerprint,id,
   {state,selectedCandidate:selected,note},now());
  setLog(next);setBanner('Private inspection record updated locally. The original PDF report was not changed.');
 }
 function attest(){
  if(!report||!log||!rawFingerprint||!preview)return;
  setLog(previous=>previous?updateHumanEntry(previous,report,rawFingerprint,
   preview.refId,{state:'page_inspected',sourceViewed:true},now()):previous);
  setBanner('Visual page inspection recorded. This does not authenticate the issuing organization.');
  setPreview(null);
 }
 function openPreview(role:Role,page:number,refId:string,candidate?:Candidate){
  if(!sources[role]){setBanner(`Load the verified ${role} PDF before inspecting a page.`);return;}
  setPreview({role,page,refId,candidate});
 }
 const stats=report?locatorSummary(report):null;
 return <div className="locator-shell"><header className="locator-header">
   <strong>NoticeBridge AI <span>· Private source locator</span></strong>
   <a href="https://github.com/sanskarIN/noticebridge-ai">Source repository</a>
  </header><main>
   <section className="locator-hero">
    <p>Offline evidence inspection</p>
    <h1>Find possible PDF quotation locations</h1>
    <p>Review native-text candidates against the original PDF page before making
      any decision. The similarity score is lexical, not model confidence or issuer
      authentication. No original evidence is silently corrected.</p>
   </section>
   <section className="locator-workspace" aria-labelledby="locator-import-heading">
    <h2 id="locator-import-heading">1. Import source-bound evidence</h2>
    <InputRow label="Private location proposal JSON" accept=".json,application/json"
     help="Generated by the local quote_candidates_cli; no network upload"
     onFile={importReport}/>
    {report&&<><p>Imported {report.reference_count} references and
      {' '}{report.candidate_count} candidate locations. Original and revised PDF
      fingerprints must be checked separately.</p>
      {ROLES.map(role=><InputRow key={role} label={`${role} source PDF`}
       accept=".pdf,application/pdf" help={sources[role]?'Bytes and pages verified':
         `Expected SHA-256 ${short(report.source_fingerprints[role])}`}
       onFile={file=>importSource(role,file)}/>)}
      <InputRow label="Restore earlier human inspection notes (optional)"
       accept=".json,application/json" help="Must match this exact locator JSON fingerprint"
       onFile={importHuman}/>
    </>}
    {banner&&<p className="locator-banner" role="status">{banner}</p>}
   </section>
   {report&&log&&<section className="locator-review" aria-labelledby="locator-review-heading">
    <h2 id="locator-review-heading" tabIndex={-1} ref={headingRef}>
     2. Review PDF source quotations</h2>
    <p>Both source PDFs must match their recorded fingerprints. Suggestions may refer
      to different requirements or be incomplete because native text extraction
      does not recover all scanned or graphical content.</p>
    <Metrics report={report} log={log}/>
    <div className="locator-filters">
     <label>Source role<select value={filters.role} onChange={event=>setFilters(f=>({...f,
      role:event.target.value as Filters['role'],page:0}))}>
      <option value="all">All source roles</option>{ROLES.map(role=><option key={role}>
       {role}</option>)}
     </select></label>
     <label>Locator status<select value={filters.status} onChange={event=>setFilters(f=>({...f,
      status:event.target.value as Filters['status'],page:0}))}>
      <option value="all">All statuses</option>{STATUSES.map(status=><option key={status}
       value={status}>{STATUS_NAME[status]}</option>)}
     </select></label>
     <label>Human notes<select value={filters.state} onChange={event=>setFilters(f=>({...f,
      state:event.target.value as Filters['state'],page:0}))}>
      <option value="all">All inspection states</option>{STATES.map(state=><option
       value={state} key={state}>{STATE_NAME[state]}</option>)}
     </select></label>
     <label>Reference ID or quotation SHA<input type="search" value={filters.query}
      onChange={event=>setFilters(f=>({...f,query:event.target.value,page:0}))}/></label>
     <label>Minimum lexical similarity ({Math.round(filters.minimumScore*100)}%)
      <input type="range" min={0} max={100} value={filters.minimumScore*100}
       onChange={event=>setFilters(f=>({...f,minimumScore:Number(event.target.value)/100,page:0}))}/>
     </label>
    </div>
    <p className="locator-count" role="status">Showing {visible.length} of
      {' '}{rows.length} matched source references.</p>
    {visible.map(item=><LocationCard key={item.reference_id} item={item} log={log}
     onInspect={openPreview} onChange={update}/>)}
    <nav className="locator-pagination" aria-label="PDF source citation pages">
     <button type="button" disabled={currentPage===0}
      onClick={()=>setFilters(f=>({...f,page:currentPage-1}))}>Previous</button>
     <span>Page {currentPage+1} of {Math.max(1,Math.ceil(rows.length/PAGE_SIZE))}</span>
     <button type="button" disabled={(currentPage+1)*PAGE_SIZE>=rows.length}
      onClick={()=>setFilters(f=>({...f,page:currentPage+1}))}>Next</button>
    </nav>
    <div className="locator-export"><h3>3. Export private human inspection notes</h3>
     <p>These notes remain on your computer until you choose to save them. They
      record human page inspections only and never replace original evidence.</p>
     <button type="button" onClick={()=>exportJson(log,'noticebridge-human-location-notes.json')}>
      Save private inspection log</button>
     <button type="button" onClick={()=>exportJson(humanInspectionSummary(log),
      'noticebridge-location-summary.json')}>Save quote-free summary</button>
     {stats?.skipped_by_budget&&<p className="locator-alert">
      {stats.skipped_by_budget} references were omitted by the worker budget and remain unreviewed.</p>}
    </div>
   </section>}
   <aside className="locator-warning"><strong>Safety and provenance boundary</strong>
    <p>Matching PDF words does not establish which notice is official, whether
      a requirement applies, or whether a date was superseded. Always check
      the publishing organization independently. No release approval is granted.</p>
   </aside>
  </main>
  {preview&&sources[preview.role]&&<PreviewDialog preview={preview}
   source={sources[preview.role]!} onClose={()=>setPreview(null)} onAttest={attest}/>}
  <footer>NoticeBridge AI · Apache-2.0 · Local review only</footer>
 </div>;
}
