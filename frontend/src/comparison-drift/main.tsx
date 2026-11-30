import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import DriftApp from './DriftApp.tsx';

const container = document.getElementById('root');
if (!container) throw new Error('Comparison drift application root is missing');
createRoot(container).render(<StrictMode><DriftApp /></StrictMode>);
