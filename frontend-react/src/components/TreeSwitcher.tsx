// TreeSwitcher.tsx — макро-переключатель деревьев (одна БД → много деревьев).
// Требование: выбор дерева, чтобы создавать отдельные тестовые
// деревья, не ломая реальные данные; в перспективе — несколько деревьев в одной
// базе (знакомых, друзей).
//
// Контракт: docs/API_CONTRACT.md (familytree/api.py): GET/POST /api/trees,
// PATCH/DELETE /api/trees/{id}. Компонент сам хранит список деревьев и
// обрабатывает создать/переименовать/удалить; переключение отдаёт родителю
// (App) через onSelectTree — тот перезагружает /api/tree?tree_id= и сбрасывает
// ручные позиции/выбор. Удаление задизейблено при единственном дереве.

import { useCallback, useEffect, useRef, useState } from 'react'
import type { TreeWithCount } from '../api/types'
import * as api from '../api/trees'
import { useLang } from '../i18n'
import { errMessage, showToast } from './Toasts'

const SVG_PROPS = {
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.75,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const

function ChevronIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" {...SVG_PROPS}>
      <polyline points="6 9 12 15 18 9" />
    </svg>
  )
}

function PencilIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" {...SVG_PROPS}>
      <path d="M12 20h9" />
      <path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z" />
    </svg>
  )
}

function TrashIcon() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" {...SVG_PROPS}>
      <polyline points="3 6 5 6 21 6" />
      <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
    </svg>
  )
}

export interface TreeSwitcherProps {
  /** id текущего дерева (из state.tree.tree_id); null — БД пуста. */
  currentTreeId: string | null
  /** Переключение на другое дерево: App перезагружает дерево и сбрасывает вид. */
  onSelectTree: (treeId: string) => void
}

/** Режим инлайн-редактора: создать новое дерево либо переименовать (id). */
type EditorMode = { kind: 'create' } | { kind: 'rename'; id: string } | null

export default function TreeSwitcher({ currentTreeId, onSelectTree }: TreeSwitcherProps) {
  const { t } = useLang()
  const [trees, setTrees] = useState<TreeWithCount[]>([])
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<EditorMode>(null)
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const inputRef = useRef<HTMLInputElement>(null)

  const refresh = useCallback(async () => {
    try {
      const res = await api.listTrees()
      setTrees(res.trees || [])
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }, [])

  useEffect(() => {
    void refresh()
  }, [refresh])

  // Закрытие по клику вне и по Escape.
  useEffect(() => {
    if (!open) return
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false)
        setMode(null)
      }
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false)
        setMode(null)
      }
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  // Фокус в инпут при открытии редактора.
  useEffect(() => {
    if (mode) inputRef.current?.focus()
  }, [mode])

  const label = trees.find((tr) => tr.id === currentTreeId)?.name ?? t('treePicker.default')

  const close = () => {
    setOpen(false)
    setMode(null)
  }

  const handleSelect = (tr: TreeWithCount) => {
    close()
    if (tr.id !== currentTreeId) onSelectTree(tr.id)
  }

  const submitCreate = async () => {
    const name = draft.trim()
    if (!name || busy) return
    setBusy(true)
    try {
      const created = await api.createTree(name)
      await refresh()
      setDraft('')
      close()
      showToast(t('treePicker.created'))
      // Сразу переключаемся на созданное дерево — пользователь создаёт его,
      // чтобы наполнять (макро-уровень: одна БД → много деревьев).
      onSelectTree(created.id)
    } catch (err) {
      showToast(errMessage(err), 'error')
    } finally {
      setBusy(false)
    }
  }

  const submitRename = async (id: string) => {
    const name = draft.trim()
    if (!name || busy) return
    setBusy(true)
    try {
      await api.renameTree(id, name)
      await refresh()
      setDraft('')
      setMode(null)
      showToast(t('treePicker.renamed'))
    } catch (err) {
      showToast(errMessage(err), 'error')
    } finally {
      setBusy(false)
    }
  }

  const handleDelete = async (tr: TreeWithCount) => {
    const name = tr.name || t('common.untitled')
    if (
      !window.confirm(
        t('treePicker.deleteConfirm', { name, count: tr.people_count }),
      )
    )
      return
    setBusy(true)
    try {
      await api.deleteTree(tr.id)
      const rest = await api.listTrees()
      setTrees(rest.trees || [])
      setMode(null)
      showToast(t('treePicker.deleted'))
      // Если удалили текущее дерево — переключаемся на первое уцелевшее.
      if (tr.id === currentTreeId) {
        const next = (rest.trees || [])[0]
        if (next) onSelectTree(next.id)
      }
    } catch (err) {
      showToast(errMessage(err), 'error')
    } finally {
      setBusy(false)
    }
  }

  const canDelete = trees.length > 1

  return (
    <div className="tree-switcher" ref={rootRef}>
      <button
        type="button"
        className="tree-switcher-trigger"
        aria-haspopup="listbox"
        aria-expanded={open}
        title={t('treePicker.select')}
        onClick={() => {
          setOpen((o) => !o)
          setMode(null)
        }}
      >
        <span className="tree-switcher-label" title={label}>
          {label}
        </span>
        <span className="tree-switcher-count">{trees.length}</span>
        <span className="tree-switcher-chevron">
          <ChevronIcon />
        </span>
      </button>

      {open && (
        <div className="tree-switcher-menu" role="listbox" aria-label={t('treePicker.trees')}>
          {mode?.kind === 'create' && (
            <div className="tree-switcher-editor">
              <input
                ref={inputRef}
                className="tree-switcher-input"
                value={draft}
                placeholder={t('treePicker.newPlaceholder')}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void submitCreate()
                  if (e.key === 'Escape') setMode(null)
                }}
                disabled={busy}
              />
              <button
                type="button"
                className="btn btn-sm btn-black"
                onClick={() => void submitCreate()}
                disabled={busy || !draft.trim()}
              >
                {t('treePicker.create')}
              </button>
            </div>
          )}

          <ul className="tree-switcher-list">
            {trees.map((tr) => {
              const isCurrent = tr.id === currentTreeId
              const isRenaming = mode?.kind === 'rename' && mode.id === tr.id
              return (
                <li
                  key={tr.id}
                  className={`tree-switcher-item${isCurrent ? ' is-current' : ''}`}
                  role="option"
                  aria-selected={isCurrent}
                >
                  {isRenaming ? (
                    <div className="tree-switcher-editor">
                      <input
                        ref={inputRef}
                        className="tree-switcher-input"
                        value={draft}
                        onChange={(e) => setDraft(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void submitRename(tr.id)
                          if (e.key === 'Escape') setMode(null)
                        }}
                        disabled={busy}
                      />
                      <button
                        type="button"
                        className="btn btn-sm btn-black"
                        onClick={() => void submitRename(tr.id)}
                        disabled={busy || !draft.trim()}
                      >
                        {t('common.save')}
                      </button>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="tree-switcher-item-main"
                        onClick={() => handleSelect(tr)}
                      >
                        <span className="tree-switcher-item-name">{tr.name || t('common.untitled')}</span>
                        <span className="tree-switcher-item-count">
                          {t('common.countPeople', { n: tr.people_count })}
                        </span>
                      </button>
                      <span className="tree-switcher-item-actions">
                        <button
                          type="button"
                          className="icon-btn"
                          title={t('treePicker.rename')}
                          aria-label={t('treePicker.rename')}
                          onClick={() => {
                            setMode({ kind: 'rename', id: tr.id })
                            setDraft(tr.name)
                          }}
                        >
                          <PencilIcon />
                        </button>
                        <button
                          type="button"
                          className="icon-btn tree-switcher-del"
                          title={t('treePicker.deleteTree')}
                          aria-label={t('treePicker.deleteTree')}
                          disabled={!canDelete || busy}
                          onClick={() => void handleDelete(tr)}
                        >
                          <TrashIcon />
                        </button>
                      </span>
                    </>
                  )}
                </li>
              )
            })}
          </ul>

          <div className="tree-switcher-footer">
            <button
              type="button"
              className="tree-switcher-add"
              onClick={() => {
                setMode({ kind: 'create' })
                setDraft('')
              }}
            >
              {t('treePicker.createTree')}
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
