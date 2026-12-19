import React,{useEffect,useMemo,useRef,useState} from 'react';
import {SECTION_LABELS,buildWorkspacePayload} from '../content/shared/observatory/workspacePreset.js';

const NAME_MAX=80;
const NOTE_MAX=1000;

export default function SaveWorkspaceModal({
  open,
  onClose,
  onSave,
  activeWorkspace=null,
  initialSnapshot=null,
  bondNameMap=null,
  currentRoute='',
  saving=false,
  error='',
}){
  const nameInputRef=useRef(null);
  const activeWorkspaceRef=useRef(activeWorkspace);
  activeWorkspaceRef.current=activeWorkspace;
  const [mode,setMode]=useState('create');
  const [name,setName]=useState('');
  const [note,setNote]=useState('');
  const [includeMarket,setIncludeMarket]=useState(true);
  const [includeChips,setIncludeChips]=useState(true);
  const [validationError,setValidationError]=useState('');

  useEffect(()=>{
    if(!open)return undefined;
    const ws=activeWorkspaceRef.current;
    const hasActive=Boolean(ws?.id);
    setMode(hasActive?'update':'create');
    setName(hasActive?(ws.name||''):'');
    setNote(hasActive?(ws.note||''):'');
    if(hasActive&&Array.isArray(ws.sections)){
      setIncludeMarket(ws.sections.includes('market'));
      setIncludeChips(ws.sections.includes('chips'));
    }else{
      setIncludeMarket(true);
      setIncludeChips(true);
    }
    setValidationError('');

    const previous=document.activeElement;
    const timer=setTimeout(()=>nameInputRef.current?.focus(),0);
    return ()=>{
      clearTimeout(timer);
      if(previous instanceof HTMLElement)previous.focus();
    };
  },[open,activeWorkspace?.id]);

  useEffect(()=>{
    if(!open)return undefined;
    const onKey=event=>{
      if(event.key==='Escape'&&!saving)onClose?.();
    };
    document.addEventListener('keydown',onKey);
    return ()=>document.removeEventListener('keydown',onKey);
  },[open,saving,onClose]);

  const sections=useMemo(()=>{
    const list=['config'];
    if(includeMarket)list.push('market');
    if(includeChips)list.push('chips');
    return list;
  },[includeMarket,includeChips]);

  const effectiveMode=activeWorkspace?.id?mode:'create';
  const effectiveLandingRoute=effectiveMode==='update'
    ?(activeWorkspace?.landingRoute||currentRoute)
    :(currentRoute||activeWorkspace?.landingRoute);

  const previewPayload=useMemo(()=>{
    const snapshot=initialSnapshot||{};
    return buildWorkspacePayload({
      name,
      note,
      sections,
      landingRoute:effectiveLandingRoute,
      config:snapshot.config||{},
      market:snapshot.market,
      chips:snapshot.chips,
      bondNameMap,
    });
  },[name,note,sections,effectiveLandingRoute,initialSnapshot,bondNameMap]);

  if(!open)return null;

  const {summary}=previewPayload;
  const dateRangeText=summary.dateRange?.start&&summary.dateRange?.end
    ?`${summary.dateRange.start} 至 ${summary.dateRange.end}`
    :'未设定';

  function handleSubmit(event){
    event.preventDefault();
    const trimmed=name.trim();
    if(!trimmed){
      setValidationError('请输入方案名称。');
      nameInputRef.current?.focus();
      return;
    }
    if(trimmed.length>NAME_MAX){
      setValidationError(`方案名称不能超过 ${NAME_MAX} 个字符。`);
      nameInputRef.current?.focus();
      return;
    }
    if(note.length>NOTE_MAX){
      setValidationError(`注释不能超过 ${NOTE_MAX} 个字符。`);
      return;
    }
    setValidationError('');
    onSave?.({mode:effectiveMode,payload:previewPayload});
  }

  return (
    <div
      className="modal-backdrop"
      onClick={event=>{if(event.target===event.currentTarget&&!saving)onClose?.();}}
    >
      <section
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="save-workspace-title"
        style={{maxWidth:540,width:'min(540px, 94vw)'}}
      >
        <div className="card-head" style={{marginBottom:12}}>
          <h2 id="save-workspace-title" style={{margin:0}}>保存看板快照</h2>
          <button type="button" className="btn small" onClick={onClose} disabled={saving}>关闭</button>
        </div>
        <form onSubmit={handleSubmit} style={{display:'grid',gap:12}}>
          {activeWorkspace?.id&&(
            <fieldset style={{border:'1px solid var(--border)',borderRadius:8,padding:'8px 12px',margin:0}}>
              <legend style={{fontSize:12,color:'var(--secondary)',padding:'0 4px'}}>保存方式</legend>
              <div style={{display:'flex',gap:16,flexWrap:'wrap'}}>
                <label style={{display:'inline-flex',alignItems:'center',gap:6,cursor:'pointer'}}>
                  <input
                    type="radio"
                    name="workspace-save-mode"
                    value="update"
                    checked={mode==='update'}
                    onChange={()=>setMode('update')}
                    disabled={saving}
                  />
                  <span>覆盖更新当前方案</span>
                </label>
                <label style={{display:'inline-flex',alignItems:'center',gap:6,cursor:'pointer'}}>
                  <input
                    type="radio"
                    name="workspace-save-mode"
                    value="create"
                    checked={mode==='create'}
                    onChange={()=>setMode('create')}
                    disabled={saving}
                  />
                  <span>另存为新方案</span>
                </label>
              </div>
            </fieldset>
          )}

          <label style={{display:'grid',gap:4}}>
            <span style={{fontSize:13,fontWeight:600}}>方案名称 <span style={{color:'var(--terracotta,#c2410c)'}}>*</span></span>
            <input
              ref={nameInputRef}
              type="text"
              value={name}
              maxLength={NAME_MAX}
              onChange={e=>{setName(e.target.value);if(validationError)setValidationError('');}}
              placeholder="例如：城投短久期利差对比"
              disabled={saving}
              style={{width:'100%',boxSizing:'border-box'}}
            />
          </label>

          <label style={{display:'grid',gap:4}}>
            <span style={{display:'flex',justifyContent:'space-between',alignItems:'center',fontSize:13,fontWeight:600}}>
              <span>注释（可选）</span>
              <small style={{fontWeight:400,color:'var(--secondary)',fontVariantNumeric:'tabular-nums'}}>{note.length}/{NOTE_MAX}</small>
            </span>
            <textarea
              rows={3}
              value={note}
              maxLength={NOTE_MAX}
              onChange={e=>{setNote(e.target.value);if(validationError)setValidationError('');}}
              placeholder="记录观察背景、筛选口径或结论备忘…"
              disabled={saving}
              style={{width:'100%',boxSizing:'border-box',resize:'vertical'}}
            />
          </label>

          <fieldset style={{border:'1px solid var(--border)',borderRadius:8,padding:'8px 12px',margin:0}}>
            <legend style={{fontSize:12,color:'var(--secondary)',padding:'0 4px'}}>包含子页</legend>
            <div style={{display:'flex',gap:16,flexWrap:'wrap'}}>
              <label style={{display:'inline-flex',alignItems:'center',gap:6,opacity:0.75}}>
                <input type="checkbox" checked disabled/>
                <span>{SECTION_LABELS.config}（必选）</span>
              </label>
              <label style={{display:'inline-flex',alignItems:'center',gap:6,cursor:'pointer'}}>
                <input
                  type="checkbox"
                  checked={includeMarket}
                  onChange={e=>setIncludeMarket(e.target.checked)}
                  disabled={saving}
                />
                <span>{SECTION_LABELS.market}</span>
              </label>
              <label style={{display:'inline-flex',alignItems:'center',gap:6,cursor:'pointer'}}>
                <input
                  type="checkbox"
                  checked={includeChips}
                  onChange={e=>setIncludeChips(e.target.checked)}
                  disabled={saving}
                />
                <span>{SECTION_LABELS.chips}</span>
              </label>
            </div>
          </fieldset>

          <section
            aria-label="快照摘要预览"
            style={{
              border:'1px solid var(--border)',
              borderRadius:8,
              padding:'10px 12px',
              background:'var(--glass-control, transparent)',
              fontSize:12.5,
              display:'grid',
              gridTemplateColumns:'repeat(auto-fit, minmax(120px, 1fr))',
              gap:'6px 12px',
            }}
          >
            <div><span style={{color:'var(--secondary)'}}>债券数：</span><strong className="num">{summary.bondCount}</strong></div>
            <div><span style={{color:'var(--secondary)'}}>曲线数：</span><strong className="num">{summary.curveCount}</strong></div>
            <div><span style={{color:'var(--secondary)'}}>图例分组：</span><strong className="num">{summary.legendGroupCount}</strong></div>
            <div><span style={{color:'var(--secondary)'}}>筹码分组：</span><strong className="num">{summary.chipGroupCount}</strong></div>
            <div style={{gridColumn:'1 / -1'}}>
              <span style={{color:'var(--secondary)'}}>观察区间：</span>
              <strong className="mono">{dateRangeText}</strong>
            </div>
          </section>

          {(validationError||error)&&(
            <p className="error" role="alert" style={{margin:0}}>{validationError||error}</p>
          )}

          <div className="modal-actions" style={{marginTop:4}}>
            <button type="button" className="btn" onClick={onClose} disabled={saving}>取消</button>
            <button type="submit" className="btn primary" disabled={saving}>
              {saving?'保存中…':(activeWorkspace?.id&&mode==='update'?'覆盖更新':'保存方案')}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
