/**
 * Independent source-inspection browser interface.
 *
 * Coordinator risk labels are absent by design. Reviewers inspect the exact
 * local PDFs and may record a completed inspection only after both source
 * fingerprints and page counts match the packet. Browser memory is the only
 * working store; exporting a draft is always explicit.
 */
import {lazy,Suspense,useEffect,useRef,useState,type ChangeEvent} from 'react';
import {getDocument,GlobalWorkerOptions} from 'pdfjs-dist';
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import {
  importPacket,editAnswer,completedCount,finishInspection,summary,verifySourcePdf,
  type InspectionAnswer,type InspectionPacket,type VerifiedPdf,type QuoteEvidence,
  type Role,type QuoteCheck,type MeaningCheck,
} from './protocol.ts';
import './inspection.css';

GlobalWorkerOptions.workerSrc=workerUrl;
const Preview=lazy(()=>import('../PdfEvidencePreview.tsx'));
type OpenSource={evidence:QuoteEvidence;caseId:string};
const OPTIONS_QUOTE:[QuoteCheck,string][]=[
 ['unanswered','Choose after inspecting PDF'],['present','Quotation is present on the cited page'],
 ['absent','Quotation not found on the cited page'],['uncertain','Cannot determine from this PDF'],
];
const OPTIONS_MEANING:[MeaningCheck,string][]=[
 ['unanswered','Choose after inspecting PDF'],['same_requirement','Passages concern the same requirement'],
 ['different_requirement','Passages concern different requirements'],
 ['uncertain','Cannot establish the scope of the requirement'],
];
function displayError(error:unknown){
 return error instanceof Error?error.message.slice(0,200):'Unable to validate local inspection data';
}
function download(name:string,payload:unknown){
 const url=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)+'\n'],
  {type:'application/json;charset=utf-8'}));
 const link=document.createElement('a');link.href=url;link.download=name;link.click();
 window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function previewEvidence(row:QuoteEvidence,file:File){
 return {document_id:row.role,filename:file.name,page:row.page,text:row.quote,
  bbox:row.bbox,extraction_method:row.extraction,page_width:row.page_width,
  page_height:row.page_height,page_rotation:row.page_rotation};
}
function AnswerForm({answer,index,sourceReady,onChange}:{
 answer:InspectionAnswer;index:number;sourceReady:boolean;
 onChange:(patch:Partial<InspectionAnswer>)=>void;
}){
 return <div className="inspect-answers">
  <label>Quotation check
   <select aria-label={`Quotation check for case ${index+1}`} value={answer.quotation_check}
    onChange={e=>onChange({quotation_check:e.target.value as QuoteCheck})}>
    {OPTIONS_QUOTE.map(([id,label])=><option key={id} value={id}>{label}</option>)}
   </select>
  </label>
  <label>Requirement context
   <select aria-label={`Requirement context for case ${index+1}`} value={answer.meaning_check}
    onChange={e=>onChange({meaning_check:e.target.value as MeaningCheck})}>
    {OPTIONS_MEANING.map(([id,label])=><option key={id} value={id}>{label}</option>)}
   </select>
  </label>
  <label className="inspect-notes">Inspection notes (private; optional)
   <textarea aria-label={`Inspection notes for case ${index+1}`}
    value={answer.note} rows={3} maxLength={1200}
    onChange={e=>onChange({note:e.target.value})}
    placeholder="Record uncertainty without changing the original quotation"/>
  </label>
  <label className="inspect-check"><input type="checkbox"
   aria-label={`Visually inspected source for case ${index+1}`}
   checked={answer.source_visually_inspected}
   disabled={!sourceReady}
   onChange={e=>onChange({source_visually_inspected:e.target.checked})}/>
   I inspected the cited passage in the matching local PDF file(s).
  </label>
  {!sourceReady&&<small>Load and verify both source PDFs to enable visual-attestation marking.</small>}
 </div>;
}
export default function InspectionApp(){
 const [packet,setPacket]=useState<InspectionPacket|null>(null);
 const [pdfs,setPdfs]=useState<Partial<Record<Role,VerifiedPdf>>>({});
 const [selected,setSelected]=useState(0);
 const [openSource,setOpenSource]=useState<OpenSource|null>(null);
 const [error,setError]=useState('');
 const [busy,setBusy]=useState(false);
 const [notice,setNotice]=useState('');
 const version=useRef(0);
 const heading=useRef<HTMLHeadingElement>(null);
 const pdfHeading=useRef<HTMLHeadingElement>(null);
 useEffect(()=>{if(packet)heading.current?.focus();},[packet?.reviewer_slot]);
 useEffect(()=>{if(openSource)pdfHeading.current?.focus();},[openSource]);
 useEffect(()=>()=>{version.current+=1;},[]);
 function reset(){
  version.current+=1;setPacket(null);setPdfs({});setOpenSource(null);
  setNotice('');setError('');setSelected(0);setBusy(false);
 }
 async function load(file:File){
  reset();const current=version.current;setBusy(true);
  try{
   const candidate=await importPacket(file);
   if(version.current!==current)return;
   setPacket(candidate);setNotice('Imported a blank blinded review packet.');
  }catch(cause){if(version.current===current)setError(displayError(cause));}
  finally{if(version.current===current)setBusy(false);}
 }
 async function verifyPdf(role:Role,file:File){
  if(!packet)return;
  const current=++version.current;
  // A different PDF selection invalidates previous visual inspection attestations.
  // Never re-use a completed review against a changed source-file selection.
  setPacket(previous=>previous?{...previous,completed:false,
   answers:previous.answers.map(item=>({...item,source_visually_inspected:false}))}:previous);
  setNotice('PDF selection changed. Inspect each source page again before completion.');
  setPdfs(previous=>{const next={...previous};delete next[role];return next;});
  setOpenSource(null);setError('');setBusy(true);
  try{
   const candidate=await verifySourcePdf(packet,role,file,async(bytes)=>{
    const pdf=await getDocument({data:bytes.slice()}).promise;
    return {numPages:pdf.numPages,destroy:()=>pdf.destroy()};
   });
   if(version.current!==current)return;
   setPdfs(previous=>({...previous,[role]:candidate}));
  }catch(cause){if(version.current===current)setError(displayError(cause));}
  finally{if(version.current===current)setBusy(false);}
 }
 function changeAnswer(index:number,patch:Partial<InspectionAnswer>){
  if(!packet||busy)return;
  try{
   setPacket(editAnswer(packet,index,patch));
   setNotice('Unsaved changes. Export a draft to preserve your work.');
  }catch(cause){setError(displayError(cause));}
 }
 function complete(){
  if(!packet)return;
  try{
   const done=finishInspection(packet,pdfs);
   setPacket(done);setNotice('Inspection marked completed locally. Save the private review JSON.');
   setError('');
  }catch(cause){setError(displayError(cause));}
 }
 function exportReview(){
  if(!packet)return;
  download(`noticebridge-${packet.reviewer_slot}-${packet.completed?'completed':'draft'}.json`,packet);
 }
 function showEvidence(row:QuoteEvidence,caseId:string){
  if(!pdfs[row.role])return;
  setOpenSource({evidence:row,caseId});
 }
 const checked=packet?completedCount(packet):0;
 const bothVerified=Boolean(pdfs.original&&pdfs.revised);
 const caseItem=packet?.cases[selected];
 const answer=packet?.answers[selected];
 return <div className="inspect-shell">
  <header><strong>NoticeBridge AI</strong><span>Blinded source inspection</span>
   <a href="/">Comparison workspace</a></header>
  <main><section className="inspect-hero">
   <p className="inspect-overline">Independent human review · Offline workflow</p>
   <h1>Inspect the source, not the model’s prediction</h1>
   <p>This reviewer screen deliberately omits machine findings, risk scores,
    comparison history and the coordinator’s private mapping. Inspect each
    original PDF quotation and make your own determination.</p>
  </section>
  <aside className="inspect-warning" role="note"><strong>Private materials.</strong>
   Reviewer packets include verbatim passages from uploaded PDFs. Do not
   publish these files without permission. Page and SHA-256 checks establish
   internal consistency, not a source organization’s authority or reviewer identity.</aside>
  <section className="inspect-panel" aria-labelledby="inspect-import-heading">
   <h2 id="inspect-import-heading">Import a blinded review packet</h2>
   <label className="inspect-upload"><span>Reviewer packet JSON</span>
    <input type="file" accept=".json,application/json" aria-label="Reviewer packet JSON"
     onChange={(event:ChangeEvent<HTMLInputElement>)=>{
      const source=event.currentTarget.files?.[0];if(source)void load(source);
     }}/>
   </label>
   {busy&&<p role="status">Verifying local file integrity…</p>}
   {error&&<p className="inspect-error" role="alert">{error}</p>}
  </section>
  {packet&&<>
   <section className="inspect-panel" aria-labelledby="inspect-checkpoint-heading">
    <div className="inspect-title"><h2 id="inspect-checkpoint-heading" ref={heading} tabIndex={-1}>
     Reviewer slot: {packet.reviewer_slot}</h2>
     <p>Cases {checked}/{packet.case_count} fully inspected ·
      {' '}{packet.completed?'Locally complete':'Review incomplete'}</p></div>
    <p>Before making decisions, select the exact source PDFs. Both documents must
     match the packet’s fingerprints and page counts.</p>
    <div className="inspect-pdf-files">
     {(['original','revised'] as const).map(role=><label key={role}>
      <strong>{role==='original'?'Original notice PDF':'Updated notice PDF'}</strong>
      <small>Expected SHA-256 {packet.source_fingerprints[role].slice(0,14)}…
       {' '}· {packet.page_counts[role]} pages</small>
      <input type="file" accept=".pdf,application/pdf" aria-label={`${role} source PDF`}
       onChange={e=>{const file=e.currentTarget.files?.[0];if(file)void verifyPdf(role,file);}}/>
      <span>{pdfs[role]?'Verified matching PDF in browser memory':'Not yet verified'}</span>
     </label>)}
    </div>
    <p className="inspect-state" role="status">{notice}</p>
    <div className="inspect-export">
     <button type="button" onClick={exportReview}>Save private {packet.completed?'completed review':'draft'} JSON</button>
     <button type="button" disabled={!bothVerified||checked!==packet.case_count||packet.completed}
      onClick={complete}>Mark independent inspection complete</button>
     <button type="button" onClick={()=>download(`noticebridge-${packet.reviewer_slot}-summary.json`,
      summary(packet))}>Export quote-free status summary</button>
    </div>
   </section>
   <section className="inspect-panel" aria-labelledby="inspect-cases-heading">
    <h2 id="inspect-cases-heading">Source quotations and independent judgments</h2>
    <div className="inspect-layout">
     <nav aria-label="Inspection cases" className="inspect-case-list">
      <ol>{packet.cases.map((row,index)=><li key={row.case_id}>
       <button type="button" className={selected===index?'selected':''}
        aria-current={selected===index?'step':undefined}
        onClick={()=>{setSelected(index);setOpenSource(null);}}>
        Case {index+1} {packet.answers[index].source_visually_inspected?'✓':''}
       </button></li>)}</ol>
     </nav>
     {caseItem&&answer&&<article className="inspect-case">
      <p className="inspect-case-meta">Case {selected+1} of {packet.case_count}</p>
      <h3>{caseItem.question}</h3>
      <p>The quotation is an extracted candidate. Read the actual PDF page
       before assessing its presence or meaning.</p>
      <ol className="inspect-quotes">{caseItem.source_references.map((ref,index)=><li
       key={`${ref.role}-${ref.page}-${index}`}>
       <div><strong>{ref.role==='original'?'Original':'Updated'} PDF · page {ref.page}</strong>
        {ref.extraction==='ocr'&&<span className="inspect-ocr">Machine OCR — check text</span>}
       </div>
       <blockquote>{ref.quote}</blockquote>
       <button type="button" disabled={!pdfs[ref.role]}
        onClick={()=>showEvidence(ref,caseItem.case_id)}>Open verified PDF page</button>
      </li>)}</ol>
      <AnswerForm index={selected} answer={answer} sourceReady={bothVerified}
       onChange={patch=>changeAnswer(selected,patch)}/>
      <div className="inspect-case-nav">
       <button type="button" disabled={selected===0}
        onClick={()=>{setSelected(i=>i-1);setOpenSource(null);}}>Previous case</button>
       <button type="button" disabled={selected>=packet.case_count-1}
        onClick={()=>{setSelected(i=>i+1);setOpenSource(null);}}>Next case</button>
      </div>
     </article>}
    </div>
   </section>
   {openSource&&pdfs[openSource.evidence.role]&&<section className="inspect-panel inspect-preview"
    aria-labelledby="inspect-preview-heading">
    <div className="inspect-title"><h2 id="inspect-preview-heading" ref={pdfHeading}
      tabIndex={-1}>Verified source page preview</h2>
     <button type="button" onClick={()=>setOpenSource(null)}>Close source preview</button>
    </div>
    <p>Source quotation from case {openSource.caseId.slice(0,22)}… ·
     {' '}{openSource.evidence.role} page {openSource.evidence.page}.</p>
    <Suspense fallback={<p role="status">Preparing local PDF page viewer…</p>}>
     <Preview file={pdfs[openSource.evidence.role]!.file}
      pageNumber={openSource.evidence.page}
      evidence={previewEvidence(openSource.evidence,pdfs[openSource.evidence.role]!.file)}/>
    </Suspense>
    <blockquote>{openSource.evidence.quote}</blockquote>
   </section>}
  </>}
  </main>
  <footer>Local independent review · No uploaded source material · No issuer authority claim</footer>
 </div>;
}
