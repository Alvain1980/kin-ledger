// BioBlocks.tsx — блочный редактор биографии (дельта контракта 15.12.2026).
// Общий для ленты (PersonFeed) и drawer'а графа (PersonDrawer): в режиме
// просмотра рендерит блоки по порядку (summary — выделенной выжимкой), в
// режиме правки — селект категории, текст, переупорядочивание, добавление,
// удаление. Источник данных — GET /api/people/{id}: GET /api/tree блоки
// не отдаёт (контракт), поэтому компонент сам грузит карточку по personId.

import { useCallback, useEffect, useState } from 'react'
import * as api from '../api/people'
import type { BioBlock } from '../api/types'
import { BIO_CATEGORIES } from '../bioCategories.ts'
import { useLang, type MessageKey } from '../i18n'
import { errMessage, showToast } from './Toasts'

/** Опции селекта с фолбэком: неизвестная категория всё равно видна и выбираема.
 * Подписи — из i18n (bio.cat.*); неизвестная категория — «Другое (ключ)»
 * (bio.other), сырой ключ в селекте не показывается. */
function CategorySelect({
  value,
  onChange,
}: {
  value: string
  onChange: (value: string) => void
}) {
  const { t } = useLang()
  const label = (key: string): string =>
    BIO_CATEGORIES.some(([k]) => k === key)
      ? t(`bio.cat.${key}` as MessageKey)
      : t('bio.other', { key })
  return (
    <select className="feed-bio-cat-select" value={value} onChange={(e) => onChange(e.target.value)}>
      {!BIO_CATEGORIES.some(([key]) => key === value) && (
        <option value={value}>{label(value)}</option>
      )}
      {BIO_CATEGORIES.map(([key]) => (
        <option key={key} value={key}>
          {label(key)}
        </option>
      ))}
    </select>
  )
}

export interface BioBlocksProps {
  personId: string | null
  editing: boolean
}

export default function BioBlocks({ personId, editing }: BioBlocksProps) {
  const { t } = useLang()
  const [blocks, setBlocks] = useState<BioBlock[]>([])
  const [drafts, setDrafts] = useState<Record<string, { category: string; text: string }>>({})
  const [newDraft, setNewDraft] = useState<{ category: string; text: string } | null>(null)

  const reload = useCallback(async () => {
    if (!personId) {
      setBlocks([])
      setDrafts({})
      return
    }
    try {
      const detail = await api.fetchPerson(personId)
      const list = detail.blocks || []
      setBlocks(list)
      setDrafts(Object.fromEntries(list.map((b) => [b.id, { category: b.category, text: b.text }])))
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }, [personId])

  useEffect(() => {
    void reload()
  }, [reload])

  const setDraft = (id: string, patch: Partial<{ category: string; text: string }>) => {
    setDrafts((prev) => ({ ...prev, [id]: { ...prev[id], ...patch } }))
  }

  const saveText = async (block: BioBlock) => {
    const draft = drafts[block.id]
    if (!draft || draft.text === block.text) return
    try {
      await api.updateBioBlock(block.id, { text: draft.text })
      await reload()
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }

  const saveCategory = async (block: BioBlock, category: string) => {
    setDraft(block.id, { category })
    try {
      await api.updateBioBlock(block.id, { category })
      await reload()
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }

  /** Поменять местами ord с соседним блоком (переупорядочивание). */
  const move = async (index: number, dir: -1 | 1) => {
    const target = index + dir
    if (target < 0 || target >= blocks.length) return
    const a = blocks[index]
    const b = blocks[target]
    try {
      await api.updateBioBlock(a.id, { ord: b.ord })
      await api.updateBioBlock(b.id, { ord: a.ord })
      await reload()
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }

  const remove = async (block: BioBlock) => {
    try {
      await api.deleteBioBlock(block.id)
      await reload()
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }

  const add = async () => {
    if (!personId || !newDraft || !newDraft.text.trim()) return
    try {
      await api.addBioBlock(personId, { category: newDraft.category, text: newDraft.text })
      setNewDraft(null)
      await reload()
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }

  if (!editing) {
    if (!blocks.length) {
      return (
        <p className="feed-bio feed-bio--empty">
          {t('bio.empty')}
        </p>
      )
    }
    return (
      <div className="feed-bio-blocks">
        {blocks.map((b) => (
          <div
            key={b.id}
            className={`feed-bio-block${b.category === 'summary' ? ' feed-bio-block--summary' : ''}`}
          >
            <span className="feed-bio-cat">
              {BIO_CATEGORIES.some(([key]) => key === b.category)
                ? t(`bio.cat.${b.category}` as MessageKey)
                : t('bio.other', { key: b.category })}
            </span>
            <p className="feed-bio">{b.text}</p>
          </div>
        ))}
      </div>
    )
  }

  return (
    <div className="feed-bio-edit">
      {blocks.map((b, i) => {
        const draft = drafts[b.id] ?? { category: b.category, text: b.text }
        return (
          <div key={b.id} className="feed-bio-edit-row">
            <div className="feed-bio-edit-head">
              <CategorySelect
                value={draft.category}
                onChange={(value) => void saveCategory(b, value)}
              />
              <span className="feed-bio-edit-move">
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={i === 0}
                  onClick={() => void move(i, -1)}
                  title={t('bio.above')}
                >
                  ↑
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost"
                  disabled={i === blocks.length - 1}
                  onClick={() => void move(i, 1)}
                  title={t('bio.below')}
                >
                  ↓
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost feed-bio-del"
                  onClick={() => void remove(b)}
                  title={t('bio.deleteBlock')}
                >
                  ✕
                </button>
              </span>
            </div>
            <textarea
              className="textarea feed-bio-input"
              value={draft.text}
              onChange={(e) => setDraft(b.id, { text: e.target.value })}
              onBlur={() => void saveText(b)}
              placeholder={t('bio.blockTextPh')}
            />
          </div>
        )
      })}
      {newDraft ? (
        <div className="feed-bio-edit-row">
          <div className="feed-bio-edit-head">
            <CategorySelect
              value={newDraft.category}
              onChange={(value) => setNewDraft({ ...newDraft, category: value })}
            />
            <span className="feed-bio-edit-move">
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                disabled={!newDraft.text.trim()}
                onClick={() => void add()}
              >
                {t('common.save')}
              </button>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setNewDraft(null)}>
                {t('common.cancel')}
              </button>
            </span>
          </div>
          <textarea
            className="textarea feed-bio-input"
            value={newDraft.text}
            onChange={(e) => setNewDraft({ ...newDraft, text: e.target.value })}
            placeholder={t('bio.newBlockPh')}
          />
        </div>
      ) : (
        <button
          type="button"
          className="btn btn-sm btn-outline"
          onClick={() => setNewDraft({ category: 'life', text: '' })}
        >
          {t('bio.addBlock')}
        </button>
      )}
    </div>
  )
}