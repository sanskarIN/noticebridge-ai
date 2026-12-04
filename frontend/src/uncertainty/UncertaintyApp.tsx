/** Fully local, evidence-bound statistical review with no network requests.
 * A data record marked "independently reviewed" is operator-supplied metadata,
 * not proof of reviewer identity, source authenticity or model calibration.
 */
import {useEffect,useMemo,useRef,useState,type ChangeEvent} from 'react';
import {
  importEvidenceSet,importPlan,importUncertaintyResult,uncertaintySummary,
  type LoadedEvidence,type LoadedPlan,type UncertaintyResult,type Gate,
  type GroupMetrics,type Interval,
} from './uncertainty.ts';
import './uncertainty.css';

type GroupMode='event'|'issuer';
type ViewMode='all'|'failed'|'passed';
type GroupOrder='name'|'cases'|'precision'|'unresolved';
const GATE_LABEL:Record<string,string>={
 minimum_heldout_cases:'Held-out sample size',
 minimum_event_families:'Independent event families',
 minimum_issuers:'Distinct source issuers',
 minimum_human_resolved_fraction:'Human-label coverage',
 confirmed_precision_wilson_lower_95:'Confirmed precision, 95% lower bound',
 material_change_recall_wilson_lower_95:'Material change recall, 95% lower bound',
 unsupported_confirmed_changes:'Incorrect machine confirmations',
 unreviewed_machine_confirmations:'Confirmations without human labels',
 ocr_vs_native_precision_gap:'OCR versus native precision gap',
 event_family_precision_spread:'Differences among event families',
 independent_real_sources:'Genuine independently reviewed documents',
 every_heldout_source_replayed:'Exact source replay for held-out cases',
};
function abbrev(value:string|null){return value?`${value.slice(0,12)}…${value.slice(-8)}`:'Not available';}
function percent(value:number|null):string{
 return value===null?'Unknown':`${(value*100).toFixed(1)}%`;
}
function describeGate(observed:Gate['observed']):string{
 if(observed===null)return 'Unmeasured';
 if(typeof observed==='boolean')return observed?'Yes':'No';
 return Number.isInteger(observed)?String(observed):percent(observed);
}
function escapeFilename(value:string){return value.replace(/[^a-zA-Z0-9_.-]/g,'-').slice(0,120);}
function downloadJson(value:object,filename:string){
 const blob=new Blob([JSON.stringify(value,null,2)+'\n'],{type:'application/json'});
 const url=URL.createObjectURL(blob);
 const a=document.createElement('a');a.href=url;a.download=escapeFilename(filename);a.click();
 window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function ImportRow({label,description,onImport,disabled,ready}: {
 label:string;description:string;onImport:(file:File)=>Promise<void>;
 disabled:boolean;ready:boolean;
}){
 const [busy,setBusy]=useState(false);const [error,setError]=useState('');
 async function changed(event:ChangeEvent<HTMLInputElement>){
  const file=event.currentTarget.files?.[0];event.currentTarget.value='';
  if(!file)return;setError('');setBusy(true);
  try{await onImport(file);}catch(cause){
   const message=cause instanceof Error?cause.message:'Unsupported local evidence';
   setError(message.slice(0,200));
  }finally{setBusy(false);}
 }
 return <div className="uncertainty-import">
   <label><span><strong>{label}</strong><small>{description}</small></span>
     <input type="file" accept=".json,application/json" disabled={disabled||busy}
       aria-label={label} onChange={e=>void changed(e)}/>
   </label>
   <span className={ready?'uncertainty-ready':'uncertainty-pending'}>
     {busy?'Checking…':ready?'Source-bound':'Not loaded'}
   </span>
   {error&&<p role="alert" className="uncertainty-error">{error}</p>}
 </div>;
}
function IntervalBar({value,label}:{value:Interval;label:string}){
 const lower=value.lower_95,upper=value.upper_95,point=value.point;
 return <div className="uncertainty-interval">
  <div className="uncertainty-interval-head">
   <strong>{label}</strong><span>{percent(point)}</span>
  </div>
  {point===null||lower===null||upper===null?
   <p className="uncertainty-no-data">No eligible denominator; confidence is unknown.</p>
   :<>
    <div className="uncertainty-track" aria-label={`${label}: ${percent(point)}; 95% interval ${percent(lower)} to ${percent(upper)}`}>
     <div className="uncertainty-range" style={{left:`${lower*100}%`,width:`${(upper-lower)*100}%`}}/>
     <div className="uncertainty-point" style={{left:`${point*100}%`}}/>
    </div>
    <div className="uncertainty-axis"><span>0%</span><span>95% Wilson interval · {percent(lower)}–{percent(upper)}</span><span>100%</span></div>
   </>}
  <p className="uncertainty-denominator">{value.numerator} qualifying out of {value.denominator} evaluated examples</p>
 </div>;
}
function GateCard({gate}:{gate:Gate}){
 return <article className={`uncertainty-gate ${gate.passed?'passed':'failed'}`}>
   <div><strong>{GATE_LABEL[gate.name]??gate.name.replaceAll('_',' ')}</strong>
    <span className="uncertainty-gate-state">{gate.passed?'Threshold met':'Not demonstrated'}</span>
   </div>
   <p>{gate.reason}</p>
   <dl><div><dt>Observed</dt><dd>{describeGate(gate.observed)}</dd></div>
    <div><dt>Required</dt><dd>{describeGate(gate.required)}</dd></div></dl>
 </article>;
}
function GroupTable({groups,order}:{groups:GroupMetrics[];order:GroupOrder}){
 const rows=useMemo(()=>[...groups].sort((a,b)=>{
  if(order==='cases')return b.cases-a.cases||a.name.localeCompare(b.name);
  if(order==='unresolved')return b.confusion.unresolved_human-a.confusion.unresolved_human||
   a.name.localeCompare(b.name);
  if(order==='precision')return (a.confirmed_precision.lower_95??-1)-
   (b.confirmed_precision.lower_95??-1)||a.name.localeCompare(b.name);
  return a.name.localeCompare(b.name);
 }),[groups,order]);
 return <div className="uncertainty-table-wrap"><table>
  <thead><tr><th scope="col">Declared group</th><th scope="col">Cases</th>
   <th scope="col">Human unresolved</th><th scope="col">Precision</th>
   <th scope="col">95% lower bound</th><th scope="col">OCR cases</th></tr></thead>
  <tbody>{rows.map(group=><tr key={group.name}>
   <th scope="row">{group.name}</th><td>{group.cases}</td>
   <td>{group.confusion.unresolved_human}</td>
   <td>{percent(group.confirmed_precision.point)}</td>
   <td>{percent(group.confirmed_precision.lower_95)}</td>
   <td>{group.ocr_case_count}</td>
  </tr>)}</tbody>
 </table></div>;
}
function Distinctions({value}:{value:UncertaintyResult}){
 const confusion=value.micro.confusion;
 return <div className="uncertainty-distinctions">
  <div><span>True confirmations</span><strong>{confusion.true_positive}</strong></div>
  <div><span>Incorrect confirmations</span><strong>{confusion.false_positive}</strong></div>
  <div><span>Missed material changes</span><strong>{confusion.false_negative}</strong></div>
  <div><span>Correct non-confirmations</span><strong>{confusion.true_negative}</strong></div>
  <div><span>Without human resolution</span><strong>{confusion.unresolved_human}</strong></div>
  <div><span>Non-confirmations / abstentions</span><strong>{confusion.selective_abstentions}</strong></div>
 </div>;
}
export default function UncertaintyApp(){
 const [dataset,setDataset]=useState<LoadedEvidence|null>(null);
 const [plan,setPlan]=useState<LoadedPlan|null>(null);
 const [result,setResult]=useState<UncertaintyResult|null>(null);
 const [gateView,setGateView]=useState<ViewMode>('failed');
 const [filterText,setFilterText]=useState('');
 const [groupMode,setGroupMode]=useState<GroupMode>('event');
 const [groupOrder,setGroupOrder]=useState<GroupOrder>('cases');
 const headingRef=useRef<HTMLHeadingElement>(null);
 useEffect(()=>{if(result)headingRef.current?.focus();},[result]);
 const displayGates=useMemo(()=>result?.gates.filter(gate=>{
  if(gateView==='failed'&&gate.passed)return false;
  if(gateView==='passed'&&!gate.passed)return false;
  return (GATE_LABEL[gate.name]??gate.name).toLowerCase().includes(filterText.toLowerCase());
 })??[],[result,gateView,filterText]);
 const groups=groupMode==='event'?result?.by_event_family??[]:result?.by_issuer??[];
 async function importDataset(file:File){
  setDataset(null);setPlan(null);setResult(null);
  setDataset(await importEvidenceSet(file));
 }
 async function importPolicy(file:File){
  if(!dataset)throw new Error('Load the frozen dataset before its threshold plan');
  setPlan(null);setResult(null);
  setPlan(await importPlan(file,dataset));
 }
 async function importReport(file:File){
  if(!dataset||!plan)throw new Error('Load dataset and threshold plan first');
  setResult(null);
  setResult(await importUncertaintyResult(file,dataset,plan));
 }
 return <div className="uncertainty-shell">
  <header className="uncertainty-header">
   <div className="uncertainty-brand"><span className="uncertainty-mark">N↗</span>
    <strong>NoticeBridge AI</strong><span className="uncertainty-brand-extra">Evaluation workbench</span>
   </div>
   <a href="https://github.com/sanskarIN/noticebridge-ai" target="_blank" rel="noopener noreferrer">Source repository</a>
  </header>
  <main>
   <section className="uncertainty-hero">
    <p className="uncertainty-kicker">Offline engineering evaluation</p>
    <h1>Measure uncertainty before trusting a result.</h1>
    <p>Compare independently labeled notice outcomes with model claims. Inspect small-sample
      confidence intervals, OCR coverage, issuer strata, event-family variability and
      declared release gates. No files are uploaded from this browser.</p>
   </section>
   <aside className="uncertainty-caution" role="note">
    <strong>Not an authority or release certificate.</strong>
    A recorded reviewer label is not authenticated human ground truth. A source PDF
    fingerprint is not proof that the issuer published the notice. Numeric confidence
    intervals assume independent observations; event-family clustering can narrow
    the true effective sample size. This workbench cannot authorize publication.
   </aside>
   <section className="uncertainty-section" aria-labelledby="uncertainty-import-heading">
    <div className="uncertainty-title"><h2 id="uncertainty-import-heading">Import frozen local evidence</h2>
     <p>Use the canonical JSON exported by the offline Python evaluation CLI.</p></div>
    <div className="uncertainty-import-grid">
     <ImportRow label="1. Frozen evaluation data" description="Sources, machine and independent human labels"
      ready={dataset!==null} disabled={false} onImport={importDataset}/>
     <ImportRow label="2. Threshold plan" description="Bound to the exact dataset digest"
      ready={plan!==null} disabled={dataset===null} onImport={importPolicy}/>
     <ImportRow label="3. Evaluation result" description="Recalculated, not trusted on import"
      ready={result!==null} disabled={dataset===null||plan===null} onImport={importReport}/>
    </div>
    {dataset&&<div className="uncertainty-fingerprints">
     <span>Dataset <code>{abbrev(dataset.datasetSha256)}</code></span>
     <span>Corpus <code>{abbrev(dataset.value.corpus_sha256)}</code></span>
     {plan&&<span>Plan <code>{abbrev(plan.planSha256)}</code></span>}
    </div>}
   </section>
   {result&&<>
    <section className="uncertainty-section" aria-labelledby="uncertainty-results-heading">
     <div className="uncertainty-title uncertainty-title-actions">
      <div><h2 id="uncertainty-results-heading" ref={headingRef} tabIndex={-1}>Held-out evaluation</h2>
       <p>Development rows are excluded. The metrics below are independently replayed.</p></div>
      <button type="button" onClick={()=>downloadJson(uncertaintySummary(result),
       'noticebridge-uncertainty-summary.json')}>Export quote-free summary</button>
     </div>
     <div className="uncertainty-metrics">
      <div><strong>{result.heldout_cases}</strong><span>Held-out cases</span></div>
      <div><strong>{result.event_family_count}</strong><span>Event families</span></div>
      <div><strong>{result.issuer_count}</strong><span>Issuer groups</span></div>
      <div><strong>{result.gates.filter(gate=>!gate.passed).length}</strong><span>Failed or unknown gates</span></div>
     </div>
     <div className="uncertainty-two-col">
      <IntervalBar label="Precision of confirmed changes" value={result.micro.confirmed_precision}/>
      <IntervalBar label="Recall of material changes" value={result.micro.material_recall}/>
      <IntervalBar label="Resolved independent human labels" value={result.micro.human_resolution_fraction}/>
      <IntervalBar label="Non-confirmation / abstention rate" value={result.micro.selective_abstention}/>
     </div>
     <div className="uncertainty-extra">
      <p><strong>OCR versus native-text precision gap:</strong> {percent(result.ocr_native_precision_gap)}</p>
      <p><strong>Event-family precision spread:</strong> {percent(result.event_family_precision_spread)}</p>
      <p><strong>Source replay records:</strong> {result.heldout_source_replay_count}/{result.heldout_cases}</p>
     </div>
     <h3>Recorded confusion counts</h3><Distinctions value={result}/>
    </section>
    <section className="uncertainty-section" aria-labelledby="uncertainty-gates-heading">
     <div className="uncertainty-title"><h2 id="uncertainty-gates-heading">Declared acceptance gates</h2>
      <p>A passed user-declared gate does not establish safety, authenticity or release readiness.</p></div>
     <div className="uncertainty-filter">
      <label>Show<select value={gateView} onChange={e=>setGateView(e.target.value as ViewMode)}>
       <option value="failed">Unmet or unknown</option><option value="all">All gates</option>
       <option value="passed">Thresholds met</option>
      </select></label>
      <label>Filter gates<input type="search" value={filterText} onChange={e=>setFilterText(e.target.value)}
       placeholder="e.g. OCR, issuer, human"/></label>
     </div>
     <p role="status" className="uncertainty-count">Showing {displayGates.length} of {result.gates.length} gates</p>
     <div className="uncertainty-gates">
      {displayGates.map(gate=><GateCard key={gate.name} gate={gate}/>)}
      {displayGates.length===0&&<p>No gates match this filter.</p>}
     </div>
    </section>
    <section className="uncertainty-section" aria-labelledby="uncertainty-groups-heading">
     <div className="uncertainty-title"><h2 id="uncertainty-groups-heading">Subgroup inspection</h2>
      <p>Group rates can be unstable. Read denominators before comparing percentages.</p></div>
     <div className="uncertainty-filter">
      <label>Group by<select value={groupMode} onChange={e=>setGroupMode(e.target.value as GroupMode)}>
       <option value="event">Event family</option><option value="issuer">Issuer label</option>
      </select></label>
      <label>Sort by<select value={groupOrder} onChange={e=>setGroupOrder(e.target.value as GroupOrder)}>
       <option value="cases">Case count</option><option value="precision">Lowest precision bound</option>
       <option value="unresolved">Unresolved human labels</option><option value="name">Group name</option>
      </select></label>
     </div>
     <p role="status">{groups.length} source-labelled groups</p>
     <GroupTable groups={groups} order={groupOrder}/>
    </section>
    <section className="uncertainty-section uncertainty-limitations">
     <h2>Interpretation limits</h2>
     <ul>{result.limitations.map(message=><li key={message}>{message}</li>)}</ul>
     <p><strong>Release approved: No.</strong> Final human evaluation, full CI, issuer-source
      inspection and deployment approval are separate from this calculation.</p>
    </section>
   </>}
  </main>
  <footer className="uncertainty-footer">NoticeBridge AI · Local evaluation · No external source authority claimed</footer>
 </div>;
}
