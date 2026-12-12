import React from 'react';
import DashboardContent from '../content/dashboard/DashboardContent.jsx';
import {cloudPlaceholderAdapter} from '../adapters/cloudPlaceholderAdapter.js';
import {ThemeToggle} from '../styles/ThemeProvider.jsx';

export default function CloudShell({adapter=cloudPlaceholderAdapter}){
  return <div className="app-shell" data-cloud-shell><main className="app-main"><header className="cloud-header"><div className="app-brand"><span className="brand-orb"/><span>Bond Observatory</span></div><ThemeToggle/></header><div className="page-head"><div><h1 className="serif">分析看板</h1><p>统一异步只读视图</p></div></div><DashboardContent adapter={adapter}/></main></div>;
}
