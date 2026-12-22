import type { MouseEvent, ReactNode } from 'react';
import { navigateDesktopWorkspace, type DesktopWorkspace } from './desktopWorkspaceRouting';

type Props = {
  showcase: boolean;
  active?: 'chat' | 'compare';
  keepWorkspace?: boolean;
  sameTabOnly?: boolean;
  reportReady: boolean;
  hasFindings: boolean;
  inert: boolean;
  appearance: ReactNode;
};

export default function WorkspaceNavigation({ showcase, active = 'compare', keepWorkspace = false, sameTabOnly = false, reportReady, hasFindings, inert, appearance }: Props) {
  // The packaged desktop service binds the running browser tab to its session.
  // Do not copy launch credentials to a new tab just to retain a local draft.
  const newTab = keepWorkspace && !sameTabOnly ? '_blank' : undefined;
  const tabLabel = newTab ? ' (opens in a new tab)' : '';
  const switchDesktop = (event: MouseEvent<HTMLAnchorElement>, target: DesktopWorkspace) => {
    if (!sameTabOnly || event.button !== 0 || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (keepWorkspace && !window.confirm(active === 'chat'
      ? 'Switch workspaces and close this document chat? Its questions and attachment are not saved.'
      : 'Switch workspaces and close the open comparison?')) {
      event.preventDefault();
      return;
    }
    navigateDesktopWorkspace(event, target);
  };
  return <header className="topbar workspace-rail" inert={inert}>
    <div className="brand">
      <span className="brand-mark" aria-hidden="true">N<span>↗</span></span>
      <span>NoticeBridge <b>AI</b></span>
    </div>
    <nav className="top-links" aria-label="Primary navigation">
      {!showcase && <a href={active === 'chat' ? '#document-chat-title' : '?view=chat'}
        aria-current={active === 'chat' ? 'page' : undefined} target={active === 'chat' ? undefined : newTab}
        rel={active !== 'chat' && newTab ? 'noopener' : undefined}
        onClick={active === 'compare' ? event => switchDesktop(event, 'chat') : undefined}>
        Document chat{active !== 'chat' && tabLabel}
      </a>}
      {!showcase && <a href={active === 'compare' ? '#upload-notices' : '?view=compare'}
        aria-current={active === 'compare' ? 'page' : undefined} target={active === 'chat' ? newTab : undefined}
        rel={active === 'chat' && newTab ? 'noopener' : undefined}
        onClick={active === 'chat' ? event => switchDesktop(event, 'compare') : undefined}>
        Compare PDFs{active === 'chat' && tabLabel}
      </a>}
      {showcase && <a href="#try-example" aria-current="page">Fictional demo</a>}
      <a href="?view=batch" target={active === 'chat' ? newTab : undefined}
        rel={active === 'chat' && newTab ? 'noopener' : undefined}
        onClick={event => switchDesktop(event, 'batch')}>Batch review{active === 'chat' && tabLabel}</a>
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
