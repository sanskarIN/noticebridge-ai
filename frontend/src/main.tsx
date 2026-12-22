import React, { useSyncExternalStore } from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import BatchReview from './BatchReview';
import { DESKTOP_ONLY } from './desktopSession';
import './styles.css';
import './reviewWorkspace.css';

const showcaseOnly = import.meta.env.MODE === 'showcase';
const DocumentChatWorkspace = React.lazy(() => import('./DocumentChatWorkspace'));
const currentView = () => new URLSearchParams(window.location.search).get('view');

function subscribeToWorkspace(onChange: () => void): () => void {
  if (!DESKTOP_ONLY) return () => {};
  window.addEventListener('popstate', onChange);
  return () => window.removeEventListener('popstate', onChange);
}

function CurrentWorkspace() {
  const view = useSyncExternalStore(subscribeToWorkspace, currentView);
  if (view === 'batch') return <BatchReview />;
  if (showcaseOnly || view === 'compare') return <App />;
  return <React.Suspense fallback={<main role="status">Opening document chat.</main>}>
    <DocumentChatWorkspace sameTabOnly={DESKTOP_ONLY} />
  </React.Suspense>;
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode><CurrentWorkspace /></React.StrictMode>
);
