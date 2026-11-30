const collator=new Intl.Collator('zh-CN-u-co-pinyin');
export const compareChinese=(a,b)=>collator.compare(a||'',b||'') || String(a||'').localeCompare(String(b||''),'en');
const compareText=(a,b)=>String(a||'').localeCompare(String(b||''),'en');
export function sortPickerItems(items) {
 return [...items].sort((a,b)=>{
  const ac=a.kind==='curve',bc=b.kind==='curve';
  if(ac!==bc) return ac?1:-1;
  if(ac) return compareChinese(a.family,b.family) || ((Number(a.tenor)||0)-(Number(b.tenor)||0)) || compareText(a.id,b.id);
  return compareChinese(a.issuer,b.issuer) || (!a.interestStart!==!b.interestStart ? (a.interestStart?-1:1) : compareText(a.interestStart,b.interestStart)) || compareText(a.code,b.code) || compareText(a.id,b.id);
 });
}
