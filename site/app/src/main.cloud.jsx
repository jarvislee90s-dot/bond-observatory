import React from 'react';
import {createRoot} from 'react-dom/client';
import CloudShell from './shell/CloudShell.jsx';
import {cloudPlaceholderAdapter} from './adapters/cloudPlaceholderAdapter.js';
import {ThemeProvider} from './styles/ThemeProvider.jsx';
import './styles/themes.css';
import './styles/app.css';

createRoot(document.getElementById('root')).render(<React.StrictMode><ThemeProvider><CloudShell adapter={cloudPlaceholderAdapter}/></ThemeProvider></React.StrictMode>);
