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
    <header className="showcase-lead">
      <p className="showcase-kicker">Your workspace · fictional demo</p>
      <h1 id="showcase-title">Compare two versions of a notice.</h1>
      <p>Open an example comparison to see what changed, check the source pages, or ask a question.</p>
    </header>
    <section className="showcase-pair" aria-labelledby="showcase-pair-heading">
      <h2 id="showcase-pair-heading">Sample documents</h2>
      <ul className="showcase-documents">
        <li><span aria-hidden="true" className="showcase-pdf-mark">PDF</span><div><strong>Original notice</strong><small>Earlier version</small></div></li>
        <li><span aria-hidden="true" className="showcase-pdf-mark">PDF</span><div><strong>Revised notice</strong><small>Updated version</small></div></li>
      </ul>
      <div className="showcase-entry-actions">
        <button type="button" className="showcase-open" disabled={pending} onClick={onOpen}>
          {pending ? 'Loading example.' : 'Try a fictional notice'}
          <span aria-hidden="true">→</span>
        </button>
        <a href="?view=batch">Inspect saved batch</a>
        {pending && <button type="button" className="showcase-cancel" onClick={onCancel}>Cancel example</button>}
      </div>
      <p className="showcase-caption">A saved comparison of two fictional notices. No uploads or sign-in.</p>
      {pending && <p role="status">Loading the fictional notices and evidence.</p>}
      {error && <p role="alert" className="error-banner">{error}</p>}
    </section>
    <article className="showcase-record" aria-labelledby="sample-record">
      <p className="showcase-record-meta">Preview of a change</p>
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
