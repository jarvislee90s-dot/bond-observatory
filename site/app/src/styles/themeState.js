export const THEMES=['claude-paper','codex-crisp'];
export const DEFAULT_THEME='claude-paper';
export function normalizeTheme(value){return THEMES.includes(value)?value:DEFAULT_THEME;}
export function applyTheme(value,{documentElement=globalThis.document?.documentElement,storage=globalThis.localStorage}={}){
  const theme=normalizeTheme(value);
  if(documentElement)documentElement.dataset.theme=theme;
  try{storage?.setItem('bo_theme',theme)}catch{}
  return theme;
}
export function readTheme(storage=globalThis.localStorage){try{return normalizeTheme(storage?.getItem('bo_theme'))}catch{return DEFAULT_THEME}}
