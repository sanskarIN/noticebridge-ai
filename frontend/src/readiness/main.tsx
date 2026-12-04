import React from 'react';
import { createRoot } from 'react-dom/client';
import ReadinessApp from './ReadinessApp.tsx';

createRoot(document.getElementById('root')!).render(
  <React.StrictMode><ReadinessApp /></React.StrictMode>,
);
