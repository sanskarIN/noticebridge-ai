import React from 'react';
import {createRoot} from 'react-dom/client';
import ChatAuditApp from './ChatAuditApp';
const root=document.getElementById('root');
if(!root)throw new Error('Chat citation audit mount was not found');
createRoot(root).render(<React.StrictMode><ChatAuditApp/></React.StrictMode>);
