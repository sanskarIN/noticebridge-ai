import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import IndependentReviewApp from './ReviewApp';

const element = document.getElementById('root');
if (!element) throw new Error('Independent review root was not found');
createRoot(element).render(<StrictMode><IndependentReviewApp /></StrictMode>);
