import {createRoot} from 'react-dom/client';
import HandoffApp from './HandoffApp.tsx';
const root=document.getElementById('root');
if(!root)throw new Error('Private review handoff root not found');
createRoot(root).render(<HandoffApp/>);
