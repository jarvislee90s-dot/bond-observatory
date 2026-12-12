import React from 'react';

export default function DeleteConfirmModal({open,codes,mode,start,end,onCancel,onConfirm,busy}){
  if(!open)return null;
  return <div className="modal-backdrop"><section className="modal" role="dialog" aria-modal="true" aria-label="确认删除本地数据"><h2>{mode==='bond'?'确认删除整只券':'确认清理指定日期段'}</h2><p>目标债券：<b className="mono">{codes.join('、')}</b></p>{mode==='bond'?<p className="error">将删除主表要素及全部关联估值、逐笔、日量价和历史存量，操作不可撤销。</p>:<p>仅删除 <b className="mono">{start}</b> 至 <b className="mono">{end}</b>（含两端）的子表数据，保留债券主表与区间外记录。</p>}<div className="row"><button className="btn" onClick={onCancel} disabled={busy}>取消</button><button className="btn danger" onClick={onConfirm} disabled={busy||mode==='date_range'&&(!start||!end||start>end)}>{busy?'处理中…':'确认删除'}</button></div></section></div>;
}
