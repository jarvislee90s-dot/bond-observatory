import React from 'react';
import BondPicker from './BondPicker.jsx';
import {boundsFor,PREVIEW_IDS} from './workspaceState.js';
import {ObservationRange} from './ObservationRange.jsx';

export function PublicConfig({active=true,adapter,shared,onMembers,onToggle,onRange,onReset}) {
  const bounds=boundsFor(adapter);
  const sample=(ids,start,end)=>{onMembers(ids);onRange(start,end)};
  const members=shared.ids.map(id=>adapter.catalog.find(item=>item.id===id)).filter(Boolean);
  return <section className="bo-config" aria-label="公共配置">
    <section className="bo-block">
      <h3>选券筛选</h3>
      <BondPicker embedded catalog={adapter.catalog} members={shared.ids} onChange={onMembers} adapter={adapter} active={active} range={shared} bounds={bounds}/>
    </section>
    <section className="bo-block">
      <h3>比较篮成员 · {members.length}</h3>
      <div className="bo-members">
        {members.map(item=><label key={item.id} data-member-id={item.id}>
          <input type="checkbox" checked={!shared.hidden.has(item.id)} onChange={()=>onToggle(item.id)}/>
          <span>{item.name} <small>{item.code}</small></span>
          <small className="bo-meta">行情显隐：勾选参与行情比较</small>
        </label>)}
        {!members.length&&<p>比较篮为空，请在上方选券筛选中移入债券。</p>}
      </div>
      <p className="bo-small">取消勾选仅在行情比较页隐藏该券；筹码分布的可选范围不受显隐影响。</p>
    </section>
    <section className="bo-block">
      <h3>公共默认观察期</h3>
      <p className="bo-small">在各图可单独调整日期。输入 YYYY-MM-DD 或 YYYYMMDD，按回车或「应用日期」。</p>
      <ObservationRange label="公共观察期" value={shared} bounds={bounds} onChange={value=>onRange(value.start,value.end)}
        onReset={adapter.preview?undefined:onReset}>
        {adapter.preview&&<>
          <button type="button" onClick={()=>sample(['092280083.IB'],'2026-10-26','2026-10-30')}>银行逐笔样本</button>
          <button type="button" onClick={()=>sample(PREVIEW_IDS,'2020-11-02','2020-11-13')}>紫光与恒丰样本</button>
          <small>预览使用已审数据，量能覆盖三个样本的指定区间。</small>
        </>}
      </ObservationRange>
      <p>已应用范围：<span>{shared.start}</span> 至 <span>{shared.end}</span>（含两端）。</p>
    </section>
  </section>;
}

export {ChipsPanel} from './ChipsPanel.jsx';
