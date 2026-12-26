import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import BatchReview from './BatchReview';
import './styles.css';
import './reviewWorkspace.css';

const view = new URLSearchParams(window.location.search).get('view');
const showcaseOnly = import.meta.env.MODE === 'showcase';
const DocumentChatWorkspace = React.lazy(() => import('./DocumentChatWorkspace'));

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    {view === 'batch' ? <BatchReview /> : showcaseOnly || view !== 'document-chat' ? <App /> :
      <React.Suspense fallback={<main role="status">Opening document chat…</main>}>
        <DocumentChatWorkspace />
      </React.Suspense>}
  </React.StrictMode>
);
