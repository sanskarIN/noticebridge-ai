import {createRoot} from 'react-dom/client';
import CorrectionsApp from './CorrectionsApp.tsx';
const root=document.getElementById('root');
if(!root)throw new Error('Source correction workspace root unavailable');
createRoot(root).render(<CorrectionsApp/>);
