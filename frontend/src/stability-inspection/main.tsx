import {StrictMode} from 'react';
import {createRoot} from 'react-dom/client';
import InspectionApp from './InspectionApp.tsx';

const root=document.getElementById('root');
if(!root)throw new Error('Inspection application root is missing');
createRoot(root).render(<StrictMode><InspectionApp/></StrictMode>);
