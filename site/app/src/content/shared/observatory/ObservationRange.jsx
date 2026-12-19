import React,{useEffect,useState} from 'react';
import {isValidRange,parseDateInput} from './workspaceState.js';
import {defaultRecentThreeMonthsWindow} from '../../../pages/import/dateRange.js';

export function ObservationRange({label,value,bounds,selectableBounds,onChange,onUseDefault,onReset,applyLabel='应用日期',children,draftOverride}) {
  const {start,end}=value;
  const [internal,setInternal]=useState({start,end});
  const draft=draftOverride?.value??internal;
  const setDraft=draftOverride?.onChange??setInternal;
  const [error,setError]=useState('');
  // Data bounds default the window; selectable bounds only widen validation so a NO_TRADE
  // window outside the DM valuation span (but inside the published calendar) stays inspectable.
  const selectable=selectableBounds?.first?selectableBounds:bounds;
  useEffect(()=>{
    setDraft({start,end});
    setError('');
  },[start,end]);

  function apply(next) {
    setDraft(next);
    setError('');
    onChange(next);
  }

  function submit(event) {
    event.preventDefault();
    const next={start:parseDateInput(draft.start),end:parseDateInput(draft.end)};
    if(!next.start||!next.end) {
      setError('请输入有效日期，格式为 YYYY-MM-DD 或 YYYYMMDD。');
    } else if(next.start>next.end) {
      setError('开始日期须早于或等于结束日期。');
    } else if(!isValidRange(next.start,next.end,selectable)) {
      setError(`可选日期为 ${selectable.first} 至 ${selectable.last}。`);
    } else {
      apply(next);
    }
  }

  return <form className="bo-observation-range" aria-label={label} onSubmit={submit}>
    <div className="bo-controls">
      {['start','end'].map(field=>{
        const name=field==='start'?'开始日期':'结束日期';
        return <label key={field}>{name}<input type="text" inputMode="numeric" size="10" maxLength="10"
          aria-label={`${label}${name}`} placeholder="YYYY-MM-DD" value={draft[field]}
          onChange={event=>{setDraft({...draft,[field]:event.target.value});setError('');}}/></label>;
      })}
      <button type="submit">{applyLabel}</button>
      <button type="button" onClick={()=>apply({start:bounds.first,end:bounds.last})}>全区间</button>
      {onUseDefault&&<button type="button" onClick={()=>{setDraft({start,end});setError('');onUseDefault();}}>用公共日期</button>}
      {onReset&&<button type="button" onClick={()=>{
        const resetRange=defaultRecentThreeMonthsWindow(bounds);
        setDraft(resetRange);
        setError('');
        onReset();
      }}>恢复初始对照</button>}
      {children}
    </div>
    {error&&<small role="alert">{error}</small>}
  </form>;
}
