import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  SECTION_LABELS,
  filterWorkspaces,
  parseWorkspaceImport,
  wrapWorkspaceExport,
} from '../content/shared/observatory/workspacePreset.js';

const NAME_MAX = 80;
const NOTE_MAX = 1000;
const MAX_IMPORT_BYTES = 2 * 1024 * 1024;

function formatLocalTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const pad = n => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function formatDateRange(summary, snapshot) {
  const start = summary?.dateRange?.start ?? snapshot?.config?.start ?? '';
  const end = summary?.dateRange?.end ?? snapshot?.config?.end ?? '';
  if (start && end) return `${start} ~ ${end}`;
  if (start) return `${start} 起`;
  if (end) return `截至 ${end}`;
  return '未设定';
}

function buildExportFilename(name) {
  const base = String(name ?? '')
    .trim()
    .replace(/[\\/:*?"<>|\u0000-\u001f]+/g, '_')
    .replace(/\.+$/g, '')
    .slice(0, 60) || 'workspace';
  return `${base}.json`;
}

function triggerBrowserDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function EditWorkspaceModal({ item, open, saving, error, onClose, onSave }) {
  const nameRef = useRef(null);
  const itemRef = useRef(item);
  itemRef.current = item;
  const [name, setName] = useState('');
  const [note, setNote] = useState('');
  const [validationError, setValidationError] = useState('');

  useEffect(() => {
    if (!open || !itemRef.current) return undefined;
    setName(itemRef.current.name || '');
    setNote(itemRef.current.note || '');
    setValidationError('');

    const previous = document.activeElement;
    const timer = setTimeout(() => nameRef.current?.focus(), 0);
    return () => {
      clearTimeout(timer);
      if (previous instanceof HTMLElement) previous.focus();
    };
  }, [open, item?.id]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => {
      if (event.key === 'Escape' && !saving) onClose?.();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, saving, onClose]);

  if (!open || !item) return null;

  function handleSubmit(event) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed) {
      setValidationError('方案名称不能为空。');
      nameRef.current?.focus();
      return;
    }
    if (trimmed.length > NAME_MAX) {
      setValidationError(`方案名称不能超过 ${NAME_MAX} 个字符。`);
      nameRef.current?.focus();
      return;
    }
    if (note.length > NOTE_MAX) {
      setValidationError(`注释不能超过 ${NOTE_MAX} 个字符。`);
      return;
    }
    setValidationError('');
    onSave?.({ name: trimmed, note });
  }

  return (
    <div
      className="modal-backdrop"
      onClick={event => {
        if (event.target === event.currentTarget && !saving) onClose?.();
      }}
    >
      <section
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="edit-workspace-title"
        style={{ maxWidth: 500, width: 'min(500px, 94vw)' }}
      >
        <div className="card-head" style={{ marginBottom: 12 }}>
          <h2 id="edit-workspace-title" style={{ margin: 0 }}>编辑方案信息</h2>
          <button type="button" className="btn small" onClick={onClose} disabled={saving}>关闭</button>
        </div>
        <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 12 }}>
          <label style={{ display: 'grid', gap: 4 }}>
            <span style={{ fontSize: 13, fontWeight: 600 }}>方案名称 <span style={{ color: 'var(--terracotta,#c2410c)' }}>*</span></span>
            <input
              ref={nameRef}
              type="text"
              value={name}
              maxLength={NAME_MAX}
              disabled={saving}
              onChange={event => {
                setName(event.target.value);
                if (validationError) setValidationError('');
              }}
              placeholder="输入方案名称（1~80 字）"
              style={{ width: '100%', boxSizing: 'border-box' }}
            />
          </label>
          <label style={{ display: 'grid', gap: 4 }}>
            <span style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 13, fontWeight: 600 }}>
              <span>注释（可选）</span>
              <small style={{ fontWeight: 400, color: 'var(--text-2)', fontVariantNumeric: 'tabular-nums' }}>{note.length}/{NOTE_MAX}</small>
            </span>
            <textarea
              rows={4}
              value={note}
              maxLength={NOTE_MAX}
              disabled={saving}
              onChange={event => {
                setNote(event.target.value);
                if (validationError) setValidationError('');
              }}
              placeholder="记录观察背景、筛选口径或结论备忘…"
              style={{ width: '100%', boxSizing: 'border-box', resize: 'vertical' }}
            />
          </label>
          {(validationError || error) && (
            <p className="error" role="alert" style={{ margin: 0 }}>{validationError || error}</p>
          )}
          <div className="modal-actions" style={{ marginTop: 4 }}>
            <button type="button" className="btn" onClick={onClose} disabled={saving}>取消</button>
            <button type="submit" className="btn primary" disabled={saving}>{saving ? '保存中…' : '保存修改'}</button>
          </div>
        </form>
      </section>
    </div>
  );
}

function DeleteWorkspaceModal({ item, open, busy, error, onCancel, onConfirm }) {
  const cancelRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const previous = document.activeElement;
    cancelRef.current?.focus();
    const onKey = event => {
      if (event.key === 'Escape' && !busy) onCancel?.();
    };
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      if (previous instanceof HTMLElement) previous.focus();
    };
  }, [open, busy, onCancel]);

  if (!open || !item) return null;

  return (
    <div
      className="modal-backdrop"
      onClick={event => {
        if (event.target === event.currentTarget && !busy) onCancel?.();
      }}
    >
      <section className="modal" role="dialog" aria-modal="true" aria-labelledby="delete-workspace-title">
        <h2 id="delete-workspace-title">确认删除自选方案</h2>
        <p>确定要删除方案「<b>{item.name}</b>」吗？删除后将无法从本地列表恢复。</p>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="modal-actions">
          <button type="button" className="btn" onClick={onCancel} disabled={busy} ref={cancelRef}>取消</button>
          <button type="button" className="btn danger-solid" onClick={onConfirm} disabled={busy}>{busy ? '删除中…' : '确认删除'}</button>
        </div>
      </section>
    </div>
  );
}

export default function WorkspacesPage({ adapter, onLoadWorkspace, onWorkspaceUpdated, onWorkspaceDeleted }) {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [query, setQuery] = useState('');
  const [busyId, setBusyId] = useState('');
  const [importing, setImporting] = useState(false);
  const [notice, setNotice] = useState(null); // { tone: 'ok' | 'warn', text, path? }

  const [editingItem, setEditingItem] = useState(null);
  const [editSaving, setEditSaving] = useState(false);
  const [editError, setEditError] = useState('');

  const [deletingItem, setDeletingItem] = useState(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState('');

  const fileInputRef = useRef(null);
  const requestSeqRef = useRef(0);

  const loadList = useCallback(async () => {
    const seq = ++requestSeqRef.current;
    setLoading(true);
    try {
      const response = await adapter.listWorkspaces();
      if (seq !== requestSeqRef.current) return;
      const list = Array.isArray(response) ? response : (Array.isArray(response?.items) ? response.items : []);
      setItems(list);
      setLoadError('');
    } catch (reason) {
      if (seq !== requestSeqRef.current) return;
      setLoadError(reason?.message || '读取自选方案列表失败');
    } finally {
      if (seq === requestSeqRef.current) setLoading(false);
    }
  }, [adapter]);

  useEffect(() => {
    loadList();
  }, [loadList]);

  const filteredItems = useMemo(() => filterWorkspaces(items, query), [items, query]);

  async function handleImportChange(event) {
    const file = event.target.files?.[0];
    if (!file) return;
    setImporting(true);
    setNotice(null);
    try {
      if (file.size > MAX_IMPORT_BYTES) {
        throw new Error('导入失败：文件大小超过 2 MiB 限制。');
      }
      const rawText = await file.text();
      parseWorkspaceImport(rawText);
      const imported = await adapter.importWorkspace(file);
      const importedName = imported?.name || imported?.workspace?.name || file.name;
      setNotice({ tone: 'ok', text: `已导入方案「${importedName}」。` });
      await loadList();
    } catch (reason) {
      setNotice({ tone: 'warn', text: reason?.message || '导入方案 JSON 失败。' });
    } finally {
      setImporting(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  }

  async function handleTogglePin(item) {
    setBusyId(item.id);
    setNotice(null);
    try {
      await adapter.updateWorkspace(item.id, { pinned: !item.pinned });
      await loadList();
    } catch (reason) {
      setNotice({ tone: 'warn', text: reason?.message || '更新置顶状态失败。' });
    } finally {
      setBusyId('');
    }
  }

  async function handleDuplicate(item) {
    setBusyId(item.id);
    setNotice(null);
    try {
      const suffix = '（副本）';
      const nextName = `${String(item.name || '').slice(0, NAME_MAX - suffix.length)}${suffix}`;
      await adapter.createWorkspace({
        name: nextName,
        note: item.note || '',
        sections: Array.isArray(item.sections) ? item.sections : ['config'],
        landingRoute: item.landingRoute,
        summary: item.summary,
        snapshot: item.snapshot,
      });
      setNotice({ tone: 'ok', text: `已复制为「${nextName}」。` });
      await loadList();
    } catch (reason) {
      setNotice({ tone: 'warn', text: reason?.message || '复制方案失败。' });
    } finally {
      setBusyId('');
    }
  }

  async function handleExport(item) {
    setBusyId(item.id);
    setNotice(null);
    try {
      const payload = wrapWorkspaceExport(item);
      const jsonText = JSON.stringify(payload, null, 2);
      const blob = new Blob([jsonText], { type: 'application/json;charset=utf-8' });
      const filename = buildExportFilename(item.name);

      if (typeof adapter?.saveExportFile === 'function') {
        const saved = await adapter.saveExportFile(filename, blob);
        if (saved?.cancelled) return;
        if (saved?.mode === 'desktop' && saved?.path) {
          setNotice({ tone: 'ok', text: `已导出方案至：${saved.path}`, path: saved.path });
          return;
        }
      }
      triggerBrowserDownload(blob, filename);
      setNotice({ tone: 'ok', text: `已开始下载「${filename}」。` });
    } catch (reason) {
      setNotice({ tone: 'warn', text: reason?.message || '导出方案 JSON 失败。' });
    } finally {
      setBusyId('');
    }
  }

  async function handleRevealExport(path) {
    try {
      await adapter.revealFileInFolder(path);
    } catch (reason) {
      setNotice({ tone: 'warn', text: reason?.message || '无法打开所在文件夹。' });
    }
  }

  async function handleSaveEdit({ name, note }) {
    if (!editingItem) return;
    setEditSaving(true);
    setEditError('');
    try {
      const updated = await adapter.updateWorkspace(editingItem.id, { name, note });
      onWorkspaceUpdated?.(updated || { ...editingItem, name, note });
      setEditingItem(null);
      setNotice({ tone: 'ok', text: `已更新方案「${name}」。` });
      await loadList();
    } catch (reason) {
      setEditError(reason?.message || '保存修改失败。');
    } finally {
      setEditSaving(false);
    }
  }

  async function handleConfirmDelete() {
    if (!deletingItem) return;
    setDeleteBusy(true);
    setDeleteError('');
    try {
      const removedId = deletingItem.id;
      const removedName = deletingItem.name;
      await adapter.deleteWorkspace(removedId);
      onWorkspaceDeleted?.(removedId);
      setDeletingItem(null);
      setNotice({ tone: 'ok', text: `已删除方案「${removedName}」。` });
      await loadList();
    } catch (reason) {
      setDeleteError(reason?.message || '删除方案失败。');
    } finally {
      setDeleteBusy(false);
    }
  }

  const canReveal = typeof adapter?.revealFileInFolder === 'function' && Boolean(adapter?.hasDesktopStorage?.());

  return (
    <article>
      <div className="page-head">
        <div>
          <h1 className="serif">自选方案</h1>
          <p>保存、筛选、导入导出与一键恢复分析看板快照；按置顶与更新时间排序。</p>
        </div>
      </div>

      <section className="card" aria-label="方案筛选与导入">
        <div className="card-head" style={{ marginBottom: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', flex: 1, minWidth: 220 }}>
            <input
              type="search"
              aria-label="搜索自选方案"
              placeholder="按方案名称、注释或债券代码筛选…"
              value={query}
              onChange={event => setQuery(event.target.value)}
              style={{ flex: '1 1 260px', maxWidth: 420 }}
            />
            {query.trim() && (
              <button type="button" className="btn small ghost" onClick={() => setQuery('')}>
                清除筛选
              </button>
            )}
            <span className="sub num">
              {query.trim() ? `匹配 ${filteredItems.length} / ${items.length} 个` : `共 ${items.length} 个方案`}
            </span>
          </div>
          <div className="btn-row">
            <input
              ref={fileInputRef}
              type="file"
              accept=".json,application/json"
              style={{ display: 'none' }}
              onChange={handleImportChange}
            />
            <button
              type="button"
              className="btn primary"
              disabled={importing}
              onClick={() => fileInputRef.current?.click()}
            >
              {importing ? '导入中…' : '导入方案 JSON'}
            </button>
          </div>
        </div>
      </section>

      {loadError && (
        <div className="status-banner warn" role="alert" style={{ marginBottom: 14 }}>
          <span>{loadError}</span>
          <button type="button" className="btn small" onClick={loadList}>重试</button>
        </div>
      )}

      {notice && (
        <div className={`status-banner${notice.tone === 'warn' ? ' warn' : ''}`} role="status" style={{ marginBottom: 14 }}>
          <span style={{ wordBreak: 'break-all' }}>{notice.text}</span>
          <div className="btn-row">
            {notice.path && canReveal && (
              <button type="button" className="btn small" onClick={() => handleRevealExport(notice.path)}>
                打开所在文件夹
              </button>
            )}
            <button type="button" className="btn small" onClick={() => setNotice(null)}>知道了</button>
          </div>
        </div>
      )}

      {loading ? (
        <section className="card">
          <p className="sub" style={{ margin: 0 }}>正在读取自选方案…</p>
        </section>
      ) : filteredItems.length === 0 ? (
        <section className="card" data-empty-workspaces>
          <p style={{ margin: '0 0 6px', fontWeight: 600 }}>
            {items.length === 0 ? '暂无已保存的自选方案' : '未找到匹配的方案'}
          </p>
          <p className="sub" style={{ margin: 0 }}>
            {items.length === 0
              ? '可在「分析看板」中点击保存快照，或通过上方「导入方案 JSON」导入他人分享的方案。'
              : '请尝试更换名称、注释或债券代码关键词，或清除筛选条件。'}
          </p>
        </section>
      ) : (
        <div style={{ display: 'grid', gap: 12 }}>
          {filteredItems.map(item => {
            const sections = Array.isArray(item.sections) && item.sections.length ? item.sections : ['config'];
            const summary = item.summary || {};
            const bondCount = summary.bondCount ?? 0;
            const curveCount = summary.curveCount ?? 0;
            const chipGroupCount = summary.chipGroupCount ?? 0;
            const legendGroupCount = summary.legendGroupCount ?? 0;
            const dateRangeText = formatDateRange(summary, item.snapshot);
            const isBusy = busyId === item.id;

            return (
              <section className="card" key={item.id} data-workspace-card={item.id} style={{ marginBottom: 0 }}>
                <div className="card-head" style={{ alignItems: 'flex-start', marginBottom: 8 }}>
                  <div style={{ display: 'grid', gap: 6, minWidth: 0, flex: 1 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                      {item.pinned && <span className="pill ok">已置顶</span>}
                      <h2 style={{ margin: 0, fontSize: 16, wordBreak: 'break-word' }}>{item.name}</h2>
                      {sections.map(sec => (
                        <span key={sec} className="pill plain">
                          {SECTION_LABELS[sec] || sec}
                        </span>
                      ))}
                    </div>
                    <div
                      className="sub mono"
                      title={item.createdAt ? `创建于 ${formatLocalTime(item.createdAt)}` : undefined}
                    >
                      更新于 {formatLocalTime(item.updatedAt)}
                    </div>
                  </div>
                  <div className="btn-row" style={{ flexShrink: 0 }}>
                    <button
                      type="button"
                      className="btn primary small"
                      disabled={isBusy}
                      onClick={() => onLoadWorkspace?.(item)}
                    >
                      加载至看板
                    </button>
                  </div>
                </div>

                {item.note && (
                  <p
                    style={{
                      margin: '0 0 10px',
                      whiteSpace: 'pre-wrap',
                      wordBreak: 'break-word',
                      color: 'var(--text-2)',
                    }}
                  >
                    {item.note}
                  </p>
                )}

                <div
                  style={{
                    display: 'flex',
                    flexWrap: 'wrap',
                    gap: '6px 18px',
                    fontSize: 12,
                    color: 'var(--text-2)',
                    padding: '8px 10px',
                    borderRadius: 8,
                    background: 'var(--surface-sunken)',
                    marginBottom: 12,
                  }}
                >
                  <span>债券 <strong className="num" style={{ color: 'var(--text)' }}>{bondCount}</strong> 只</span>
                  <span>曲线 <strong className="num" style={{ color: 'var(--text)' }}>{curveCount}</strong> 条</span>
                  <span>观察区间 <strong className="mono" style={{ color: 'var(--text)' }}>{dateRangeText}</strong></span>
                  <span>筹码分组 <strong className="num" style={{ color: 'var(--text)' }}>{chipGroupCount}</strong></span>
                  <span>图例分组 <strong className="num" style={{ color: 'var(--text)' }}>{legendGroupCount}</strong></span>
                </div>

                <div className="btn-row">
                  <button
                    type="button"
                    className="btn small"
                    disabled={isBusy}
                    onClick={() => handleTogglePin(item)}
                  >
                    {item.pinned ? '取消置顶' : '置顶'}
                  </button>
                  <button
                    type="button"
                    className="btn small"
                    disabled={isBusy}
                    onClick={() => {
                      setEditError('');
                      setEditingItem(item);
                    }}
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    className="btn small"
                    disabled={isBusy}
                    onClick={() => handleDuplicate(item)}
                  >
                    复制
                  </button>
                  <button
                    type="button"
                    className="btn small"
                    disabled={isBusy}
                    onClick={() => handleExport(item)}
                  >
                    导出 JSON
                  </button>
                  <button
                    type="button"
                    className="btn small danger"
                    disabled={isBusy}
                    onClick={() => {
                      setDeleteError('');
                      setDeletingItem(item);
                    }}
                  >
                    删除
                  </button>
                </div>
              </section>
            );
          })}
        </div>
      )}

      <EditWorkspaceModal
        item={editingItem}
        open={Boolean(editingItem)}
        saving={editSaving}
        error={editError}
        onClose={() => {
          setEditingItem(null);
          setEditError('');
        }}
        onSave={handleSaveEdit}
      />

      <DeleteWorkspaceModal
        item={deletingItem}
        open={Boolean(deletingItem)}
        busy={deleteBusy}
        error={deleteError}
        onCancel={() => {
          setDeletingItem(null);
          setDeleteError('');
        }}
        onConfirm={handleConfirmDelete}
      />
    </article>
  );
}
