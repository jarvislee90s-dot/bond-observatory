import React,{useEffect,useRef} from 'react';

export default function DeleteConfirmModal({open,codes,mode,start,end,onCancel,onConfirm,busy,error}){
  const panel=useRef(null),cancel=useRef(null);
  // Opening moves focus into the dialog and closing returns it to the trigger, so the
  // keyboard never stays inside a dismissed overlay.
  useEffect(()=>{
    if(!open)return undefined;
    const previous=document.activeElement;
    cancel.current?.focus();
    const onKey=event=>{if(event.key==='Escape'&&!busy)onCancel?.()};
    document.addEventListener('keydown',onKey);
    return ()=>{document.removeEventListener('keydown',onKey);if(previous instanceof HTMLElement)previous.focus()};
  },[open,busy,onCancel]);
  if(!open)return null;
  return <div className="modal-backdrop" onClick={event=>{if(event.target===event.currentTarget&&!busy)onCancel?.()}}>
    <section className="modal" role="dialog" aria-modal="true" aria-labelledby="delete-title" ref={panel}>
      <h2 id="delete-title">{mode==='bond'?'确认删除整只券':'确认清理指定日期段'}</h2>
      <p>目标债券（<b className="num">{codes.length}</b> 只）：<b className="mono">{codes.join('、')}</b></p>
      {mode==='bond'?<p className="error">将删除主表要素及全部关联估值、逐笔、日量价和历史存量，操作不可撤销。</p>:<p>仅删除 <b className="mono">{start}</b> 至 <b className="mono">{end}</b>（含两端）的子表数据，保留债券主表与区间外记录。</p>}
      {error&&<p className="error" role="alert">{error}</p>}
      <div className="modal-actions">
        <button type="button" className="btn" onClick={onCancel} disabled={busy} ref={cancel}>取消</button>
        <button type="button" className="btn danger-solid" onClick={onConfirm} disabled={busy||mode==='date_range'&&(!start||!end||start>end)}>{busy?'处理中…':'确认删除'}</button>
      </div>
    </section>
  </div>;
}
