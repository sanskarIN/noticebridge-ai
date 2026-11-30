/** Local coordinator-only human-machine traceability inspector.
 *
 * This screen intentionally must never be used during a blinded review round.
 * Every imported JSON stays in browser memory. Downloaded summaries contain
 * counts, source hashes, and no personally identifying reviewer information.
 */
import { useMemo, useRef, useState } from 'react';
import {
  compareTraceability, importTraceability, summarizeTraceability,
  type LoadedTraceability, type Resolution, type Risk, type TraceCase,
  type Traceability, type TraceSummary,
} from './index.ts';
import './traceability.css';

const RESOLUTION_LABELS: Record<Resolution, string> = {
  unreviewed: 'Awaiting two independent reviews',
  recorded_consensus: 'Recorded human consensus',
  consensus_uncertain: 'Both reviewers remain uncertain',
  reviewer_disagreement: 'Two reviewers disagree',
  adjudicated_uncertain: 'Adjudicator remains uncertain',
  recorded_adjudication: 'Third review recorded',
};
const SIGNAL_LABELS: Record<Risk,string> = {
  awaiting_two_human_reviews: 'Two human reviews required',
  unresolved_human_assessment: 'Human assessment unresolved',
  single_role_source_evidence: 'Only one PDF has quoted evidence',
  ocr_transcription_must_be_checked: 'OCR quotation needs visual verification',
  machine_confirmation_without_resolved_human_change: 'Machine conclusion lacks resolved human support',
  machine_positive_conflicts_with_human_review: 'Machine and human outcomes differ',
  human_change_not_identified_by_machine: 'Human change missing from machine output',
  unverified_local_model_suggestion: 'Unverified local model proposal',
};
const RESOLUTIONS = Object.keys(RESOLUTION_LABELS) as Resolution[];
const SIGNALS = Object.keys(SIGNAL_LABELS) as Risk[];
type Filters = {query:string; resolution:Resolution|'all'; signal:Risk|'all';
  source:'all'|'original'|'revised'|'both'; stage:'all'|'pending'|'reviewed';
  page:number;};
const EMPTY_FILTERS:Filters = {query:'',resolution:'all',signal:'all',
  source:'all',stage:'all',page:1};
const PAGE_SIZE=24;

function shortHash(input:string|null):string {
  return input ? `${input.slice(0,12)}…${input.slice(-8)}` : 'Not available';
}
function toError(error:unknown):string {
  return error instanceof Error ? error.message.slice(0,220) : 'Imported data failed validation';
}
function localJsonDownload(filename:string, value:unknown):void {
  const blob=new Blob([JSON.stringify(value,null,2)+'\n'],
    {type:'application/json;charset=utf-8'});
  const url=URL.createObjectURL(blob);
  try {
    const a=document.createElement('a'); a.href=url; a.download=filename; a.click();
  } finally {
    window.setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
}
function Banner(){
  return <div className="trace-banner" role="note">
    <strong>Coordinator-only private evidence.</strong> Do not share this view,
    its imported JSON, or machine labels with blinded reviewers. Local structural
    validation does not authenticate publishers, human reviewers, source PDFs,
    or release approval. Rebuild and verify imported indexes with the Python CLI
    before making decisions. The files are processed in this browser only.
  </div>;
}
function ImportControl({name,onLoad,allowClear=false,onClear}: {
  name:string; onLoad:(file:File)=>Promise<void>; allowClear?:boolean; onClear?:()=>void;
}){
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const inputRef=useRef<HTMLInputElement>(null);
  async function changed(event:React.ChangeEvent<HTMLInputElement>){
    const file=event.currentTarget.files?.[0];event.currentTarget.value='';
    if(!file)return;
    setBusy(true);setError('');
    try {await onLoad(file);} catch(cause){setError(toError(cause));} finally{setBusy(false);}
  }
  return <div className="trace-import-control">
    <label><span>{name}</span>
      <input ref={inputRef} type="file" accept=".json,application/json"
        onChange={event=>void changed(event)} disabled={busy}/></label>
    {busy&&<p role="status">Reading local record…</p>}
    {error&&<p role="alert" className="trace-error">{error}</p>}
    {allowClear&&<button type="button" onClick={onClear}>Remove secondary snapshot</button>}
  </div>;
}
function Metrics({summary}: {summary:TraceSummary}) {
  const items:[string,number|string][]=[
    ['Source cases',summary.case_count],
    ['Review rounds',summary.round_count],
    ['Completed review pairs',`${summary.complete_pairs} / ${summary.total_pairs}`],
    ['Unreviewed cases',summary.unreviewed_cases],
    ['Human assessment unresolved',summary.unresolved_cases],
    ['OCR evidence cases',summary.ocr_cases],
    ['Both PDF roles cited',summary.paired_role_cases],
    ['Third-review adjudications',summary.adjudications],
  ];
  return <div className="trace-metrics" aria-label="Evidence review summary">
    {items.map(([label,value])=><div key={label} className="trace-metric">
      <strong>{value}</strong><span>{label}</span>
    </div>)}
  </div>;
}
function ReviewRow({row,showMachine}:{row:TraceCase;showMachine:boolean}){
  const [expanded,setExpanded]=useState(false);
  return <article className="trace-case" id={`trace-${row.case_id}`}>
    <div className="trace-case-main">
      <div><strong>{row.case_id}</strong>
        <small>{row.round_id} · {RESOLUTION_LABELS[row.human_resolution]}</small>
      </div>
      <button type="button" aria-expanded={expanded} aria-controls={`details-${row.case_id}`}
        onClick={()=>setExpanded(value=>!value)}>
        {expanded?'Hide evidence metadata':'Inspect source metadata'}
      </button>
    </div>
    {row.review_priority_signals.length>0&&<ul className="trace-flags">
      {row.review_priority_signals.map(flag=><li key={flag}>{SIGNAL_LABELS[flag]}</li>)}
    </ul>}
    {expanded&&<div className="trace-case-detail" id={`details-${row.case_id}`}>
      <dl>
        <div><dt>Two completed reviews</dt><dd>{row.human_review_pair_recorded?'Recorded':'Pending'}</dd></div>
        <div><dt>Third review</dt><dd>{row.independent_adjudication_recorded?'Recorded':'Not recorded'}</dd></div>
        <div><dt>Human relation</dt><dd>{row.resolved_relation??'Not resolved'}</dd></div>
        <div><dt>Change kind</dt><dd>{row.resolved_change_kind??'Not resolved'}</dd></div>
        {showMachine&&<>
          <div><dt>Coordinator finding</dt><dd>{row.coordinator_finding_id??'Unmapped'}</dd></div>
          <div><dt>Machine status</dt><dd>{row.machine_status??'Unmapped'}</dd></div>
          <div><dt>Machine category</dt><dd>{row.machine_category??'Unmapped'}</dd></div>
          <div><dt>Match method</dt><dd>{row.machine_match_method??'Unmapped'}</dd></div>
        </>}
      </dl>
      <h4>Hash-linked PDF references</h4>
      <p>These fields do not include the PDF or the quotation. Open the exact source
        PDF separately to inspect the real page and text.</p>
      <table><thead><tr><th>Role</th><th>Page</th><th>Extraction</th>
        <th>Quote SHA-256</th><th>Bounding box</th></tr></thead>
        <tbody>{row.source_references.map((ref,i)=><tr key={`${ref.role}-${ref.page}-${i}`}>
          <td>{ref.role}</td><td>{ref.page}</td><td>{ref.extraction}</td>
          <td><code title={ref.quote_sha256}>{shortHash(ref.quote_sha256)}</code></td>
          <td>{ref.bbox.join(', ')}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </article>;
}
function Queue({value,summary}:{value:Traceability;summary:TraceSummary}){
  const [filters,setFilters]=useState<Filters>(EMPTY_FILTERS);
  const focusRef=useRef<HTMLParagraphElement>(null);
  const rows=useMemo(()=>{
    const query=filters.query.trim().toLowerCase();
    return value.cases.filter(item=>{
      if(query&&!`${item.case_id} ${item.round_id} ${item.coordinator_finding_id??''}`
        .toLowerCase().includes(query))return false;
      if(filters.resolution!=='all'&&item.human_resolution!==filters.resolution)return false;
      if(filters.signal!=='all'&&!item.review_priority_signals.includes(filters.signal))return false;
      if(filters.stage==='pending'&&item.human_review_pair_recorded)return false;
      if(filters.stage==='reviewed'&&!item.human_review_pair_recorded)return false;
      const roles=new Set(item.source_references.map(ref=>ref.role));
      if(filters.source==='both'&&roles.size!==2)return false;
      if((filters.source==='original'||filters.source==='revised')&&!roles.has(filters.source))return false;
      return true;
    });
  },[filters,value]);
  const pages=Math.max(1,Math.ceil(rows.length/PAGE_SIZE));
  const page=Math.min(filters.page,pages);
  const shown=rows.slice((page-1)*PAGE_SIZE,page*PAGE_SIZE);
  function change(update:Partial<Filters>){setFilters(current=>({...current,...update,page:1}));}
  function navigate(direction:number){
    setFilters(current=>({...current,page:Math.min(pages,Math.max(1,page+direction))}));
    focusRef.current?.focus();
  }
  return <section className="trace-queue" aria-labelledby="trace-queue-heading">
    <div className="trace-section-head"><div><h2 id="trace-queue-heading">Source-linked review queue</h2>
      <p>Filter recorded outcomes and outstanding inspection flags. This is not a list of
        official instructions.</p></div>
      <button type="button" onClick={()=>setFilters(EMPTY_FILTERS)}>Reset filters</button></div>
    <div className="trace-filters">
      <label>Search case or round
        <input type="search" value={filters.query} onChange={e=>change({query:e.target.value})}/>
      </label>
      <label>Human outcome
        <select value={filters.resolution} onChange={e=>change({resolution:e.target.value as Filters['resolution']})}>
          <option value="all">All outcomes</option>
          {RESOLUTIONS.map(code=><option key={code} value={code}>{RESOLUTION_LABELS[code]}</option>)}
        </select></label>
      <label>Inspection signal
        <select value={filters.signal} onChange={e=>change({signal:e.target.value as Filters['signal']})}>
          <option value="all">All signals</option>
          {SIGNALS.map(code=><option key={code} value={code}>{SIGNAL_LABELS[code]}</option>)}
        </select></label>
      <label>Source role
        <select value={filters.source} onChange={e=>change({source:e.target.value as Filters['source']})}>
          <option value="all">Any PDF</option><option value="original">Original PDF</option>
          <option value="revised">Revised PDF</option><option value="both">Both PDFs</option>
        </select></label>
      <label>Paired human review
        <select value={filters.stage} onChange={e=>change({stage:e.target.value as Filters['stage']})}>
          <option value="all">Any status</option><option value="pending">Pending</option>
          <option value="reviewed">Completed</option>
        </select></label>
    </div>
    <p className="trace-count" role="status" ref={focusRef} tabIndex={-1}>
      {rows.length?`Showing ${(page-1)*PAGE_SIZE+1}–${(page-1)*PAGE_SIZE+shown.length}`:
        'No matching cases'} of {rows.length} filtered ({summary.case_count} total)
    </p>
    <div className="trace-cases">
      {shown.map(item=><ReviewRow key={item.case_id} row={item}
        showMachine={summary.coordinator_machine_labels_included}/>)}
    </div>
    {pages>1&&<nav className="trace-pagination" aria-label="Review-queue pages">
      <button disabled={page===1} onClick={()=>navigate(-1)}>Previous page</button>
      <span>Page {page} of {pages}</span>
      <button disabled={page===pages} onClick={()=>navigate(1)}>Next page</button>
    </nav>}
  </section>;
}
function Snapshot({record}:{record:LoadedTraceability}) {
  const summary=useMemo(()=>summarizeTraceability(record.value),[record]);
  return <section className="trace-snapshot" aria-labelledby="trace-snapshot-heading">
    <h2 id="trace-snapshot-heading">Imported coordinator record</h2>
    <dl className="trace-metadata">
      <div><dt>Local filename</dt><dd>{record.filename}</dd></div>
      <div><dt>SHA-256 (canonical JSON)</dt><dd><code>{record.sha256}</code></dd></div>
      <div><dt>Original PDF SHA-256</dt><dd><code>{summary.source_fingerprints.original}</code></dd></div>
      <div><dt>Revised PDF SHA-256</dt><dd><code>{summary.source_fingerprints.revised}</code></dd></div>
      <div><dt>Root review packet</dt><dd><code>{shortHash(summary.root_packet_sha256)}</code></dd></div>
      <div><dt>Frozen routing plan</dt><dd><code>{shortHash(summary.review_plan_sha256)}</code></dd></div>
    </dl>
    <Metrics summary={summary}/>
    <p className="trace-private-warning">{summary.coordinator_machine_labels_included?
      'Machine-label mapping is included. Keep this file coordinator-private.':
      'This index contains no machine labels; it is still private review information.'}</p>
    <button type="button" onClick={()=>localJsonDownload('noticebridge-traceability-counts.json',{
      ...summary,import_sha256:record.sha256,
      warning:'Counts are source-bound structural summaries, not independent review verification',
    })}>Export quote-free, label-free counts</button>
    <Queue key={record.sha256} value={record.value} summary={summary}/>
  </section>;
}
function Compare({earlier,later}:{earlier:LoadedTraceability;later:LoadedTraceability}){
  const comparison=useMemo(()=>{
    try{return {diff:compareTraceability(earlier.value,later.value),error:''};}
    catch(cause){return {diff:null,error:toError(cause)};}
  },[earlier,later]);
  return <section className="trace-compare" aria-labelledby="trace-compare-heading">
    <h2 id="trace-compare-heading">Compare exact source-matched review snapshots</h2>
    {comparison.error?<p role="alert" className="trace-error">{comparison.error}</p>:
      comparison.diff&&<>
        <p>Only structural progress is compared. A changed human label does not independently
          establish the correctness of a judgment or the authority of a notice.</p>
        <dl className="trace-change-metrics">
          <div><dt>Human review rounds</dt><dd>{comparison.diff.earlier_completed_pairs} → {comparison.diff.later_completed_pairs}</dd></div>
          <div><dt>Third-review rounds</dt><dd>{comparison.diff.earlier_adjudications} → {comparison.diff.later_adjudications}</dd></div>
          <div><dt>Cases progressed</dt><dd>{comparison.diff.advanced_case_ids.length}</dd></div>
          <div><dt>Cases regressed</dt><dd>{comparison.diff.regressed_case_ids.length}</dd></div>
          <div><dt>Human outcomes changed</dt><dd>{comparison.diff.changed_case_ids.length}</dd></div>
        </dl>
        <button type="button" onClick={()=>localJsonDownload('noticebridge-traceability-delta.json',{
          ...comparison.diff,earlier_digest:earlier.sha256,later_digest:later.sha256,
          authority_not_verified:true,
        })}>Export source-bound difference summary</button>
      </>}
  </section>;
}

export default function TraceabilityApp(){
  const [primary,setPrimary]=useState<LoadedTraceability|null>(null);
  const [secondary,setSecondary]=useState<LoadedTraceability|null>(null);
  return <div className="trace-shell">
    <header className="trace-topbar"><strong>NoticeBridge AI</strong><span>Private coordinator workspace</span></header>
    <main>
      <div className="trace-hero"><p className="trace-eyebrow">INDEPENDENT EVIDENCE REVIEW</p>
        <h1>Trace each finding to its source and human review.</h1>
        <p>Inspect a frozen index of PDF quotations, independent reviewer outcomes,
          adjudication, and machine disagreements without re-running a model or uploading files.</p></div>
      <Banner/>
      <section className="trace-imports" aria-labelledby="trace-import-heading">
        <h2 id="trace-import-heading">Open local traceability records</h2>
        <div className="trace-import-grid">
          <ImportControl name="Primary human-machine traceability index"
            onLoad={async file=>{setPrimary(await importTraceability(file));setSecondary(null);}}/>
          <ImportControl name="Optional matching later review snapshot"
            onLoad={async file=>setSecondary(await importTraceability(file))}
            allowClear={secondary!==null} onClear={()=>setSecondary(null)}/>
        </div>
        <p>Use <code>python -m noticebridge.review_traceability_cli</code> to
          independently rebuild the index before importing it here. The optional second file
          is compared only if it references the identical PDF hashes, review plan,
          case identities and coordinator mapping.</p>
      </section>
      {primary&&<Snapshot record={primary}/>}
      {primary&&secondary&&<Compare earlier={primary} later={secondary}/>}
      {!primary&&<div className="trace-placeholder" role="status">
        No private record loaded. Your PDF evidence and human-review data remain on this device.
      </div>}
    </main>
    <footer>NoticeBridge AI · Human evidence is not issuer authentication · No automatic release approval</footer>
  </div>;
}
