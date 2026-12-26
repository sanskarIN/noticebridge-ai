type Props = {
  pending: boolean;
  hasReport: boolean;
  error: string | null;
  onOpen: () => void;
  onCancel: () => void;
};

export default function ShowcaseOpening({ pending, hasReport, error, onOpen, onCancel }: Props) {
  if (hasReport) {
    return <section id="try-example" className="showcase-return" aria-label="Fictional example controls">
      <div><p className="showcase-kicker">01 / Comparison demo</p><h1>Fictional notice comparison</h1></div>
      <div className="showcase-entry-actions">
        <button type="button" className="showcase-open" disabled={pending} onClick={onOpen}>
          {pending ? 'Loading example…' : 'Reopen fictional notice'}
        </button>
        <a href="?view=batch">Inspect saved batch</a>
        {pending && <button type="button" className="showcase-cancel" onClick={onCancel}>Cancel example</button>}
      </div>
      {pending && <p role="status">Loading the fictional notices and evidence…</p>}
      {error && <p role="alert" className="error-banner">{error}</p>}
    </section>;
  }

  return <section id="try-example" className="showcase-opening" aria-labelledby="showcase-title">
    <div className="showcase-lead">
      <p className="showcase-kicker">01 / Comparison demo</p>
      <h1 id="showcase-title">Compare two versions of a notice.</h1>
      <p>See what changed, then check the exact words in the original and revised PDFs.</p>
      <div className="showcase-entry-actions">
        <button type="button" className="showcase-open" disabled={pending} onClick={onOpen}>
          {pending ? 'Loading example…' : 'Try a fictional notice'}
          <span aria-hidden="true">→</span>
        </button>
        <a href="?view=batch">Inspect saved batch</a>
        {pending && <button type="button" className="showcase-cancel" onClick={onCancel}>Cancel example</button>}
      </div>
      <p className="showcase-caption">A saved comparison of two fictional notices. No uploads or sign-in.</p>
      <ol className="showcase-route" aria-label="What you can do in the demo">
        <li><strong>01</strong> Find what changed</li>
        <li><strong>02</strong> Check both PDFs</li>
        <li><strong>03</strong> Ask or export</li>
      </ol>
      {pending && <p role="status">Loading the fictional notices and evidence…</p>}
      {error && <p role="alert" className="error-banner">{error}</p>}
    </div>
    <article className="showcase-record" aria-labelledby="sample-record">
      <div className="showcase-record-meta"><span>CASE 01</span><span>FICTIONAL EXAMPLE</span></div>
      <h2 id="sample-record">Application deadline</h2>
      <p className="showcase-delta">Moved 6 days earlier</p>
      <dl className="showcase-sources">
        <div><dt>Original notice</dt><dd><time dateTime="2026-12-19">19 December 2026</time></dd></div>
        <div><dt>Revised notice</dt><dd><time dateTime="2026-12-13">13 December 2026</time></dd></div>
      </dl>
      <p className="showcase-caption">Open the example to inspect both source passages.</p>
    </article>
  </section>;
}
