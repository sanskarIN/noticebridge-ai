/** Blinded reviewer handoff workbench. Entirely offline and source-bound.
 * No coordinator-only machine predictions are loaded, stored or displayed.
 */
import {useEffect,useRef,useState, type ChangeEvent} from 'react';
import {handoffSummary, loadHandoff, type HandoffSession} from './browser.ts';
import './handoff.css';

function download(file:File):void {
  const url=URL.createObjectURL(file);
  try {
    const a=document.createElement('a'); a.href=url; a.download=file.name; a.click();
  } finally {window.setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
function countsDownload(session:HandoffSession):void {
  const file=new File([JSON.stringify(handoffSummary(session),null,2)+'\n'],
    'noticebridge-handoff-verification.json',{type:'application/json'});
  download(file);
}
function hashLabel(value:string):string {
  return `${value.slice(0,15)}…${value.slice(-12)}`;
}
function ErrorNotice({message}:{message:string}){
  return <p role="alert" className="handoff-error">{message}</p>;
}
function LocalSource({session}:{session:HandoffSession}) {
  const sourceFiles=[
    {name:'Original notice PDF',role:'original' as const,file:session.original},
    {name:'Updated notice PDF',role:'revised' as const,file:session.revised},
  ];
  const [acknowledged,setAcknowledged]=useState(false);
  return <section className="handoff-verified" aria-labelledby="handoff-verified-heading">
    <h2 id="handoff-verified-heading">Source-bundle integrity checks completed</h2>
    <p role="status">This archive contains exactly the expected blinded review packet and
      two PDF files. The bytes match their recorded SHA-256 fingerprints.
      This does <strong>not</strong> mean a document was published by an official issuer,
      that the reviewers are independent, or that the text is accurate.</p>
    <dl className="handoff-summary">
      <div><dt>Handoff SHA-256</dt><dd><code>{session.handoffSha256}</code></dd></div>
      <div><dt>Blinded packet SHA-256</dt><dd><code>{session.packetSha256}</code></dd></div>
      <div><dt>Review cases</dt><dd>{session.packet.cases.length}</dd></div>
      <div><dt>Original PDF</dt><dd>{session.original.size.toLocaleString()} bytes</dd></div>
      <div><dt>Revised PDF</dt><dd>{session.revised.size.toLocaleString()} bytes</dd></div>
    </dl>
    <h3>Verify the exact source documents</h3>
    <div className="handoff-source-grid">
      {sourceFiles.map(item=><section className="handoff-source" key={item.role}>
        <h4>{item.name}</h4>
        <p>Expected SHA-256</p>
        <code title={session.packet.source_fingerprints[item.role]}>
          {hashLabel(session.packet.source_fingerprints[item.role])}</code>
        <p>{session.packet.source_roles[item.role].page_count} page(s) expected from the packet.
          Open the extracted PDF and independently verify its page count and text.</p>
        <button type="button" onClick={()=>download(item.file)}>Save exact {item.role} PDF</button>
      </section>)}
    </div>
    <div className="handoff-next">
      <h3>Continue independent review</h3>
      <p>The packet contains the source quotations and questions, but not engine
        conclusions. To review, import the blinded packet and these two PDFs into
        the separate independent-review workbench. That screen performs additional
        page-count checks with PDF.js; this ZIP inspector does not parse PDF pages.</p>
      <label className="handoff-ack"><input type="checkbox" checked={acknowledged}
        onChange={e=>setAcknowledged(e.target.checked)}/>
        I understand that matching hashes alone do not verify the issuer or its claims.
      </label>
      <div className="handoff-actions">
        <button type="button" disabled={!acknowledged}
          onClick={()=>download(session.packetFile)}>Save blinded review packet</button>
        <a href="./independent-review.html" target="_blank" rel="noopener noreferrer">
          Open independent source-review workbench</a>
        <button type="button" onClick={()=>countsDownload(session)}>
          Export quote-free fingerprint summary</button>
      </div>
    </div>
    <h3>Required verification boundaries</h3>
    <ul className="handoff-limits">
      <li>The PDFs are private source material. Confirm you have permission to distribute them.</li>
      <li>Compare source quotations with the displayed PDF page, not just the text layer.</li>
      <li>OCR transcription is uncertain until directly reviewed against the page.</li>
      <li>Reviewer identity and independence require external human verification.</li>
      <li>Neither a passed fingerprint check nor a completed reviewer form approves a release.</li>
    </ul>
  </section>;
}

export default function HandoffApp(){
  const [session,setSession]=useState<HandoffSession|null>(null);
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const [filename,setFilename]=useState('');
  const input=useRef<HTMLInputElement>(null);
  const heading=useRef<HTMLHeadingElement>(null);
  async function changed(event:ChangeEvent<HTMLInputElement>){
    const file=event.currentTarget.files?.[0];event.currentTarget.value='';
    if(!file)return;
    setSession(null);setBusy(true);setError('');setFilename('');
    try {
      const next=await loadHandoff(file);
      setSession(next);setFilename(file.name);
    }catch(cause){setError(cause instanceof Error?cause.message.slice(0,220):
      'The PDF handoff archive could not be verified');}
    finally{setBusy(false);}
  }
  useEffect(()=>{if(session)heading.current?.focus();},[session]);
  return <div className="handoff-shell">
    <header className="handoff-nav"><strong>NoticeBridge AI</strong>
      <span>Private independent PDF handoff</span></header>
    <main>
      <div className="handoff-hero">
        <p className="handoff-eyebrow">SOURCE-FIRST HUMAN REVIEW</p>
        <h1 ref={heading} tabIndex={-1}>Open a verified blinded PDF review handoff.</h1>
        <p>Import a locally created ZIP containing exactly one blinded evidence packet
          and two PDF documents. The archive is validated without cloud services,
          untrusted extra files, or machine predictions.</p>
      </div>
      <div className="handoff-caution" role="note">
        <strong>Blinding and privacy.</strong> This is for source reviewers, not
        the coordinator’s label mapping. Never send the private coordinator key
        or machine findings to an independent reviewer before the review is complete.
        File handling occurs locally in this browser. A ZIP is not proof of authenticity.
      </div>
      <section className="handoff-pick" aria-labelledby="handoff-select-heading">
        <h2 id="handoff-select-heading">Choose a local handoff archive</h2>
        <label>Blinded PDF handoff ZIP
          <input type="file" ref={input} accept=".zip,application/zip"
            disabled={busy} onChange={event=>void changed(event)}/>
        </label>
        <p>The supported archive is STORE-only with four fixed members:
          <code>manifest.json</code>, <code>packet.json</code>,
          <code>original.pdf</code> and <code>revised.pdf</code>.</p>
        {busy&&<p role="status">Verifying ZIP structure and source fingerprints…</p>}
        {error&&<ErrorNotice message={error}/>}
        {session&&<p role="status">Checked locally: {filename}</p>}
      </section>
      {session&&<LocalSource key={session.handoffSha256} session={session}/>}
      {!session&&!busy&&!error&&<p className="handoff-empty">No private archive loaded.
        The archive and the PDFs are not uploaded or saved in browser storage.</p>}
    </main>
    <footer>NoticeBridge AI · Evidence is not authority · Independent human verification required</footer>
  </div>;
}
