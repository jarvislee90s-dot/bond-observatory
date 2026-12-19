import React,{useState} from 'react';
import BondPicker from './BondPicker.jsx';
import {ObservationRange} from './ObservationRange.jsx';

export function PublicConfig({active=true,adapter,meta,selectedMap,shared,onItems,onMembers,onToggle,onRange,onReset,dataRevision=0}){
  const bounds=meta.observationBounds?.first?meta.observationBounds:meta.calendarBounds;
  const members=shared.ids.map(id=>selectedMap.get(id)).filter(Boolean);
  const [curve,setCurve]=useState('');
  const curves=meta.curveItems||[];
  return <section className="bo-config" aria-label="公共配置">
    <section className="bo-block"><h3>选券筛选</h3><BondPicker embedded members={shared.ids} selectedMap={selectedMap} onItems={onItems} onChange={onMembers} adapter={adapter} active={active} range={shared} bounds={bounds} meta={meta} dataRevision={dataRevision}/></section>
    <section className="bo-block"><h3>比较篮成员 · {members.length}</h3><p className="sub">勾选表示参与行情比较；与左侧选券中心「已加入」栏是同一份名单的两种视图。</p><div className="bo-members">{members.map(item=><label key={item.id} data-member-id={item.id}><input type="checkbox" checked={!shared.hidden.has(item.id)} onChange={()=>onToggle(item.id)}/><span>{item.name} <small>{item.code||item.id}</small></span><small className="bo-meta">勾选参与行情比较</small></label>)}{!members.length&&<p>比较篮为空，请在上方选券筛选中移入债券。</p>}</div><div className="bo-controls"><label>添加基准曲线<select value={curve} onChange={event=>setCurve(event.target.value)}><option value="">请选择曲线与期限</option>{curves.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label><button type="button" className="btn" disabled={!curve||shared.ids.includes(curve)} onClick={()=>{onMembers([...shared.ids,curve]);setCurve('')}}>加入曲线</button></div></section>
    <section className="bo-block"><h3>公共默认观察期</h3><p className="bo-small">日期范围包含两端；行情与筹码可在各自视图调整窗口。</p><ObservationRange label="公共观察期" value={shared} bounds={bounds} onChange={value=>onRange(value.start,value.end)} onReset={onReset}/><p>已应用范围：<span className="mono">{shared.start||'—'}</span> 至 <span className="mono">{shared.end||'—'}</span></p></section>
  </section>;
}
export {ChipsPanel} from './ChipsPanel.jsx';
