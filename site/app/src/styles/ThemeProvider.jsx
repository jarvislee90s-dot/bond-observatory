import React,{createContext,useContext,useMemo,useState} from 'react';
import {applyTheme,normalizeTheme,readTheme} from './themeState.js';

const ThemeContext=createContext({theme:'claude-paper',setTheme:()=>{},toggleTheme:()=>{}});
export function ThemeProvider({children}){
  const [theme,setThemeState]=useState(()=>readTheme());
  const setTheme=value=>setThemeState(previous=>applyTheme(normalizeTheme(value??previous)));
  const toggleTheme=()=>setThemeState(previous=>applyTheme(previous==='claude-paper'?'codex-crisp':'claude-paper'));
  const value=useMemo(()=>({theme,setTheme,toggleTheme}),[theme]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}
export function useTheme(){return useContext(ThemeContext)}
export function ThemeToggle(){const {theme,setTheme}=useTheme();return <div className="theme-toggle" role="group" aria-label="界面皮肤"><button type="button" aria-pressed={theme==='claude-paper'} onClick={()=>setTheme('claude-paper')}>暖陶纸质</button><button type="button" aria-pressed={theme==='codex-crisp'} onClick={()=>setTheme('codex-crisp')}>Codex 亮白</button></div>}
