import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';
import StabilityApp from './StabilityApp.tsx';

const target=document.getElementById('root');
if(!target)throw new Error('Stability workbench root is missing');
createRoot(target).render(<StrictMode><StabilityApp/></StrictMode>);
