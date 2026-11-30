import React from 'react';
import { createRoot } from 'react-dom/client';
import RoundApp from './RoundApp.tsx';

const root = document.getElementById('root');
if (root) createRoot(root).render(<React.StrictMode><RoundApp /></React.StrictMode>);
