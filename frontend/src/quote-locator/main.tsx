import React from 'react';
import {createRoot} from 'react-dom/client';
import LocatorApp from './LocatorApp';
const container=document.getElementById('root');
if(!container)throw new Error('Source locator root is missing');
createRoot(container).render(<React.StrictMode><LocatorApp/></React.StrictMode>);
