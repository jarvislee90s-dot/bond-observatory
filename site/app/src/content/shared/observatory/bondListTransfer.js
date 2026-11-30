export const normalizeName=s=>s.trim().replaceAll('（','(').replaceAll('）',')');
export function parseNames(text) {
 if(text.includes('\ufffd')||/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(text))throw new Error('文本包含乱码或非法控制字符');
 const names=[]; for(const [i,line] of text.replace(/^\ufeff/,'').split(/\r?\n/).entries()) {const s=normalizeName(line);if(!s)continue;if(/[,，、;；\t\r]/.test(s))throw new Error(`第 ${i+1} 行包含多个字段`);if(!names.includes(s))names.push(s)}
 if(!names.length)throw new Error('清单为空');return names;
}
export function matchNames(names,catalog) {return names.map(name=>({name,items:catalog.filter(x=>x.kind!=='curve'&&normalizeName(x.name||'')===name)}))}
export function validFilename(name) {const m=/^简称清单-(\d{2})(\d{2})(\d{2})\.txt$/.exec(name);if(!m)return false;const y=2000+Number(m[1]),month=Number(m[2]),day=Number(m[3]),d=new Date(y,month-1,day);return d.getFullYear()===y&&d.getMonth()===month-1&&d.getDate()===day}
export function exportNames(items) {const d=new Date(), pad=n=>String(n).padStart(2,'0'),name=`简称清单-${pad(d.getFullYear()%100)}${pad(d.getMonth()+1)}${pad(d.getDate())}.txt`;const url=URL.createObjectURL(new Blob([items.filter(x=>x.kind!=='curve').map(x=>x.name).join('\n')],{type:'text/plain;charset=utf-8'}));const a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000)}
