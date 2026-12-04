import { createRoot } from 'react-dom/client';
import RevisionChainApp from './RevisionChainApp.tsx';

const mount = document.getElementById('root');
if (!mount) throw new Error('Revision explorer mount element is missing');
createRoot(mount).render(<RevisionChainApp />);
