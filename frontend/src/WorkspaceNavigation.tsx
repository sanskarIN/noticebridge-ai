import type { ReactNode } from 'react';

type Props = {
  showcase: boolean;
  active?: 'chat' | 'compare';
  keepWorkspace?: boolean;
  compactNewTabs?: boolean;
  reportReady: boolean;
  hasFindings: boolean;
  inert: boolean;
  appearance: ReactNode;
};

export default function WorkspaceNavigation({ showcase, active = 'compare', keepWorkspace = false, compactNewTabs = false, reportReady, hasFindings, inert, appearance }: Props) {
  const newTab = keepWorkspace ? '_blank' : undefined;
  const tabLabel = !newTab ? null : compactNewTabs
    ? <><span className="document-chat-link-mark" aria-hidden="true">↗</span>
      <span className="document-chat-sr-only"> (opens in a new tab)</span></>
    : ' (opens in a new tab)';
  return <header className="topbar workspace-rail" inert={inert}>
    <div className="brand">
      <span className="brand-mark" aria-hidden="true">N<span>↗</span></span>
      <span>NoticeBridge <b>AI</b></span>
    </div>
    <nav className="top-links" aria-label="Primary navigation">
      {!showcase && <a href={active === 'chat' ? '#document-chat-title' : '?view=chat'}
        aria-current={active === 'chat' ? 'page' : undefined} target={active === 'chat' ? undefined : newTab}
        rel={active !== 'chat' && newTab ? 'noopener' : undefined}>
        Document chat{active !== 'chat' && tabLabel}
      </a>}
      {!showcase && <a href={active === 'compare' ? '#upload-notices' : '?view=compare'}
        aria-current={active === 'compare' ? 'page' : undefined} target={active === 'chat' ? newTab : undefined}
        rel={active === 'chat' && newTab ? 'noopener' : undefined}>
        Compare PDFs{active === 'chat' && tabLabel}
      </a>}
      {showcase && <a href="#try-example" aria-current="page">Fictional demo</a>}
      <a href="?view=batch" target={active === 'chat' ? newTab : undefined}
        rel={active === 'chat' && newTab ? 'noopener' : undefined}>Batch review{active === 'chat' && tabLabel}</a>
      {!showcase && active === 'compare' && <a href="#open-fictional-example">Fictional demo</a>}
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
      {showcase ? 'Saved fictional example · no uploads' : active === 'chat' ? 'Search one PDF on this device' : 'Compare original and revised PDFs'}
    </p>
  </header>;
}
