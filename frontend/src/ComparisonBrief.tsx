import type { DocumentRole, Report } from './comparison';
import './comparisonBrief.css';

const SOURCES = [
  { role: 'original', title: 'Original notice', step: '01' },
  { role: 'revised', title: 'Updated notice', step: '02' },
] as const;

export default function ComparisonBrief({ report, source, textSearchAvailable }: {
  report: Report;
  source: 'live_upload' | 'live_demo' | 'showcase';
  textSearchAvailable: boolean;
}) {
  const byRole = new Map(report.documents.map(document => [document.id, document]));
  const coverageLabel = {
    all_pages_have_text: 'Text on every page',
    partial: 'Partial text coverage',
    inconclusive: 'Insufficient text',
  }[report.text_coverage];

  const sourceLabel: Record<typeof source, string> = {
    live_upload: 'Your uploaded PDFs',
    live_demo: 'Live fictional example',
    showcase: 'Saved fictional example',
  };

  function sourceCard(role: DocumentRole, title: string, step: string) {
    const document = byRole.get(role);
    const unchecked = document?.pages_with_unchecked_images?.length ?? 0;
    return <li key={role} className="comparison-brief__source">
      <span aria-hidden="true" className="comparison-brief__number">{step}</span>
      <div>
        <p className="comparison-brief__label">{title}</p>
        <p className="comparison-brief__filename">{document?.filename ?? 'Source not available'}</p>
        {document && <p className="comparison-brief__detail">
          {document.pages_with_text} of {document.page_count} pages yielded text
          {unchecked > 0 && <> · {unchecked} with images to check</>}
        </p>}
      </div>
    </li>;
  }

  return <section className="comparison-brief" aria-labelledby="comparison-brief-heading">
    <div className="comparison-brief__heading">
      <div>
        <p className="comparison-brief__eyebrow">{sourceLabel[source]}</p>
        <h3 id="comparison-brief-heading">Sources at a glance</h3>
      </div>
      <span className="comparison-brief__coverage"
        data-partial={report.text_coverage !== 'all_pages_have_text'}>
        {coverageLabel}
      </span>
    </div>
    <ol className="comparison-brief__sources" aria-label="Original and updated PDF sources">
      {SOURCES.map(({ role, title, step }) => sourceCard(role, title, step))}
    </ol>
    <p className="comparison-brief__note">
      Readable text does not mean we captured everything or verified the source. Changing the order changes
      the direction of the comparison, not which notice is official.
    </p>
    <nav className="comparison-brief__actions" aria-label="Choose what to review">
      {report.findings.length > 0 && <a href="#review-heading">
        <strong>Review changes</strong><span>See findings and highlighted source pages</span>
      </a>}
      <a href="#chat-heading">
        <strong>Ask about changes</strong><span>Answers use this comparison report</span>
      </a>
      {textSearchAvailable && <a href="#fulltext-qa-heading">
        <strong>Search inside the PDFs</strong><span>Find printed text, including unchanged passages</span>
      </a>}
      <a href="#review-source-coverage">
        <strong>Check pages that may need review</strong><span>See pages that may need manual review</span>
      </a>
    </nav>
  </section>;
}
