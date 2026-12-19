import React from 'react';
import {createRoot} from 'react-dom/client';
import DesktopShell from './shell/DesktopShell.jsx';
import {localApiAdapter} from './adapters/localApiAdapter.js';
import {ThemeProvider} from './styles/ThemeProvider.jsx';
import './styles/themes.css';
import './styles/app.css';

createRoot(document.getElementById('root')).render(<React.StrictMode><ThemeProvider><DesktopShell adapter={localApiAdapter}/></ThemeProvider></React.StrictMode>);
