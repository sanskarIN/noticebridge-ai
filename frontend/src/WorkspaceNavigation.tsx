import type { ReactNode } from 'react';

type Props = {
  showcase: boolean;
  reportReady: boolean;
  hasFindings: boolean;
  inert: boolean;
  appearance: ReactNode;
};

export default function WorkspaceNavigation({ showcase, reportReady, hasFindings, inert, appearance }: Props) {
  return <header className="topbar workspace-rail" inert={inert}>
    <div className="brand">
      <span className="brand-mark" aria-hidden="true">N<span>↗</span></span>
      <span>NoticeBridge <b>AI</b></span>
    </div>
    <nav className="top-links" aria-label="Primary navigation">
      <a href={showcase ? '#try-example' : '#upload-notices'} aria-current="page">
        {showcase ? 'Fictional demo' : 'Compare PDFs'}
      </a>
      <a href="?view=batch">Batch review</a>
      {!showcase && <a href="#open-fictional-example">Fictional demo</a>}
      <a className="repo-link" href="https://github.com/sanskarIN/noticebridge-ai">View source code</a>
      {appearance}
    </nav>
    {reportReady && <nav className="rail-report-links" aria-label="Current comparison shortcuts">
      <p aria-hidden="true">Current comparison</p>
      <a href="#chat-heading">Ask a question</a>
      {hasFindings && <a href="#comparison-findings">Findings list</a>}
      <a href="#review-source-coverage">Check source coverage</a>
    </nav>}
    <p className="rail-mode">
      {showcase ? 'Saved fictional example · no uploads' : 'Compare original and revised PDFs'}
    </p>
  </header>;
}
