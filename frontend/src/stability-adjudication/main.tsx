import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';
import AdjudicationApp from './AdjudicationApp.tsx';

const root=document.getElementById('root');
if(!root)throw new Error('Third-review workbench root is missing');
createRoot(root).render(<StrictMode><AdjudicationApp/></StrictMode>);
