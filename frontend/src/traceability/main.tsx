import { createRoot } from 'react-dom/client';
import TraceabilityApp from './TraceabilityApp.tsx';

const element = document.getElementById('root');
if (!element) throw new Error('Traceability workspace root is unavailable');
createRoot(element).render(<TraceabilityApp/>);
