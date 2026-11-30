import React from 'react';
import {initialTerm} from './terms.js';
import {remainingLabel} from './selection.js';
import {Mark} from './Plots.jsx';
export function Basket({members,hidden,colors,onToggle,onManage}) {
  return <details className="bo-basket" open>
    <summary>比较篮 · {members.length} 项</summary>
    <div className="bo-basket-body">
      <button type="button" onClick={onManage}>管理比较篮</button>
      {members.map(item=><label key={item.id}>
        <input type="checkbox" checked={!hidden.has(item.id)} onChange={()=>onToggle(item.id)}/>
        <span style={{color:colors.get(item.id)}}>●</span> {item.name}
      </label>)}
      {!members.length&&<span>请加入债券或基准曲线。</span>}
    </div>
  </details>;
}
export function Legend({colorMode,onColorMode,onHoverBond,onFocusBond,groups,colors,dashes,date,series,activeGroup,onHoverGroup,onToggleGroup,shapes,mode,onMode,definitions,onDefinitions,issuers,controls}) {
  const update=(id,patch)=>onDefinitions(definitions.map(g=>g.id===id?{...g,...patch}:g));
  const basesOf=item=>{
    if(item.kind==='curve') return [];
    const bases=[];
    for(const s of series) if(s.id===item.id&&(s.points.length||s.lines.length||s.boxes.length))
      for(const p of s.daily||[]) if(p.yieldBasis&&!bases.includes(p.yieldBasis)) bases.push(p.yieldBasis);
    return bases;
  };
  return <div className="bo-legend-area">
    <div className="bo-legend-controls"><label>图例分组 <select value={mode} onChange={e=>onMode(e.target.value)}><option value="issuer">按主体卡片</option><option value="bond">按债券分组</option></select></label>
      <label>行情配色 <select value={colorMode} onChange={e=>onColorMode(e.target.value)}><option value="bond">按债券配色</option><option value="issuer">按发行人配色</option></select></label>
      {controls}
      {mode==='bond'&&<button type="button" onClick={()=>onDefinitions([...definitions,{id:'group-'+Date.now()+'-'+Math.random().toString(36).slice(2),name:'新分组'}])}>添加分组</button>}</div>
    {mode==='bond'&&definitions.map(g=><details key={g.id} className="bo-legend-editor"><summary><strong>{g.name||'未命名'}</strong>
      <small>{[g.venue,g.issueMethod,g.tenorDirection&&g.tenorYears!==''&&g.tenorYears!=null&&
        (g.tenorDirection==='lt'?'< ':'≥ ')+g.tenorYears+' 年',g.issuer].filter(Boolean).join(' · ')||'全部债券'}</small></summary>
      <div className="bo-legend-editor-fields">
      <label>名称<input value={g.name||''} onChange={e=>update(g.id,{name:e.target.value})}/></label>
      <label>发行场所<select value={g.venue||''} onChange={e=>update(g.id,{venue:e.target.value})}><option value="">全部</option><option>银行间</option><option>交易所</option></select></label>
      <label>发行方式<select value={g.issueMethod||''} onChange={e=>update(g.id,{issueMethod:e.target.value})}><option value="">全部</option><option>公募</option><option>私募</option></select></label>
      <label>剩余期限<select value={g.tenorDirection||''} onChange={e=>update(g.id,{tenorDirection:e.target.value})}><option value="">全部</option><option value="lt">小于</option><option value="gte">及以上</option></select></label>
      {g.tenorDirection&&<label>年<input type="number" min="0" step="1" value={g.tenorYears??''} onChange={e=>update(g.id,{tenorYears:e.target.value})}/></label>}
      <label>发行人名称<select value={g.issuer||''} onChange={e=>update(g.id,{issuer:e.target.value})}><option value="">全部</option>{issuers.map(issuer=><option key={issuer} value={issuer}>{issuer}</option>)}</select></label>
      <button type="button" onClick={()=>onDefinitions(definitions.filter(item=>item.id!==g.id))}>删除分组</button></div>
    </details>)}
    <div className="bo-legend">{groups.map(group=>{
      const {id,name,items}=group, dimmed=activeGroup&&activeGroup!==id;
      return <section key={id} className={dimmed?'bo-dim':undefined} onPointerEnter={()=>onHoverGroup(id)} onPointerLeave={()=>onHoverGroup(null)}>
        <strong className="bo-legend-heading" role="button" tabIndex={0} aria-label={'高亮'+name} onClick={()=>onToggleGroup(id)} onKeyDown={event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();onToggleGroup(id)}}}>{colorMode==='issuer'&&mode==='issuer'&&items[0]?.issuer&&<span aria-hidden="true" style={{color:colors.get(items[0].id)}}>● </span>}{name}</strong>
        {!items.length&&<small>无匹配债券</small>}
        {items.map(item=>{const issuer=item.issuer||'基准曲线',shape=shapes?.get(colorMode==='issuer'?item.id:issuer)??0;return <div key={item.id} data-legend-id={item.id} tabIndex={0} onPointerEnter={()=>onHoverBond(item.id)} onPointerLeave={()=>onHoverBond(null)} onFocus={()=>onFocusBond(item.id)} onBlur={()=>onFocusBond(null)}><svg width="30" height="14" aria-hidden="true"><path d="M1 7H29" stroke={colors.get(item.id)} strokeWidth="2" strokeDasharray={dashes.get(issuer)} fill="none"/><Mark cx={19} cy={7} shape={shape} size={2.8} color={colors.get(item.id)}/></svg>
          <span>{item.name} <small>{item.code}</small> <small>{item.kind==='curve'?`${item.tenor}Y`:`${item.interestStart||item.issueDate||'待核'} 起息 · 发行期限 ${initialTerm(item)} · ${remainingLabel(item,date)}`}</small> {item.kind!=='curve'&&<small data-legend-basis>{basesOf(item).join(' · ')||'口径待核'}</small>} {!series.some(s=>s.id===item.id&&(s.points.length||s.lines.length||s.boxes.length))&&<small>当前无图值</small>}{item.cashflowFlag&&<small className="bo-cashflow">{item.cashflowFlag}</small>}</span></div>})}
      </section>;
    })}</div>
  </div>;
}
