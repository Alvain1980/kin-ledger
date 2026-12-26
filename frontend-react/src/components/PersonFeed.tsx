// PersonFeed.tsx — персональная лента выбранного человека на экране «Данные»
// (требование: «список людей в колонке слева, остальное место —
// под просмотр данных о выбранном человеке (его персональная лента)»).
//
// Режимы (продуктовое решение):
// - ПРОСМОТР (по умолчанию): биография, родственники, медиа-галерея — чтение;
// - ОБЩИЙ РЕЖИМ РЕДАКТИРОВАНИЯ: кнопка «Редактировать» в правом верхнем углу
//   ленты (наподобие редактора страниц WordPress) — правка прямо в ленте.
//
// Черновик полей (продуктовое решение): правки имени/роли/годов/пола/
// биографии копятся локально и НЕ уходят в БД автоматически. Кнопка «Сохранить»
// применяет черновик в БД; кнопка «Отмена» откатывает черновик к последнему
// сохранённому состоянию и перезапрашивает дерево (refresh). Фото/медиа/
// родственники — немеданные мутации (не часть черновика).
//
// Логика правок — паритет PersonDrawer через хелперы drawerState + api
// (collectDiff/trimFields). Мать/Отец-селекты (привязка существующих родителей)
// остаются в PersonDrawer (граф); здесь — просмотр родственников +
// «+ Родитель/Супруг/Ребёнок».

import { useCallback, useEffect, useRef, useState } from 'react'
import type { Media, PersonWithMedia, TreeResponse } from '../api/types'
import * as api from '../api/people'
import { isImageDoc, isInlinePdf, resolveMediaUrl } from '../api/media'
import {
  defaultStorage,
  initialRotation,
  inlineNavList,
  isInlineMedia,
  loadViewed,
  markViewed,
  normalizeRotation,
  setSessionRotation,
  shiftIndex,
} from '../mediaNav'
import {
  collectDiff,
  findSpouseId,
  joinNameFields,
  normalizeGender,
  personName,
  photoFilter,
  relativePayloads,
  spouseCandidates,
  trimFields,
  type DrawerFields,
  type RelativeType,
} from './drawerState'
import { errMessage, showToast } from './Toasts'
import { useLang, kindTitle } from '../i18n'
import { displayYears } from '../yearsDisplay'
import { ViewerImageStage } from './ViewerImageStage'
import BioBlocks from './BioBlocks'
import ConfirmDialog from './ConfirmDialog'
import PersonIdBadge from './PersonIdBadge'

const SVG_PROPS = {
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.75,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const

function EditIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" {...SVG_PROPS}>
      <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
      <path d="M18.5 2.5a2.1 2.1 0 0 1 3 3L12 15l-4 1 1-4z" />
    </svg>
  )
}

function CheckIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" {...SVG_PROPS}>
      <polyline points="20 6 9 17 4 12" />
    </svg>
  )
}

function ExpandIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" {...SVG_PROPS}>
      <polyline points="15 3 21 3 21 9" />
      <polyline points="9 21 3 21 3 15" />
      <line x1="21" y1="3" x2="14" y2="10" />
      <line x1="3" y1="21" x2="10" y2="14" />
    </svg>
  )
}

function ShrinkIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" {...SVG_PROPS}>
      <polyline points="4 14 10 14 10 20" />
      <polyline points="20 10 14 10 14 4" />
      <line x1="14" y1="10" x2="21" y2="3" />
      <line x1="3" y1="21" x2="10" y2="14" />
    </svg>
  )
}

function MoveToFeedIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" {...SVG_PROPS}>
      <path d="M12 3v12" />
      <polyline points="7 10 12 15 17 10" />
      <path d="M4 21h16" />
    </svg>
  )
}

function KindIcon({ kind }: { kind: string }) {
  const p = { width: 22, height: 22, viewBox: '0 0 24 24', ...SVG_PROPS }
  switch (kind) {
    case 'photo':
      return (
        <svg {...p}>
          <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
          <circle cx="8.5" cy="8.5" r="1.5" />
          <polyline points="21 15 16 10 5 21" />
        </svg>
      )
    case 'video':
      return (
        <svg {...p}>
          <polygon points="6 4 20 12 6 20 6 4" />
        </svg>
      )
    case 'text':
      return (
        <svg {...p}>
          <line x1="6" y1="7" x2="18" y2="7" />
          <line x1="6" y1="12" x2="18" y2="12" />
          <line x1="6" y1="17" x2="14" y2="17" />
        </svg>
      )
    case 'link':
      return (
        <svg {...p}>
          <path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7" />
          <path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" />
        </svg>
      )
    default:
      return (
        <svg {...p}>
          <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
          <polyline points="14 3 14 8 19 8" />
        </svg>
      )
  }
}

function RotateIcon({ style }: { style?: { transform?: string } }) {
  const p = { width: 22, height: 22, viewBox: '0 0 24 24', ...SVG_PROPS, style }
  return (
    <svg {...p}>
      <path d="M21 12a9 9 0 1 1-3-6.7" />
      <polyline points="21 3 21 9 15 9" />
    </svg>
  )
}

/** Модалка ленты (паритет drawer-модалки: клик по фону закрывает). */
function FeedModal({
  title,
  bodyClass,
  onClose,
  nav,
  fullscreen,
  onToggleFullscreen,
  onMoveToFeed,
  onRotateCw,
  onRotateCcw,
  children,
}: {
  title: string
  bodyClass?: string
  onClose: () => void
  /**
   * Навигация просмотрщика: стрелки по бокам modal-card и счётчик «N / M»
   * в шапке. Стрелки рисуются только при total > 1.
   */
  nav?: { index: number; total: number; onPrev: () => void; onNext: () => void }
  /** Просмотрщик развёрнут на весь экран (карточка занимает вьюпорт). */
  fullscreen?: boolean
  /** Кнопка разворота/сворачивания в шапке (рендерится, если проп передан). */
  onToggleFullscreen?: () => void
  /** «Перенести в ленту (инлайн-блок)»: кнопка рисуется, только если проп передан. */
  onMoveToFeed?: () => void
  /** Поворот картинки по часовой стрелке на 90° (рендерится, если проп передан). */
  onRotateCw?: () => void
  /** Поворот картинки против часовой стрелки на 90° (рендерится, если проп передан). */
  onRotateCcw?: () => void
  children: React.ReactNode
}) {
  const { t } = useLang()
  return (
    <div className="modal-overlay" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div
        className={fullscreen ? 'modal-card modal-card-fullscreen' : 'modal-card'}
        role="dialog"
        aria-modal="true"
      >
        <div className="modal-header">
          <div className="modal-title">{title}</div>
          {nav && nav.total > 1 && (
            <span className="viewer-counter">
              {nav.index + 1} / {nav.total}
            </span>
          )}
          <div className="modal-header-actions">
            {onRotateCw && (
              <button className="icon-btn" type="button" aria-label={t('media.rotateCwAria')} title={t('media.rotateCwTitle')} onClick={onRotateCw}>
                <RotateIcon />
              </button>
            )}
            {onRotateCcw && (
              <button className="icon-btn" type="button" aria-label={t('media.rotateCcwAria')} title={t('media.rotateCcwTitle')} onClick={onRotateCcw}>
                <RotateIcon style={{ transform: 'scaleX(-1)' }} />
              </button>
            )}
            {onMoveToFeed && (
              <button
                className="icon-btn"
                type="button"
                aria-label={t('feed.moveToFeed')}
                title={t('feed.moveToFeed')}
                onClick={onMoveToFeed}
              >
                <MoveToFeedIcon />
              </button>
            )}
            {onToggleFullscreen && (
              <button
                className="icon-btn"
                type="button"
                aria-label={fullscreen ? t('media.windowed') : t('media.fullscreen')}
                title={fullscreen ? t('media.windowed') : t('media.fullscreen')}
                onClick={onToggleFullscreen}
              >
                {fullscreen ? <ShrinkIcon /> : <ExpandIcon />}
              </button>
            )}
            <button className="icon-btn" type="button" aria-label={t('media.close')} onClick={onClose}>
              ×
            </button>
          </div>
        </div>
        <div className={bodyClass ? `modal-body ${bodyClass}` : 'modal-body'}>{children}</div>
        {nav && nav.total > 1 && (
          <>
            <button
              type="button"
              className="viewer-nav viewer-nav-prev"
              aria-label={t('media.prev')}
              onClick={nav.onPrev}
            >
              ‹
            </button>
            <button
              type="button"
              className="viewer-nav viewer-nav-next"
              aria-label={t('media.next')}
              onClick={nav.onNext}
            >
              ›
            </button>
          </>
        )}
      </div>
    </div>
  )
}

function ViewerText({ url }: { url: string }) {
  const { t } = useLang()
  // null = ещё не загружено (показываем локализованный плейсхолдер загрузки).
  const [text, setText] = useState<string | null>(null)
  useEffect(() => {
    let cancelled = false
    fetch(url)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`)
        return res.text()
      })
      .then((txt) => !cancelled && setText(txt))
      .catch((err: unknown) =>
        !cancelled && setText(t('media.textLoadFailed', { err: errMessage(err) })),
      )
    return () => {
      cancelled = true
    }
  }, [url, t])
  return <pre className="modal-text">{text ?? t('media.loadingText')}</pre>
}

/** Плитка медиа ленты. editable — кнопка удаления (режим правки);
 * seen — медиа уже смотрели в этой сессии (зелёная рамка);
 * active — медиа открыто прямо сейчас (красная рамка, перекрывает seen). */
function FeedMediaTile({
  m,
  editable,
  seen,
  active,
  onActivate,
  onDelete,
}: {
  m: Media
  editable: boolean
  seen: boolean
  /** Медиа открыто прямо сейчас — красная рамка (перекрывает seen). */
  active: boolean
  onActivate: () => void
  onDelete: () => void
}) {
  const { t } = useLang()
  const [imgError, setImgError] = useState(false)
  const title = (m.title || '').trim() || kindTitle(m.kind, t)
  const url = resolveMediaUrl(m.url)
  // Картинка-документ (скан) показываем тем же <img>, что и фото.
  const showImg = (m.kind === 'photo' || isImageDoc(m)) && Boolean(url) && !imgError
  return (
    <div
      className={`media-tile${active ? ' media-tile-active' : seen ? ' media-tile-viewed' : ''}`}
      role="button"
      tabIndex={0}
      onClick={(e) => {
        if ((e.target as HTMLElement).closest('.media-tile-delete')) return
        onActivate()
      }}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          onActivate()
        }
      }}
    >
      {showImg ? (
        <img src={url!} alt={title} loading="lazy" onError={() => setImgError(true)} />
      ) : (
        <div className="media-tile-icon">
          <KindIcon kind={m.kind} />
          <span>{title}</span>
        </div>
      )}
      {editable && (
        <button
          type="button"
          className="media-tile-delete"
          title={t('common.delete')}
          aria-label={t('media.deleteMedia')}
          onClick={(e) => {
            e.stopPropagation()
            onDelete()
          }}
        >
          ×
        </button>
      )}
    </div>
  )
}

const EMPTY_FIELDS: DrawerFields = {
  last_name: '',
  first_name: '',
  middle_name: '',
  name_note: '',
  role: '',
  years: '',
  gender: null,
}

function toFields(p: PersonWithMedia): DrawerFields {
  return {
    last_name: p.last_name || '',
    first_name: p.first_name || '',
    middle_name: p.middle_name || '',
    name_note: p.name_note || '',
    role: p.role || '',
    years: p.years || '',
    gender: normalizeGender(p.gender),
  }
}

/** Имя человека по id — общий хелпер в drawerState ( PersonFeed + PersonDrawer). */

export interface PersonFeedProps {
  person: PersonWithMedia | null
  tree: TreeResponse
  /** Перезапрос /api/tree после мутации; focusId → открыть карточку (drawer в графе). */
  onMutated: (opts?: { focusId?: string }) => Promise<TreeResponse | null>
  /** Персона удалена из ленты → сбросить выбор (DataScreen). */
  onDeleted?: () => void
  /** Клик по родственнику → переключить ленту на него. */
  onOpenPerson?: (id: string) => void
  /** selectedId задан, но персоны нет (внешнее удаление) → тихое закрытие без flush. */
  personGone?: boolean
}

export default function PersonFeed({
  person,
  tree,
  onMutated,
  onDeleted,
  onOpenPerson,
  personGone = false,
}: PersonFeedProps) {
  const { t } = useLang()
  const [editing, setEditing] = useState(false)
  const [fields, setFields] = useState<DrawerFields>(EMPTY_FIELDS)
  const [photoError, setPhotoError] = useState(false)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [viewer, setViewer] = useState<Media | null>(null)
  // Разворот просмотрщика на весь экран. Живёт в родителе (не в модалке), чтобы
  // Esc-логика была в одном месте; при листании стрелками сохраняется, сбрасывается
  // при закрытии просмотрщика (closeViewer) и смене персоны.
  const [viewerFull, setViewerFull] = useState(false)
  // Поворот картинки просмотрщика на 90° (шаг по кнопке в шапке). При смене
  // медиа восстанавливается из сессийного Map / записи медиа (персист ручного
  // поворота, дельта 20.12.2026) — у каждой картинки своя ориентация.
  const [viewerRot, setViewerRot] = useState(0)
  useEffect(() => {
    if (!viewer) return
    setViewerRot(initialRotation(viewer.id, viewer.rotation))
  }, [viewer?.id])
  // Ручной поворот: нормализовать ±90, обновить состояние + сессийный Map и
  // best-effort PATCH на сервер (при ошибке console.warn — UI не роняем, в
  // сессийном Map значение остаётся; после перезагрузки поворот возьмётся из БД).
  const rotateViewer = useCallback(
    (delta: 90 | -90) => {
      const id = viewer?.id
      if (!id) return
      const next = normalizeRotation(viewerRot + delta)
      setViewerRot(next)
      setSessionRotation(id, next)
      api.updateMedia(id, { rotation: next }).catch((err: unknown) => {
        console.warn('Не удалось сохранить поворот медиа:', err)
      })
    },
    [viewer?.id, viewerRot],
  )
  // Вписанность и pan/zoom картинки живут в ViewerImageStage.
  // Единая точка закрытия просмотрщика: модалка + сброс разворота.
  const closeViewer = useCallback(() => {
    setViewer(null)
    setViewerFull(false)
  }, [])
  // Инлайн-PDF: id медиа, свернутого/развёрнутого прямо в полотне карточки
  // (клик по PDF-плитке переключает expand-блок вместо модалки).
  const [inlinePdfId, setInlinePdfId] = useState<string | null>(null)
  // Просмотренные медиа текущей персоны: ключ sessionStorage ft.viewed.<personId>
  // (рамка «уже смотрели» на тайлах + счётчик просмотрщика).
  const [viewed, setViewed] = useState<Set<string>>(new Set())
  // D1 п.5 (волна 2): удаление — через общий ConfirmDialog (полное имя + число
  // медиа), паритет с drawer'ом; busy блокирует повторный DELETE.
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)

  const fieldsRef = useRef<DrawerFields>(EMPTY_FIELDS)
  const lastSavedRef = useRef<DrawerFields>(EMPTY_FIELDS)
  const currentIdRef = useRef<string | null>(null)
  const editingRef = useRef(false)
  const skipFlushRef = useRef(false)
  const onMutatedRef = useRef(onMutated)
  const treeRef = useRef(tree)
  useEffect(() => {
    onMutatedRef.current = onMutated
    treeRef.current = tree
    editingRef.current = editing
  })

  const lastNameRef = useRef<HTMLInputElement>(null)
  const firstNameRef = useRef<HTMLInputElement>(null)
  const middleNameRef = useRef<HTMLInputElement>(null)
  const nameNoteRef = useRef<HTMLInputElement>(null)
  const roleRef = useRef<HTMLInputElement>(null)
  const yearsRef = useRef<HTMLInputElement>(null)
  const genderRef = useRef<HTMLSelectElement>(null)
  const photoFileRef = useRef<HTMLInputElement>(null)
  const mediaFileRef = useRef<HTMLInputElement>(null)

  // Сохранение черновика полей в БД (паритет drawer): id/поля/lastSaved читаем
  // из refs СИНХРОННО до первого await — flush при смене персоны ловит старые.
  const saveEditsNow = useCallback(async () => {
    const id = currentIdRef.current
    if (!id) return
    const diff = collectDiff(fieldsRef.current, lastSavedRef.current)
    if (Object.keys(diff).length === 0) return
    try {
      await api.updatePerson(id, diff)
      if (currentIdRef.current === id) {
        lastSavedRef.current = { ...lastSavedRef.current, ...diff }
      }
      await onMutatedRef.current({})
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }, [])

  // ---------- просмотр медиа: отметки «уже смотрели» + навигация ----------

  // Пометить медиа просмотренным (sessionStorage персоны) и обновить рамки.
  const markSeen = (mediaId: string) => {
    const pid = currentIdRef.current
    if (!pid) return
    setViewed(markViewed(defaultStorage, pid, mediaId))
  }

  // «Перенести в ленту (инлайн-блок)»: закрыть просмотрщик и развернуть документ
  // инлайн-блоком под тайлом (механизм inlinePdfId); отметку сессии ставим —
  // документ действительно открыт. Прокидывается только инлайн-пригодным медиа.
  const handleMoveToFeed = () => {
    if (!viewer) return
    const id = viewer.id
    setInlinePdfId(id)
    closeViewer()
    markSeen(id)
  }

  // Стрелки viewer-модалки: wrap-around по ПОЛНОМУ списку медиа в порядке сетки.
  const viewerGo = useCallback(
    (delta: 1 | -1) => {
      if (!viewer || !person) return
      const list = person.media || []
      if (list.length <= 1) return
      const idx = list.findIndex((m) => m.id === viewer.id)
      if (idx === -1) return
      const next = list[shiftIndex(idx, delta, list.length)]
      setViewer(next)
      markSeen(next.id)
    },
    // markSeen опирается на refs и stable-сеттеры — в deps не нужен.
    [viewer, person],
  )

  // Стрелки инлайн-развёртки PDF: wrap-around по ПОДСПИСКУ инлайн-документов
  // (в порядке сетки); переключение сворачивает текущий блок и разворачивает
  // следующий — инлайн-блок рендерится за текущим документом.
  const inlineGo = useCallback(
    (delta: 1 | -1) => {
      if (!person) return
      const list = inlineNavList(person.media || [])
      if (list.length <= 1) return
      const idx = list.findIndex((m) => m.id === inlinePdfId)
      if (idx === -1) return
      const next = list[shiftIndex(idx, delta, list.length)]
      setInlinePdfId(next.id)
      markSeen(next.id)
    },
    [person, inlinePdfId],
  )

  // open / close / sync: смена персоны → flush предыдущей + view-режим;
  // тот же человек после перезапроса → поля только вне режима правки (черновик).
  useEffect(() => {
    const prevId = currentIdRef.current
    if (!person) {
      if (prevId) {
        if (!skipFlushRef.current && !personGone) void saveEditsNow()
      }
      skipFlushRef.current = false
      currentIdRef.current = null
      setEditing(false)
      setPhotoError(false)
      setPickerOpen(false)
      setConfirmDelete(false)
      setDeleting(false)
      closeViewer()
      setInlinePdfId(null)
      setViewed(new Set())
      return
    }
    if (prevId !== person.id) {
      if (prevId) {
        void saveEditsNow()
      }
      currentIdRef.current = person.id
      const f = toFields(person)
      fieldsRef.current = f
      setFields(f)
      lastSavedRef.current = trimFields(f)
      setEditing(false)
      setPhotoError(false)
      setPickerOpen(false)
      setConfirmDelete(false)
      setDeleting(false)
      closeViewer()
      setInlinePdfId(null)
      setViewed(loadViewed(defaultStorage, person.id))
    } else {
      setPhotoError(false)
      if (!editingRef.current) {
        const f = toFields(person)
        fieldsRef.current = f
        setFields(f)
        lastSavedRef.current = trimFields(f)
      }
    }
  }, [person, personGone, saveEditsNow])

  // Esc: viewer (первый Esc — свернуть fullscreen, второй — закрыть) → picker →
  // инлайн-PDF → выход из режима правки (лента не «закрывается»).
  // Стрелки: viewer открыт → листает полный список медиа; иначе при открытом
  // инлайн-PDF (и закрытом пикере) — подсписок инлайн-документов.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        // Стрелки в текстовых полях/селектах — движение курсора, не навигация.
        const ae = document.activeElement as HTMLElement | null
        const tag = ae?.tagName
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || ae?.isContentEditable) return
        const delta: 1 | -1 = e.key === 'ArrowRight' ? 1 : -1
        if (viewer) {
          e.preventDefault()
          viewerGo(delta)
          return
        }
        if (!pickerOpen && inlinePdfId) {
          e.preventDefault()
          inlineGo(delta)
        }
        return
      }
      if (e.key !== 'Escape') return
      if (viewer) {
        // Первый Esc сворачивает разворот на весь экран — модалка остаётся;
        // второй (и дальше) закрывает просмотрщик в существующем порядке.
        if (viewerFull) {
          setViewerFull(false)
          return
        }
        closeViewer()
        return
      }
      if (pickerOpen) {
        setPickerOpen(false)
        return
      }
      if (inlinePdfId) {
        setInlinePdfId(null)
        return
      }
      if (editing) {
        void saveEditsNow()
        setEditing(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [viewer, viewerFull, pickerOpen, inlinePdfId, editing, saveEditsNow, closeViewer, viewerGo, inlineGo])

  const updateField = (key: keyof DrawerFields, value: string) => {
    const next = { ...fieldsRef.current, [key]: value }
    fieldsRef.current = next
    setFields(next)
  }

  const updateGender = (value: string) => {
    const gender = value === 'm' || value === 'f' ? value : null
    const next: DrawerFields = { ...fieldsRef.current, gender }
    fieldsRef.current = next
    setFields(next)
  }

  // Аватар: файл устройства → сэмплированный JPEG → PATCH photo (немедленно).
  const handleArchiveClick = () => {
    if (pickerOpen) {
      setPickerOpen(false)
      return
    }
    const photos = photoFilter(person?.media)
    if (photos.length === 0) {
      showToast(t('feed.noPhotoInArchive'), 'info')
      return
    }
    setPickerOpen(true)
  }

  const handlePickPhoto = (m: Media) => {
    setPickerOpen(false)
    void (async () => {
      try {
        await api.updatePerson(person!.id, { photo: m.url ?? '' })
        setPhotoError(false)
        await onMutatedRef.current({})
        showToast(t('feed.photoUpdated'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const handleRemovePhoto = async () => {
    const id = currentIdRef.current
    if (!id) return
    try {
      await api.updatePerson(id, { photo: '' })
      setPhotoError(false)
      await onMutatedRef.current({})
      showToast(t('feed.photoRemoved'))
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }

  const onPhotoFile = (file: File | null) => {
    const id = currentIdRef.current
    if (!file || !id) return
    void (async () => {
      try {
        // Файл в медиа персоны, затем ставим его фото через PATCH (паритет drawer:
        // blob-URL не переживает перезагрузку, нужен постоянный адрес загруженного файла).
        const resp = await api.uploadMedia(id, file, { title: file.name, kind: 'photo' })
        const url = resp?.url ?? null
        if (!url) throw new Error(t('feed.serverNoUrl'))
        await api.updatePerson(id, {
          photo: url,
          // photo_alt — метаданные в БД (data-слой), намеренно не локализуется.
          photo_alt: (person?.name || '').trim() || 'Семейный портрет',
        })
        setPhotoError(false)
        await onMutatedRef.current({})
        showToast(t('feed.photoUploaded'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  // «+ Родитель / + Супруг / + Ребёнок» → POST /api/people в текущем дереве →
  // reload → фокус на нового (переключение ленты на него).
  const handleAddRelative = (type: RelativeType) => {
    if (!person) return
    const treeNow = treeRef.current
    const payload = relativePayloads(type, person.id, findSpouseId(person.id, treeNow.families))
    if (!payload) return
    if (treeNow.tree_id) payload.tree_id = treeNow.tree_id
    const idsBefore = new Set([
      ...treeNow.people.map((p) => p.id),
      ...(treeNow.isolated || []).map((p) => p.id),
    ])
    void (async () => {
      try {
        const created = await api.createPerson(payload)
        // Reload — чтобы новый человек попал в tree до переключения ленты на него.
        const newTree = await onMutatedRef.current({})
        const newId =
          created?.id ??
          [...(newTree?.people || []), ...(newTree?.isolated || [])]
            .map((p) => p.id)
            .find((id) => !idsBefore.has(id)) ??
          null
        if (newId && onOpenPerson) onOpenPerson(newId)
        else if (newId) await onMutatedRef.current({ focusId: newId })
        else showToast(t('feed.createdNoId'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  // Привязка/отвязка СУЩЕСТВУЮЩЕго супруга: семья создаётся/удаляется
  // (POST /api/people/{id}/families; DELETE /api/families/{id} — дельта 18.12.2026).
  // Немедленная мутация (вне черновика) — как «+ Родитель»; супруг виден в ленте.
  const handleLinkSpouse = (spouseIdTarget: string) => {
    if (!person || !spouseIdTarget) return
    void (async () => {
      try {
        await api.createFamily(person.id, { person_b: spouseIdTarget })
        await onMutatedRef.current({})
        showToast(t('feed.spouseAttached'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const handleUnlinkSpouse = (spouseIdTarget: string) => {
    if (!person || !spouseIdTarget) return
    const family = (tree.families || []).find(
      (f) =>
        (f.a === person.id && f.b === spouseIdTarget) ||
        (f.b === person.id && f.a === spouseIdTarget),
    )
    if (!family) return
    void (async () => {
      try {
        await api.deleteFamily(family.id)
        await onMutatedRef.current({})
        showToast(t('feed.spouseUnlinked'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  // D1 п.5: «Удалить человека» → ConfirmDialog (полное имя + число медиа).
  // Сам DELETE — только после подтверждения; skipFlush гасит autosave-flush по
  // удалённому id (PATCH по несуществующему дал бы 404).
  const handleDelete = () => {
    if (!person) return
    setConfirmDelete(true)
  }

  const confirmDeletePerson = async () => {
    if (!person || deleting) return
    setDeleting(true)
    try {
      await api.deletePerson(person.id)
      skipFlushRef.current = true
      setConfirmDelete(false)
      setEditing(false)
      onDeleted?.()
      showToast(t('feed.personDeleted'))
      await onMutatedRef.current({})
    } catch (err) {
      setDeleting(false)
      showToast(errMessage(err), 'error')
    }
  }

  const handleDeleteMedia = (m: Media) => {
    void (async () => {
      try {
        await api.deleteMedia(m.id)
        await onMutatedRef.current({})
        showToast(t('feed.mediaDeleted'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const onMediaFile = (files: FileList | null) => {
    if (!files || files.length === 0) return
    void (async () => {
      for (const file of Array.from(files)) {
        try {
          await api.uploadMedia(person!.id, file, {
            kind: file.type.startsWith('video/') ? 'video' : 'photo',
          })
        } catch (err) {
          showToast(t('feed.uploadFailed', { name: file.name, err: errMessage(err) }), 'error')
        }
      }
      await onMutatedRef.current({})
    })()
  }

  const handleAddLink = () => {
    const raw = window.prompt(t('feed.urlPrompt'), 'https://')
    const url = raw?.trim()
    if (!url) return
    void (async () => {
      try {
        await api.addMediaLink(person!.id, { url_or_path: url })
        await onMutatedRef.current({})
        showToast(t('feed.linkAdded'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  // Инлайн-PDF (same-origin /media/…) не модалится, а разворачивается
  // сворачиваемым блоком прямо в полотне карточки (как expand-блок).
  // Повторный клик по той же плитке сворачивает; по другой — переключает.
  const handleOpenMedia = (m: Media) => {
    if (isInlineMedia(m)) {
      // Разворачивание инлайн-PDF в полотне — тоже просмотр медиа (бейдж).
      if (inlinePdfId !== m.id) markSeen(m.id)
      setInlinePdfId((prev) => (prev === m.id ? null : m.id))
      return
    }
    markSeen(m.id)
    setViewer(m)
  }

  // «Сохранить»: применить черновик полей в БД и выйти из режима правки.
  const handleSave = () => {
    void saveEditsNow()
    setEditing(false)
  }

  // «Отмена»: откатить черновик полей к последнему сохранённому состоянию и
  // перезапросить дерево из БД (правки в БД не уходят).
  const handleCancel = () => {
    const baseline = { ...lastSavedRef.current }
    fieldsRef.current = baseline
    setFields(baseline)
    setEditing(false)
    void (async () => {
      try {
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  if (!person) {
    return (
      <div className="data-feed data-feed--empty">
        <div className="data-feed-empty-inner">
          <p className="data-feed-empty-title">{t('feed.choosePerson')}</p>
          <p className="data-feed-empty-hint">
            {t('feed.chooseHint')}
          </p>
        </div>
      </div>
    )
  }

  const spouseId = findSpouseId(person.id, tree.families)
  const spouseCands = spouseCandidates(person.id, tree.people, tree.parent_child, tree.isolated)
  const parentIds = (tree.parent_child || [])
    .filter((l) => l && l.child_id === person.id)
    .map((l) => l.parent_id)
  const childIds = (tree.parent_child || [])
    .filter((l) => l && l.parent_id === person.id)
    .map((l) => l.child_id)
  const mediaList = person.media || []
  // Инлайн-PDF, развёрнутый в полотне (inlinePdfId задаёт handleOpenMedia).
  const inlinePdfMedia =
    inlinePdfId != null ? (mediaList.find((m) => m.id === inlinePdfId) ?? null) : null
  // Подсписок инлайн-открываемых (same-origin PDF) — цикл стрелок инлайн-блока
  // в порядке сетки mediaList.
  const inlineDocs = inlineNavList(mediaList)
  const inlineIdx = inlinePdfId != null ? inlineDocs.findIndex((m) => m.id === inlinePdfId) : -1
  const inlinePdfUrl = inlinePdfMedia ? resolveMediaUrl(inlinePdfMedia.url) : null
  const inlinePdfTitle = inlinePdfMedia
    ? (inlinePdfMedia.title || '').trim() || kindTitle(inlinePdfMedia.kind, t)
    : ''
  const avatarUrl = resolveMediaUrl(person.photo)
  const showAvatar = Boolean(avatarUrl) && !photoError
  // Заголовок ленты: в режиме просмотра — серверный person.name (источник
  // истины display-строки; у legacy-записей name намеренно НЕ пересчитан
  // миграцией, и граф/список/drawer показывают его же — лента не должна
  // расходиться с ними). joinNameFields(fields) — локальный предпросмотр
  // черновика только во время правки. Край (осознанно не чиним по ревью):
  // при намеренной очистке всех 4 ФИО-полей в правке заголовок откатывается
  // к person.name, а не к «Без имени» — fallback tech-записи и fallback после
  // намеренной очистки здесь не различаются.
  const displayName = editing
    ? joinNameFields(fields) || person.name || t('data.untitled')
    : person.name || t('data.untitled')

  // Клик по родственнику переключает ленту на него (в режиме просмотра).
  const renderRel = (id: string, name: string) =>
    onOpenPerson ? (
      <button key={id} type="button" className="feed-rel-chip" onClick={() => onOpenPerson(id)}>
        {name}
      </button>
    ) : (
      <span key={id} className="feed-rel-chip">{name}</span>
    )

  return (
    <>
      <div className="feed-header">
        <div className="feed-header-main">
          <div className={`avatar-preview feed-avatar${showAvatar ? ' has-photo' : ''}`}>
            {showAvatar ? (
              <img src={avatarUrl!} alt={displayName} />
            ) : (
              <span className="avatar-preview-text">{displayName.charAt(0)}</span>
            )}
          </div>
          <div className="feed-header-text">
            <h2 className="feed-name">{displayName}</h2>
            {(fields.role || fields.years) && (
              <div className="feed-subtitle">
                {fields.role && <span>{fields.role}</span>}
                {fields.years && <span>{displayYears(fields.years)}</span>}
              </div>
            )}
            {/* Фича «копировать id»: person_id в шапке карточки — под именем
                и ролью/годами; вёрстка шапки (sticky flex) не ломается. */}
            <PersonIdBadge personId={person.id} />
          </div>
        </div>
        {editing ? (
          <div className="feed-header-actions">
            <button type="button" className="btn btn-sm btn-ghost" onClick={handleCancel}>
              {t('common.cancel')}
            </button>
            <button type="button" className="btn btn-sm btn-black" onClick={handleSave}>
              <CheckIcon /> {t('common.save')}
            </button>
          </div>
        ) : (
          <button
            type="button"
            className="btn btn-sm btn-outline feed-edit-toggle"
            onClick={() => setEditing(true)}
          >
            <EditIcon /> {t('feed.edit')}
          </button>
        )}
      </div>

      <div className="feed-body">
        {editing && (
          <div className="feed-edit-panel">
            <div className="feed-fields">
              {/* Дельта 20.12.2026: сплит ФИО на три поля + пояснение —
                  паритет PersonDrawer (быстрое редактирование в ленте). */}
              <div className="field-row">
                <div className="field">
                  <label htmlFor="feed-last-name">{t('feed.lastName')}</label>
                  <input
                    ref={lastNameRef}
                    id="feed-last-name"
                    className="input"
                    value={fields.last_name}
                    onChange={(e) => updateField('last_name', e.target.value)}
                    placeholder={t('feed.lastName')}
                  />
                </div>
                <div className="field">
                  <label htmlFor="feed-first-name">{t('feed.firstName')}</label>
                  <input
                    ref={firstNameRef}
                    id="feed-first-name"
                    className="input"
                    value={fields.first_name}
                    onChange={(e) => updateField('first_name', e.target.value)}
                    placeholder={t('feed.firstName')}
                  />
                </div>
              </div>
              <div className="field-row">
                <div className="field">
                  <label htmlFor="feed-middle-name">{t('feed.middleName')}</label>
                  <input
                    ref={middleNameRef}
                    id="feed-middle-name"
                    className="input"
                    value={fields.middle_name}
                    onChange={(e) => updateField('middle_name', e.target.value)}
                    placeholder={t('feed.middleName')}
                  />
                </div>
                <div className="field">
                  <label htmlFor="feed-name-note">{t('feed.nameNote')}</label>
                  <input
                    ref={nameNoteRef}
                    id="feed-name-note"
                    className="input"
                    value={fields.name_note}
                    onChange={(e) => updateField('name_note', e.target.value)}
                    placeholder={t('feed.nameNotePh')}
                  />
                </div>
              </div>
              <div className="field-row">
                <div className="field">
                  <label htmlFor="feed-role">{t('feed.role')}</label>
                  <input
                    ref={roleRef}
                    id="feed-role"
                    className="input"
                    value={fields.role}
                    onChange={(e) => updateField('role', e.target.value)}
                    placeholder={t('feed.rolePh')}
                  />
                </div>
                <div className="field">
                  <label htmlFor="feed-years">{t('feed.years')}</label>
                  <input
                    ref={yearsRef}
                    id="feed-years"
                    className="input"
                    value={fields.years}
                    onChange={(e) => updateField('years', e.target.value)}
                    placeholder={t('feed.yearsPh')}
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor="feed-gender">{t('feed.gender')}</label>
                <select
                  ref={genderRef}
                  id="feed-gender"
                  className="input"
                  value={fields.gender ?? ''}
                  onChange={(e) => updateGender(e.target.value)}
                >
                  <option value="">{t('feed.genderNone')}</option>
                  <option value="m">{t('feed.genderM')}</option>
                  <option value="f">{t('feed.genderF')}</option>
                </select>
              </div>
            </div>
            <div className="feed-edit-actions">
              <div className="avatar-actions">
                <button
                  type="button"
                  className="btn btn-sm btn-outline"
                  onClick={() => photoFileRef.current?.click()}
                >
                  {t('feed.uploadPhoto')}
                </button>
                <button type="button" className="btn btn-sm btn-outline" onClick={handleArchiveClick}>
                  {t('feed.fromArchive')}
                </button>
                {person.photo && (
                  <button type="button" className="btn btn-sm btn-ghost" onClick={handleRemovePhoto}>
                    {t('feed.removePhoto')}
                  </button>
                )}
              </div>
              <button
                type="button"
                className="btn btn-sm btn-ghost feed-delete-btn"
                onClick={handleDelete}
              >
                {t('feed.deletePerson')}
              </button>
            </div>
          </div>
        )}
        <input
          ref={photoFileRef}
          type="file"
          accept="image/*"
          className="file-input-hidden"
          onChange={(e) => {
            onPhotoFile(e.target.files?.[0] ?? null)
            e.target.value = ''
          }}
        />

        <div className="feed-block">
          <div className="feed-block-title">{t('feed.bioTitle')}</div>
          <BioBlocks personId={person?.id ?? null} editing={editing} />
        </div>
        <div className="feed-block">
          <div className="feed-block-title">{t('feed.relativesTitle')}</div>
          <div className="feed-relatives">
            <div className="feed-rel">
              <span className="feed-rel-label">{t('feed.parents')}</span>
              <span className="feed-rel-val">
                {parentIds.length
                  ? parentIds.map((id) => renderRel(id, personName(tree, id)))
                  : <span className="feed-rel-none">—</span>}
              </span>
            </div>
            <div className="feed-rel">
              <span className="feed-rel-label">{t('feed.spouse')}</span>
              <span className="feed-rel-val">
                {spouseId ? (
                  <>
                    {renderRel(spouseId, personName(tree, spouseId))}
                    {editing && (
                      <button
                        type="button"
                        className="feed-rel-unlink"
                        onClick={() => handleUnlinkSpouse(spouseId)}
                      >
                        {t('feed.unlink')}
                      </button>
                    )}
                  </>
                ) : (
                  <span className="feed-rel-none">—</span>
                )}
                {editing && (
                  <select
                    className="feed-spouse-select"
                    value=""
                    onChange={(e) => handleLinkSpouse(e.target.value)}
                  >
                    <option value="">{t('feed.attachExisting')}</option>
                    {spouseCands.map((p) => (
                      <option key={p.id} value={p.id}>
                        {(p.name || '').trim() || t('data.untitled')}
                      </option>
                    ))}
                  </select>
                )}
              </span>
            </div>
            <div className="feed-rel">
              <span className="feed-rel-label">{t('feed.children')}</span>
              <span className="feed-rel-val">
                {childIds.length
                  ? childIds.map((id) => renderRel(id, personName(tree, id)))
                  : <span className="feed-rel-none">—</span>}
              </span>
            </div>
          </div>
          {editing && (
            <div className="relatives-grid feed-rel-add">
              <button type="button" className="rel-btn" onClick={() => handleAddRelative('parent')}>
                {t('feed.addParent')}
              </button>
              <button type="button" className="rel-btn" onClick={() => handleAddRelative('spouse')}>
                {t('feed.addSpouse')}
              </button>
              <button type="button" className="rel-btn" onClick={() => handleAddRelative('child')}>
                {t('feed.addChild')}
              </button>
            </div>
          )}
        </div>

        <div className="feed-block">
          <div className="feed-block-title">{t('feed.mediaTitle')}</div>
          {mediaList.length > 0 ? (
            <div className="media-grid feed-media-grid">
              {mediaList.map((m) => (
                <FeedMediaTile
                  key={m.id}
                  m={m}
                  editable={editing}
                  seen={viewed.has(m.id)}
                  active={inlinePdfId === m.id || viewer?.id === m.id}
                  onActivate={() => handleOpenMedia(m)}
                  onDelete={() => handleDeleteMedia(m)}
                />
              ))}
            </div>
          ) : (
            <p className="media-empty">
              {editing ? t('feed.mediaEmptyEditable') : t('feed.mediaEmpty')}
            </p>
          )}
          {inlinePdfMedia && inlinePdfUrl && (
            <div className="feed-pdf-block">
              <div className="feed-pdf-block-head">
                <span className="feed-pdf-block-title">{inlinePdfTitle}</span>
                {inlineDocs.length > 1 && inlineIdx >= 0 && (
                  <span className="feed-pdf-inline-nav">
                    <button
                      type="button"
                      className="viewer-nav viewer-nav-inline viewer-nav-prev"
                      aria-label={t('media.prev')}
                      onClick={() => inlineGo(-1)}
                    >
                      ‹
                    </button>
                    <span className="viewer-counter">
                      {inlineIdx + 1} / {inlineDocs.length}
                    </span>
                    <button
                      type="button"
                      className="viewer-nav viewer-nav-inline viewer-nav-next"
                      aria-label={t('media.next')}
                      onClick={() => inlineGo(1)}
                    >
                      ›
                    </button>
                  </span>
                )}
                <button
                  type="button"
                  className="btn btn-sm btn-outline"
                  onClick={() => setInlinePdfId(null)}
                >
                  {t('feed.collapse')}
                </button>
              </div>
              <iframe className="feed-pdf-inline" src={inlinePdfUrl} title={inlinePdfTitle} />
            </div>
          )}
          {editing && (
            <div className="media-actions">
              <button
                type="button"
                className="btn btn-sm btn-outline"
                onClick={() => mediaFileRef.current?.click()}
              >
                {t('feed.uploadFiles')}
              </button>
              <button type="button" className="btn btn-sm btn-outline" onClick={handleAddLink}>
                {t('feed.addLink')}
              </button>
            </div>
          )}
          <input
            ref={mediaFileRef}
            type="file"
            multiple
            className="file-input-hidden"
            onChange={(e) => {
              onMediaFile(e.target.files)
              e.target.value = ''
            }}
          />
        </div>
      </div>

      {pickerOpen && (
        <FeedModal title={t('feed.choosePhoto')} onClose={() => setPickerOpen(false)}>
          <div className="modal-picker-grid">
            {photoFilter(person.media).map((m) => {
              const u = resolveMediaUrl(m.url)
              // vTitle — подпись плитки пикера (локальная переменная, не трансляция).
              const vTitle = (m.title || '').trim() || kindTitle(m.kind, t)
              return (
                <button
                  key={m.id}
                  type="button"
                  className="modal-picker-item"
                  onClick={() => handlePickPhoto(m)}
                >
                  {u ? <img src={u} alt={vTitle} /> : <KindIcon kind={m.kind} />}
                  <span>{vTitle}</span>
                </button>
              )
            })}
          </div>
        </FeedModal>
      )}

      {viewer &&
        (() => {
          const u = resolveMediaUrl(viewer.url)
          // vTitle — заголовок просмотрщика (локальная переменная, не трансляция).
          const vTitle = (viewer.title || '').trim() || kindTitle(viewer.kind, t)
          // Навигация просмотрщика: полный список медиа персоны в порядке сетки.
          const navList = person.media || []
          const navIdx = navList.findIndex((m) => m.id === viewer.id)
          const nav =
            navIdx >= 0 && navList.length > 1
              ? {
                  index: navIdx,
                  total: navList.length,
                  onPrev: () => viewerGo(-1),
                  onNext: () => viewerGo(1),
                }
              : undefined
          // Кнопка «перенести в ленту»: только для инлайн-пригодного медиа
          // (same-origin PDF — тот же критерий, что у инлайн-развёртки тайла).
          const canInline = Boolean(u) && isInlinePdf(u)
          // Картинка-документ (скан) в просмотрщике показываем как фото,
          // иначе doc проваливался бы в ветку «Открыть ссылку».
          if ((viewer.kind === 'photo' || isImageDoc(viewer)) && u)
            return (
              <FeedModal title={vTitle} bodyClass="modal-body-viewer"
                nav={nav}
                fullscreen={viewerFull}
                onToggleFullscreen={() => setViewerFull((v) => !v)}
                onRotateCw={() => rotateViewer(90)}
                onRotateCcw={() => rotateViewer(-90)}
                onMoveToFeed={canInline ? handleMoveToFeed : undefined}
                onClose={closeViewer}>
                <ViewerImageStage key={viewer.id} src={u} alt={vTitle} rot={viewerRot} />
              </FeedModal>
            )
          if (viewer.kind === 'video' && u)
            return (
              <FeedModal title={vTitle} bodyClass="modal-body-text"
                nav={nav}
                fullscreen={viewerFull}
                onToggleFullscreen={() => setViewerFull((v) => !v)}
                onMoveToFeed={canInline ? handleMoveToFeed : undefined}
                onClose={closeViewer}>
                <video className="modal-video" src={u} controls />
              </FeedModal>
            )
          if (viewer.kind === 'text' && u)
            return (
              <FeedModal title={vTitle} bodyClass="modal-body-text"
                nav={nav}
                fullscreen={viewerFull}
                onToggleFullscreen={() => setViewerFull((v) => !v)}
                onMoveToFeed={canInline ? handleMoveToFeed : undefined}
                onClose={closeViewer}>
                <ViewerText url={u} />
              </FeedModal>
            )
          if (u && isInlinePdf(u))
            return (
              <FeedModal title={vTitle} bodyClass="modal-body-pdf"
                nav={nav}
                fullscreen={viewerFull}
                onToggleFullscreen={() => setViewerFull((v) => !v)}
                onMoveToFeed={canInline ? handleMoveToFeed : undefined}
                onClose={closeViewer}>
                <iframe className="modal-pdf" src={u} title={vTitle} />
              </FeedModal>
            )
          if (u)
            return (
              <FeedModal title={vTitle} bodyClass="modal-body-text"
                nav={nav}
                fullscreen={viewerFull}
                onToggleFullscreen={() => setViewerFull((v) => !v)}
                onMoveToFeed={canInline ? handleMoveToFeed : undefined}
                onClose={closeViewer}>
                <a className="btn btn-black" href={u} target="_blank" rel="noopener noreferrer">
                  {t('feed.openLink')}
                </a>
              </FeedModal>
            )
          return null
        })()}

      {/* D1 п.5: подтверждение удаления человека — общий ConfirmDialog
          (полное имя + число медиа), паритет с drawer'ом. */}
      {confirmDelete && (
        <ConfirmDialog
          label={t('drawer.deletePersonLabel')}
          danger
          busy={deleting}
          text={
            <>
              {t('drawer.deletePersonText1', {
                name: (person.name || '').trim() || t('common.untitled'),
              })}
              {(person.media || []).length > 0 &&
                ` ${t('drawer.deleteMediaSent', { n: (person.media || []).length })}`}{' '}
              {t('drawer.deleteIrreversible')}
            </>
          }
          confirmLabel={t('common.delete')}
          onConfirm={confirmDeletePerson}
          onCancel={() => setConfirmDelete(false)}
        />
      )}
    </>
  )
}
