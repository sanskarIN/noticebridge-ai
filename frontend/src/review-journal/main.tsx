import { createRoot } from 'react-dom/client';
import JournalApp from './JournalApp.tsx';

const root = document.getElementById('root');
if (!root) throw new Error('Review history app mount point is missing');
createRoot(root).render(<JournalApp />);
