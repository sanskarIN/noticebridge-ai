import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import IntelligenceApp from './IntelligenceApp';

const root = document.getElementById('root');
if (root === null) throw new Error('Missing application root');

createRoot(root).render(
  <StrictMode>
    <IntelligenceApp />
  </StrictMode>,
);
