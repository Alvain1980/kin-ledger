// PersonDrawer.tsx — панель-редактор персоны. Перенос из legacy
// frontend/js/drawer.js + разметка index.html:68-127 + media.js/media-модалка.
//
// Паритет (утверждённая спека):
// - live-save PATCH диффом, debounce 500 мс против lastSaved (trim полей);
// - flush отложенного save ПЕРЕД сменой персоны и при close (иначе правки
//   исчезают: «печатаю → кликаю соседний кружок»);
// - sync после перезапроса дерева: поля — только если фокус не в текстовом
//   инпуте (isEditingText); avatar/media — всегда перерендерятся;
// - Esc: сначала закрывает верхний слой (viewer/picker), затем drawer;
// - удаление персоны — close без flush (PATCH по удалённому id дал бы 404).
//
// D1 (волна 2, P0): read-first модель — открытие карточки с графа = ПРОСМОТР
// (bio/медиа/источники/данные), кнопка «Править» в шапке переводит в режим
// правки; «Удалить»/«Сохранить» видны только в режиме правки; удаление —
// через общий ConfirmDialog с полным именем и числом медиа; закрытие edit'а с
// несохранёнными правками — через диалог подтверждения.

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import type { Family, Media, PersonWithMedia, TreeResponse, UpdateFamilyRequest } from '../api/types'
import * as api from '../api/people'
import { isImageDoc, isInlinePdf, resolveMediaUrl } from '../api/media'
import { defaultStorage, loadViewed, markViewed, shiftIndex, initialRotation, normalizeRotation, setSessionRotation } from '../mediaNav'
import BioBlocks from './BioBlocks'
import ConfirmDialog from './ConfirmDialog'
import PersonIdBadge from './PersonIdBadge'
import {
  collectDiff,
  currentParentId,
  END_REASONS,
  findSpouseId,
  joinNameFields,
  normalizeGender,
  orderToStr,
  parentCandidates,
  parentChangeAction,
  parentOptions,
  parseMarriageOrder,
  personName,
  photoFilter,
  relativePayloads,
  SAVE_DEBOUNCE_MS,
  spouseCandidates,
  trimFields,
  unionDraftFrom,
  unionDirty,
  type DrawerFields,
  type ParentRole,
  type RelativeType,
  type UnionDraft,
} from './drawerState'
import { errMessage, showToast } from './Toasts'
import { useLang, kindTitle } from '../i18n'
import { displayYears } from '../yearsDisplay'
import { ViewerImageStage } from './ViewerImageStage'

const SVG_PROPS = {
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.75,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const

function CloseIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" {...SVG_PROPS}>
      <line x1="18" y1="6" x2="6" y2="18" />
      <line x1="6" y1="6" x2="18" y2="18" />
    </svg>
  )
}

function ExpandIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" {...SVG_PROPS}>
      <polyline points="15 3 21 3 21 9" />
      <polyline points="9 21 3 21 3 15" />
      <line x1="21" y1="3" x2="14" y2="10" />
      <line x1="3" y1="21" x2="10" y2="14" />
    </svg>
  )
}

function ShrinkIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" {...SVG_PROPS}>
      <polyline points="4 14 10 14 10 20" />
      <polyline points="20 10 14 10 14 4" />
      <line x1="14" y1="10" x2="21" y2="3" />
      <line x1="3" y1="21" x2="10" y2="14" />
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

/** Модалка drawer'а (паритет legacy modal.js: клик по фону закрывает). */
function RotateIcon({ style }: { style?: { transform?: string } }) {
  const p = { width: 22, height: 22, viewBox: '0 0 24 24', ...SVG_PROPS, style }
  return (
    <svg {...p}>
      <path d="M21 12a9 9 0 1 1-3-6.7" />
      <polyline points="21 3 21 9 15 9" />
    </svg>
  )
}

function DrawerModal({
  title,
  bodyClass,
  onClose,
  nav,
  fullscreen,
  onToggleFullscreen,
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
  /** Поворот картинки по часовой стрелке на 90° (рендерится, если проп передан). */
  onRotateCw?: () => void
  /** Поворот картинки против часовой стрелки на 90° (рендерится, если проп передан). */
  onRotateCcw?: () => void
  children: ReactNode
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
              <CloseIcon />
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

function MediaTile({
  m,
  seen,
  active,
  onActivate,
  onDelete,
}: {
  m: Media
  /** Медиа уже смотрели в этой сессии — зелёная рамка. */
  seen: boolean
  /** Медиа открыто прямо сейчас — красная рамка (перекрывает seen). */
  active: boolean
  onActivate: () => void
  /** Удалить медиа (крестик на плитке). D1: не передётся в режиме просмотра —
   *  мутации только в режиме правки. */
  onDelete?: () => void
}) {
  // UX-2 (legacy): битое фото → иконка, не битая картинка.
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
      {onDelete && (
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

// UnionDraft / orderToStr / orderDirty / END_REASONS — общие хелперы в
// drawerState.ts (дельта 26.12.2026: те же хелперы использует боковая
// карточка союза UnionCard).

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

export interface PersonDrawerProps {
  tree: TreeResponse
  /** Выбранная персона (null — drawer закрыт). */
  person: PersonWithMedia | null
  /**
   * Перезапрос /api/tree после любой мутации; возвращает новое дерево
   * (нужно для диффа нового id при создании родственника). focusId →
   * открыть drawer созданной персоны.
   */
  onMutated: (opts?: { focusId?: string }) => Promise<TreeResponse | null>
  /** Закрытие (selectedId → null). */
  onClose: () => void
  /**
   * Персона исчезла из дерева (внешняя мутация: удаление в другой вкладке /
   * MCP): selectedId задан, но person === null. Закрытие при этом ТИХОЕ
   * (flush:false, паритет legacy sync(null)): flush по удалённому id дал бы
   * 404-тост (ревью 12.12 F4).
   */
  personGone?: boolean
}

export default function PersonDrawer({
  tree,
  person,
  onMutated,
  onClose,
  personGone = false,
}: PersonDrawerProps) {
  const { t } = useLang()
  const [fields, setFields] = useState<DrawerFields>(EMPTY_FIELDS)
  const [heading, setHeading] = useState('')
  const [photoError, setPhotoError] = useState(false)
  const [pickerOpen, setPickerOpen] = useState(false)
  const [viewer, setViewer] = useState<Media | null>(null)
  // Разворот просмотрщика на весь экран. Живёт в родителе (не в модалке), чтобы
  // Esc-логика была в одном месте; при листании стрелками сохраняется, сбрасывается
  // при закрытии просмотрщика (closeViewer) и смене персоны.
  const [viewerFull, setViewerFull] = useState(false)
  // Поворот картинки просмотрщика на 90° (кнопки ↻/↺ в шапке). При смене медиа
  // восстанавливается из сессийного Map / записи медиа (персист ручного поворота,
  // дельта 20.12.2026) — у каждой картинки своя ориентация. Вписанность и
  // pan/zoom живёт в ViewerImageStage.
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
  // Единая точка закрытия просмотрщика: модалка + сброс разворота.
  const closeViewer = useCallback(() => {
    setViewer(null)
    setViewerFull(false)
  }, [])
  // Просмотренные медиа текущей персоны: ключ sessionStorage ft.viewed.<personId>
  // (рамка «уже смотрели» на тайлах + счётчик просмотрщика).
  const [viewed, setViewed] = useState<Set<string>>(new Set())
  // Мать/Отец: значения селектов — НЕ live-save дифф, а немеданные мутации
  // (POST/DELETE parent). Держим их локально: оптимистично ставим выбранное,
  // при ошибке откатываем к текущему значению дерева, при успехе синхронизируем
  // из перезагруженного дерева (эффект open/close/sync ниже).
  const [parentSel, setParentSel] = useState<{ mother: string; father: string }>({
    mother: '',
    father: '',
  })
  // Союзы/браки персоны (дельта 18.12.2026): черновики дат/причины/note по
  // семей-идентификатору. Immediate-save по кнопке «Сохранить» (PATCH
  // /api/families/{id}), не live-дифф полей персоны. Сбрасываются при смене
  // персоны и при успешном сохранении.
  const [unionDrafts, setUnionDrafts] = useState<Record<string, UnionDraft>>({})
  // D1 (волна 2, P0): read-first модель. Открытие карточки = ПРОСМОТР (bio,
  // медиа, источники); кнопка «Править» в шапке переводит в режим правки,
  // только в нём видны «Удалить»/«Сохранить». Сбрасывается при смене персоны.
  const [editing, setEditing] = useState(false)
  // Диалоги подтверждения (общий ConfirmDialog): удаление персоны и закрытие
  // edit-режима с несохранёнными изменениями. busy — запрос в полёте.
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [confirmClose, setConfirmClose] = useState(false)
  const [deleting, setDeleting] = useState(false)
  useEffect(() => {
    setUnionDrafts({})
    setEditing(false)
    setConfirmDelete(false)
    setConfirmClose(false)
    setDeleting(false)
  }, [person?.id])

  const fieldsRef = useRef<DrawerFields>(EMPTY_FIELDS)
  const lastSavedRef = useRef<DrawerFields>(EMPTY_FIELDS)
  const currentIdRef = useRef<string | null>(null)
  const saveTimerRef = useRef<number | null>(null)
  // close без flush: удаление персоны / кнопка «Сохранить» (flush:false, legacy).
  const skipFlushRef = useRef(false)
  // Мать/Отец: ключи `${personId}:${role}` активных запросов привязки. Пока
  // запрос в полёте, sync-эффект НЕ перетирает оптимистичное значение селекта
  // (иначе параллельный перезапрос дерева «щёлкнул» бы его назад).
  const parentInFlightRef = useRef<Set<string>>(new Set())
  const onMutatedRef = useRef(onMutated)
  const treeRef = useRef(tree)
  useEffect(() => {
    onMutatedRef.current = onMutated
    treeRef.current = tree
  })

  const lastNameRef = useRef<HTMLInputElement>(null)
  const firstNameRef = useRef<HTMLInputElement>(null)
  const middleNameRef = useRef<HTMLInputElement>(null)
  const nameNoteRef = useRef<HTMLInputElement>(null)
  const roleRef = useRef<HTMLInputElement>(null)
  const yearsRef = useRef<HTMLInputElement>(null)
  const genderRef = useRef<HTMLSelectElement>(null)
  const motherRef = useRef<HTMLSelectElement>(null)
  const fatherRef = useRef<HTMLSelectElement>(null)
  const photoFileRef = useRef<HTMLInputElement>(null)
  const mediaFileRef = useRef<HTMLInputElement>(null)

  const clearTimer = () => {
    if (saveTimerRef.current !== null) {
      window.clearTimeout(saveTimerRef.current)
      saveTimerRef.current = null
    }
  }

  // live-save: id/поля/lastSaved читаем из refs СИНХРОННО до первого await —
  // flush при смене персоны ловит старые значения (паритет legacy ВАЖНО-1).
  const saveEditsNow = useCallback(async () => {
    const id = currentIdRef.current
    if (!id) return
    const diff = collectDiff(fieldsRef.current, lastSavedRef.current)
    if (Object.keys(diff).length === 0) return
    try {
      await api.updatePerson(id, diff)
      // Ревью 12.12 F2: если за время запроса текущая персона сменилась — не
      // мержить чужой дифф в lastSaved новой персоны (загрязнил бы его) и не
      // трогать её heading. Перезапрос дерева при этом выполняется: данные
      // изменились на сервере.
      if (currentIdRef.current === id) {
        lastSavedRef.current = { ...lastSavedRef.current, ...diff }
        setHeading(joinNameFields(fieldsRef.current))
      }
      await onMutatedRef.current({})
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }, [])

  const scheduleSave = useCallback(() => {
    clearTimer()
    saveTimerRef.current = window.setTimeout(() => {
      saveTimerRef.current = null
      void saveEditsNow()
    }, SAVE_DEBOUNCE_MS)
  }, [saveEditsNow])

  // Фокус в одном из ФИО-полей/роли/годов или в select пола / родительских
  // селектов (legacy isEditingText, расширено селектами «Мать»/«Отец»).
  const isEditingText = useCallback(() => {
    const a = document.activeElement
    return (
      a === lastNameRef.current ||
      a === firstNameRef.current ||
      a === middleNameRef.current ||
      a === nameNoteRef.current ||
      a === roleRef.current ||
      a === yearsRef.current ||
      a === genderRef.current ||
      a === motherRef.current ||
      a === fatherRef.current
    )
  }, [])

  // open / close / sync. person — новая ссылка после КАЖДОГО перезапроса дерева.
  useEffect(() => {
    const prevId = currentIdRef.current
    // Мать/Отец: синхронизация селектов из текущих рёбер дерева. Успешная
    // мутация приводит к перезапросу → новая ссылка person → подхватываем
    // свежее значение. Роли с активным запросом не трогаем (in-flight guard).
    // person === null (drawer закрыт) → сброс.
    if (person) {
      const t = treeRef.current
      const inflight = parentInFlightRef.current
      setParentSel((cur) => ({
        mother: inflight.has(`${person.id}:mother`)
          ? cur.mother
          : currentParentId(person.id, 'mother', t.people, t.parent_child) ?? '',
        father: inflight.has(`${person.id}:father`)
          ? cur.father
          : currentParentId(person.id, 'father', t.people, t.parent_child) ?? '',
      }))
    } else {
      setParentSel({ mother: '', father: '' })
    }
    if (!person) {
      if (prevId) {
        clearTimer()
        // Тихое закрытие при исчезновении персоны из дерева (F4): flush по
        // удалённому id вернул бы 404-тост; паритет legacy sync(null).
        if (!skipFlushRef.current && !personGone) void saveEditsNow()
      }
      skipFlushRef.current = false
      currentIdRef.current = null
      setPhotoError(false)
      setPickerOpen(false)
      closeViewer()
      setViewed(new Set())
      return
    }
    if (prevId !== person.id) {
      // Смена персоны: СНАЧАЛА flush отложенного save предыдущей.
      if (prevId) {
        clearTimer()
        void saveEditsNow()
      }
      currentIdRef.current = person.id
      const f = toFields(person)
      fieldsRef.current = f
      setFields(f)
      lastSavedRef.current = trimFields(f)
      setHeading(person.name)
      setPhotoError(false)
      setPickerOpen(false)
      closeViewer()
      setViewed(loadViewed(defaultStorage, person.id))
    } else {
      // Та же персона, дерево перезапрошено: avatar/media перерендерятся
      // (свежий img сбрасывает error-fallback), поля — только вне фокуса.
      setPhotoError(false)
      // Ревью 12.12 F1: если debounce-таймер ещё pending — НЕ сбрасываем
      // поля/lastSaved: pending-таймер сохранит правки пользователя; сброс
      // стёр бы их и инпут визуально откатился к серверным значениям
      // (окно data-loss при мутации без focusId в пределах debounce).
      if (!isEditingText() && saveTimerRef.current === null) {
        const f = toFields(person)
        fieldsRef.current = f
        setFields(f)
        lastSavedRef.current = trimFields(f)
        setHeading(person.name)
      }
    }
  }, [person, personGone, isEditingText, saveEditsNow])

  // ---------- просмотр медиа: отметки «уже смотрели» + навигация ----------

  // Пометить медиа просмотренным (sessionStorage персоны) и обновить рамки.
  const markSeen = (mediaId: string) => {
    const pid = currentIdRef.current
    if (!pid) return
    setViewed(markViewed(defaultStorage, pid, mediaId))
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

  // Esc: верхний слой (viewer — первый Esc сворачивает fullscreen, второй
  // закрывает; затем picker), затем drawer.
  // Стрелки при открытом viewer листают полный список медиа.
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
        // Стрелки в полях/селектах drawer'а — движение курсора, не навигация.
        if (!viewer || isEditingText()) return
        e.preventDefault()
        viewerGo(e.key === 'ArrowRight' ? 1 : -1)
        return
      }
      if (e.key !== 'Escape' || !currentIdRef.current) return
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
      // D1 п.4: закрытие через requestClose — в edit-режиме с несохранёнными
      // правками откроется диалог подтверждения вместо тихого close.
      requestCloseRef.current()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [viewer, viewerFull, pickerOpen, onClose, closeViewer, viewerGo, isEditingText])

  // Unmount: таймер отменяем (уход со страницы, flush не нужен).
  useEffect(() => () => clearTimer(), [])

  const updateField = (key: keyof DrawerFields, value: string) => {
    const next = { ...fieldsRef.current, [key]: value }
    fieldsRef.current = next
    setFields(next)
    scheduleSave()
  }

  // Пол: select «Не указан»/«Мужской»/«Женский»; '' (Не указан) → null.
  const updateGender = (value: string) => {
    const gender = value === 'm' || value === 'f' ? value : null
    const next: DrawerFields = { ...fieldsRef.current, gender }
    fieldsRef.current = next
    setFields(next)
    scheduleSave()
  }

  // ---------- Мать / Отец (привязка существующего человека как родителя) ----------
  // Это НЕ live-save дифф: select отправляет немедленную мутацию
  // (POST/DELETE /api/people/{id}/parents). Значение оптимистичное; ошибка
  // (400/404/сеть) → тост + откат, успех → перезапрос дерева (onMutated) —
  // граф перестраивается, эффект sync подхватывает новые рёбра.
  // Пустая опция '' = снять привязку (DELETE идемпотентен); смена одного
  // родителя на другого = replace (сначала remove старого, потом add нового —
  // иначе на время двух запросов у ребёнка было бы два родителя одной роли).

  const handleParentChange = (role: ParentRole, value: string) => {
    const p = person
    if (!p) return
    const setSel = (v: string) => setParentSel((cur) => ({ ...cur, [role]: v }))
    setSel(value)
    const t = treeRef.current
    const currentId = currentParentId(p.id, role, t.people, t.parent_child)
    const action = parentChangeAction(currentId, value)
    if (!action) {
      // Без изменений (выбрали текущее / пусто при отсутствии привязки):
      // запрос не нужен, селект конвергирует к текущему значению.
      setSel(currentId ?? '')
      return
    }
    void (async () => {
      const key = `${p.id}:${role}`
      parentInFlightRef.current.add(key)
      try {
        if (action.kind === 'add') {
          await api.addParent(p.id, action.parentId)
        } else if (action.kind === 'remove') {
          await api.removeParent(p.id, action.parentId)
        } else {
          // replace: сначала снимаем старого, затем ставим нового.
          await api.removeParent(p.id, action.removeId)
          await api.addParent(p.id, action.addId)
        }
        // Успех: снимаем guard ДО перезапроса — sync-эффект нового дерева
        // подхватит актуальное значение селекта (оптимистичное уже равно ему).
        parentInFlightRef.current.delete(key)
        await onMutatedRef.current({})
      } catch (err) {
        parentInFlightRef.current.delete(key)
        showToast(errMessage(err), 'error')
        // Откат (паритет F2 saveEditsNow): только если drawer всё ещё показывает
        // этого человека — иначе sync-эффект новой персоны уже всё установил.
        if (currentIdRef.current === p.id) {
          if (action.kind === 'replace') {
            // remove мог уже успеть — откат по устаревшему дереву соврал бы;
            // конвергируем к правде сервера перезапросом.
            await onMutatedRef.current({})
          } else {
            const cur = treeRef.current
            setSel(currentParentId(p.id, role, cur.people, cur.parent_child) ?? '')
          }
        }
      }
    })()
  }

  // ---------- аватар ----------

  const handleArchiveClick = () => {
    if (!person) return
    if (photoFilter(person.media).length === 0) {
      showToast(t('drawer.noPhotoYet'))
      return
    }
    setPickerOpen(true)
  }

  const handlePickPhoto = (m: Media) => {
    if (!person) return
    setPickerOpen(false)
    void (async () => {
      try {
        await api.updatePerson(person.id, {
          photo: m.url,
          // photo_alt — метаданные в БД (не UI-строка): имя человека остаётся ru.
          photo_alt: (m.title || '').trim() || (person.name || '').trim() || 'Семейный портрет',
        })
        showToast(t('drawer.photoUpdated'))
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const handleRemovePhoto = () => {
    if (!person) return
    void (async () => {
      try {
        await api.updatePerson(person.id, { photo: null, photo_alt: null })
        showToast(t('drawer.photoRemoved'))
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const onPhotoFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files && e.target.files[0]
    e.target.value = ''
    if (!file || !person) return
    void (async () => {
      try {
        // Файл в медиа персоны, затем его ставим фото через PATCH (legacy).
        const resp = await api.uploadMedia(person.id, file, { title: file.name, kind: 'photo' })
        const url = resp?.url ?? null
        if (!url) throw new Error(t('drawer.serverNoUrl'))
        await api.updatePerson(person.id, {
          photo: url,
          photo_alt: (person.name || '').trim() || 'Семейный портрет',
        })
        showToast(t('drawer.photoUploaded'))
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  // ---------- родственники (POST /api/people) ----------

  // Синхронный гард реентри (зеркало UnionCard.pendingRef, qa 26.12 A3):
  // state-гарда здесь нет вовсе, и два клика по «+ Родитель/+ Супруг/
  // + Ребёнок», диспатченных синхронно в один тик, создают две персоны.
  const addingRelativeRef = useRef(false)

  const handleAddRelative = (type: RelativeType) => {
    if (!person) return
    if (addingRelativeRef.current) return
    const treeNow = treeRef.current
    const payload = relativePayloads(type, person.id, findSpouseId(person.id, treeNow.families))
    if (!payload) return
    // Флаг ставится ПОСЛЕ проверки payload: null-payload (сейчас недостижим —
    // RelativeType юнион из трёх литералов) не должен залипать рефом
    // (ревью 26.12 advisory 1).
    addingRelativeRef.current = true
    // Новый родственник обязан попасть в ТО ЖЕ дерево, что и редактируемая
    // персона: без tree_id бэк засадил его в первое дерево по умолчанию
    // (макро-уровень «одна БД → много деревьев»).
    if (treeNow.tree_id) payload.tree_id = treeNow.tree_id
    const idsBefore = new Set(treeNow.people.map((p) => p.id))
    void (async () => {
      try {
        const created = await api.createPerson(payload)
        let newId: string | null = created?.id ?? null
        if (!newId) {
          // Фолбэк (legacy): новый id диффом дерева до/после.
          const newTree = await onMutatedRef.current({})
          newId = (newTree?.people || []).map((p) => p.id).find((id) => !idsBefore.has(id)) ?? null
        }
        if (newId) {
          await onMutatedRef.current({ focusId: newId })
        } else {
          showToast(t('drawer.createdNoId'))
        }
      } catch (err) {
        showToast(errMessage(err), 'error')
      } finally {
        addingRelativeRef.current = false
      }
    })()
  }

  // ---------- удаление / сохранение ----------

  // ---------- союзы/браки (PATCH/DELETE /api/families/{id}, POST …/families) ----------

  /** Черновик семьи: локальные правки или текущие значения из дерева. */
  const unionDraftFor = (f: Family): UnionDraft => unionDrafts[f.id] ?? unionDraftFrom(f)

  const setUnionField = (f: Family, key: keyof UnionDraft, value: string) => {
    setUnionDrafts((prev) => ({ ...prev, [f.id]: { ...unionDraftFor(f), [key]: value } }))
  }

  /** Сохранить период союза: PATCH только изменённых полей (None — не шлём). */
  const saveUnion = (f: Family) => {
    const d = unionDrafts[f.id]
    if (!d) return
    const patch: UpdateFamilyRequest = {}
    if (d.marriage_date !== f.marriage_date) patch.marriage_date = d.marriage_date
    if (d.end_date !== f.end_date) patch.end_date = d.end_date
    if (d.end_reason !== f.end_reason) {
      patch.end_reason = d.end_reason as Family['end_reason']
    }
    if (d.note !== f.note) patch.note = d.note
    // Персонные номера: валидация «целое ≥ 1» и PATCH — для каждого поля
    // независимо (тост при невалидном значении любого из полей).
    for (const key of ['marriage_order_a', 'marriage_order_b'] as const) {
      const saved = key === 'marriage_order_a' ? f.marriage_order_a : f.marriage_order_b
      if (d[key] !== orderToStr(saved)) {
        const { value, invalid } = parseMarriageOrder(d[key])
        if (invalid) {
          showToast(t('drawer.marriageOrderInvalid'), 'error')
          return
        }
        if (value !== null) patch[key] = value
        // Пустая строка: сброс в «неизвестен» через API не поддерживается
        // (PATCH None-поля не трогает) — поле остаётся без изменений.
      }
    }
    if (Object.keys(patch).length === 0) return
    void (async () => {
      try {
        await api.updateFamily(f.id, patch)
        setUnionDrafts((prev) => {
          const next = { ...prev }
          delete next[f.id]
          return next
        })
        await onMutatedRef.current({})
        showToast(t('drawer.unionSaved'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  /** Удалить семью (parity MCP remove_family). */
  const removeUnion = (f: Family) => {
    const partnerId = f.a === person?.id ? f.b : f.a
    const partnerName = personName(tree, partnerId)
    void (async () => {
      if (
        !window.confirm(
          t('drawer.unionDeleteConfirm', { partner: partnerName }),
        )
      ) {
        return
      }
      try {
        await api.deleteFamily(f.id)
        await onMutatedRef.current({})
        showToast(t('drawer.unionDeleted'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  // ---------- D1 (волна 2, P0): read-first — проверка «грязных» правок ----------

  /** Черновик союза отличается от сохранённых значений (проверка диалога). */
  const unionDraftDirty = (f: Family): boolean => {
    const d = unionDrafts[f.id]
    if (!d) return false
    return unionDirty(d, f)
  }

  /** Есть ли несохранённые изменения: дифф полей персоны (черновик debounce
   *  против последнего сохранённого снапшота) либо черновик союза. */
  const hasUnsavedChanges = (): boolean => {
    if (!person) return false
    if (Object.keys(collectDiff(fieldsRef.current, lastSavedRef.current)).length > 0) return true
    return (tree.families || []).some(
      (f) => f && (f.a === person.id || f.b === person.id) && unionDraftDirty(f),
    )
  }

  /** Закрытие (X / Esc): режим просмотра закрывается сразу; в режиме правки с
   *  несохранёнными изменениями — диалог «Закрыть без сохранения?» (D1 п.4). */
  const requestClose = () => {
    if (editing && hasUnsavedChanges()) {
      setConfirmClose(true)
      return
    }
    onClose()
  }
  // Esc-обработчик (window-слушатель) вызывает через ref — без переподписки
  // эффекта на каждый рендер.
  const requestCloseRef = useRef(requestClose)
  requestCloseRef.current = requestClose

  /** Привязать существующего человека как супруга: семья без дат (parity MCP add_family). */
  const handleLinkSpouse = (spouseIdTarget: string) => {
    if (!person || !spouseIdTarget) return
    void (async () => {
      try {
        await api.createFamily(person.id, { person_b: spouseIdTarget })
        await onMutatedRef.current({})
        showToast(t('drawer.spouseAttached'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  // D1 п.3: «Удалить» открывает диалог подтверждения с ПОЛНЫМ именем персоны
  // и числом медиа (без дублирования строк — общий ConfirmDialog); DELETE
  // уходит только после подтверждения.
  const handleDelete = () => {
    if (!person) return
    setConfirmDelete(true)
  }

  const confirmDeletePerson = () => {
    const pid = person?.id
    if (!pid || deleting) return
    setDeleting(true)
    void (async () => {
      try {
        await api.deletePerson(pid)
        skipFlushRef.current = true
        onClose()
        showToast(t('drawer.personDeleted'))
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      } finally {
        setDeleting(false)
        setConfirmDelete(false)
      }
    })()
  }

  // «Отмена» правки (D1): возврат в режим просмотра БЕЗ запроса к API — поля
  // восстанавливаются из сохранённого снапшота, черновики союзов и debounce
  // сбрасываются.
  const handleCancelEdit = () => {
    if (!person) return
    clearTimer()
    const f = toFields(person)
    fieldsRef.current = f
    setFields(f)
    lastSavedRef.current = trimFields(f)
    setHeading(person.name)
    setUnionDrafts({})
    setEditing(false)
  }

  // «Сохранить» = flush + close без повторного flush (legacy flush:false).
  const handleSaveClick = () => {
    clearTimer()
    void saveEditsNow()
    skipFlushRef.current = true
    onClose()
  }

  // ---------- медиа ----------

  const handleDeleteMedia = (m: Media) => {
    const title = (m.title || '').trim() || t('drawer.thisMedia')
    void (async () => {
      if (!window.confirm(t('drawer.deleteMediaConfirm', { title }))) return
      try {
        await api.deleteMedia(m.id)
        showToast(t('drawer.mediaDeleted'))
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const onMediaFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files && e.target.files[0]
    e.target.value = ''
    if (!file || !person) return
    void (async () => {
      try {
        await api.uploadMedia(person.id, file)
        showToast(t('drawer.fileUploaded'))
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const handleAddLink = () => {
    if (!person) return
    const url = window.prompt(t('drawer.linkPrompt'), 'https://')
    if (!url || !url.trim()) return
    void (async () => {
      try {
        await api.addMediaLink(person.id, { url_or_path: url.trim() })
        showToast(t('drawer.linkAdded'))
        await onMutatedRef.current({})
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  const handleOpenMedia = (m: Media) => {
    const url = resolveMediaUrl(m.url)
    if (!url) return
    if (m.kind === 'link') {
      // Открытие ссылки в новой вкладке — тоже просмотр медиа (бейдж).
      markSeen(m.id)
      window.open(url, '_blank', 'noopener')
      return
    }
    if (m.kind === 'doc' && !isImageDoc(m)) {
      // Скачивание НЕ-картинки-документа (pdf и пр.) — тоже просмотр медиа (бейдж).
      markSeen(m.id)
      const a = document.createElement('a')
      a.href = url
      a.download = (m.title || '').trim() || ''
      a.target = '_blank'
      a.rel = 'noopener'
      document.body.appendChild(a)
      a.click()
      a.remove()
      return
    }
    markSeen(m.id)
    setViewer(m)
  }

  // ---------- render ----------

  const open = person !== null
  // Содержимое на время exit-анимации — последняя известная персона.
  const lastPersonRef = useRef<PersonWithMedia | null>(null)
  if (person) lastPersonRef.current = person
  const shown = person ?? lastPersonRef.current
  if (!shown) return null

  const media = shown.media || []
  const photoUrl = shown.photo ? resolveMediaUrl(shown.photo) : null
  const showPhoto = Boolean(photoUrl) && !photoError
  const shownGender = normalizeGender(shown.gender)
  const genderBadge =
    shownGender === 'm' ? t('drawer.genderM') : shownGender === 'f' ? t('drawer.genderF') : null

  // Кандидаты «Мать»/«Отец»: поколение на один выше (включая супругов этого
  // уровня) + изолированные из tree.isolated (люди без рёбер в people не
  // входят — бэкенд-фильтр 12.12, поле isolated добавлено по запросу 13.12);
  // себя и потомков не предлагаем.
  // Текущее привязанное значение гарантированно видно в списке (parentOptions).
  const parentCands = parentCandidates(
    shown.id,
    tree.people,
    tree.parent_child,
    tree.families,
    tree.isolated,
  )
  // Союзы персоны: семьи, где она — партнёр (дельта 18.12.2026).
  const myFamilies = person
    ? (tree.families || []).filter((f) => f && (f.a === person.id || f.b === person.id))
    : []
  const spouseLinkCands = person
    ? spouseCandidates(person.id, tree.people, tree.parent_child, tree.isolated)
    : []

  // D1 п.1: дети персоны для режима просмотра — строки parent_child, где она
  // родитель; имена из people (изолированные/без имени отбрасываем).
  const childNames = person
    ? tree.parent_child
        .filter((pc) => pc.parent_id === person.id)
        .map((pc) => tree.people.find((p) => p.id === pc.child_id))
        .map((p) => (p ? (p.name || '').trim() : ''))
        .filter(Boolean)
    : []

  const motherOpts = parentOptions(
    currentParentId(shown.id, 'mother', tree.people, tree.parent_child),
    parentCands,
    tree.people,
  )
  const fatherOpts = parentOptions(
    currentParentId(shown.id, 'father', tree.people, tree.parent_child),
    parentCands,
    tree.people,
  )

  return (
    <>
      <aside
        className={open ? 'drawer open' : 'drawer'}
        aria-label={t('drawer.card')}
        aria-hidden={!open}
        inert={!open}
      >
        <div className="drawer-header">
          <div className="drawer-title-group">
            <h2 className="drawer-title">{heading.trim() || t('drawer.card')}</h2>
            {genderBadge && <span className="drawer-gender-badge">{genderBadge}</span>}
          </div>
          <div className="drawer-header-actions">
            {/* D1 п.1: «Править» — второстепенная кнопка в шапке, видна только
                в режиме просмотра (в режиме правки её место занимает «Отмена»
                в футере). */}
            {open && !editing && (
              <button
                className="btn btn-sm btn-outline drawer-edit-btn"
                type="button"
                onClick={() => setEditing(true)}
              >
                {t('drawer.edit')}
              </button>
            )}
            <button
              className="icon-btn"
              type="button"
              aria-label={t('drawer.closeCard')}
              onClick={requestClose}
            >
              <CloseIcon />
            </button>
          </div>
        </div>

        <div className="drawer-body">
          {/* Фича «копировать id»: person_id в самом верху панели — над
              аватаром и полями ФИО. Видна и в просмотре, и в правке (копирование
              из буфера — не мутация дерева). */}
          <PersonIdBadge personId={shown.id} />
          <div className="avatar-section">
            <div className={showPhoto ? 'avatar-preview has-photo' : 'avatar-preview'}>
              {showPhoto ? (
                <img
                  key={photoUrl ?? ''}
                  src={photoUrl!}
                  alt={(shown.photo_alt || '').trim() || (shown.name || '').trim() || t('drawer.portrait')}
                  onError={() => setPhotoError(true)}
                />
              ) : (
                <span className="avatar-preview-text">{(shown.name || '').trim() || t('drawer.noPhoto')}</span>
              )}
            </div>
            {/* D1 п.2: кнопки фото — мутация дерева, только в режиме правки. */}
            {editing && (
              <div className="avatar-actions">
                <button className="btn btn-outline btn-sm" type="button" onClick={() => photoFileRef.current?.click()}>
                  {t('drawer.uploadPhoto')}
                </button>
                <button className="btn btn-outline btn-sm" type="button" onClick={handleArchiveClick}>
                  {t('drawer.fromArchive')}
                </button>
                <button className="btn btn-ghost btn-sm" type="button" onClick={handleRemovePhoto}>
                  {t('drawer.removePhoto')}
                </button>
              </div>
            )}
          </div>

          {/* D1 п.2: поля — только в режиме правки; в просмотре — read-only
              view-info (имя, пол, родители, роль, годы). */}
          {editing ? (
            <>
              {/* Дельта 20.12.2026: единый инпут «Имя и фамилия» разбит на
                  три поля ФИО + опциональное пояснение (хвосты вида
                  «(урожд. Мельникова)»). Поля — источник истины; display-строку
                  name бэкенд пересобирает сам при сохранении. */}
              <div className="field-row">
                <div className="field">
                  <label htmlFor="drawer-input-last-name">{t('drawer.lastName')}</label>
                  <input
                    id="drawer-input-last-name"
                    ref={lastNameRef}
                    className="input"
                    type="text"
                    placeholder={t('drawer.lastNamePh')}
                    value={fields.last_name}
                    onChange={(e) => updateField('last_name', e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="drawer-input-first-name">{t('drawer.firstName')}</label>
                  <input
                    id="drawer-input-first-name"
                    ref={firstNameRef}
                    className="input"
                    type="text"
                    value={fields.first_name}
                    onChange={(e) => updateField('first_name', e.target.value)}
                  />
                </div>
              </div>
              <div className="field-row">
                <div className="field">
                  <label htmlFor="drawer-input-middle-name">{t('drawer.middleName')}</label>
                  <input
                    id="drawer-input-middle-name"
                    ref={middleNameRef}
                    className="input"
                    type="text"
                    value={fields.middle_name}
                    onChange={(e) => updateField('middle_name', e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="drawer-input-name-note">{t('drawer.nameNote')}</label>
                  <input
                    id="drawer-input-name-note"
                    ref={nameNoteRef}
                    className="input"
                    type="text"
                    placeholder={t('drawer.nameNotePh')}
                    value={fields.name_note}
                    onChange={(e) => updateField('name_note', e.target.value)}
                  />
                </div>
              </div>

              <div className="field">
                <label htmlFor="drawer-input-gender">{t('drawer.gender')}</label>
                <select
                  id="drawer-input-gender"
                  ref={genderRef}
                  className="input"
                  value={fields.gender ?? ''}
                  onChange={(e) => updateGender(e.target.value)}
                >
                  <option value="">{t('drawer.genderNone')}</option>
                  <option value="m">{t('drawer.genderM')}</option>
                  <option value="f">{t('drawer.genderF')}</option>
                </select>
              </div>

              <div className="field-row">
                <div className="field">
                  <label htmlFor="drawer-input-mother">{t('drawer.mother')}</label>
                  <select
                    id="drawer-input-mother"
                    ref={motherRef}
                    className="input"
                    value={parentSel.mother}
                    onChange={(e) => handleParentChange('mother', e.target.value)}
                  >
                    <option value="">{t('drawer.motherNone')}</option>
                    {motherOpts.map((p) => (
                      <option key={p.id} value={p.id}>
                        {(p.name || '').trim() || t('data.untitled')}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="field">
                  <label htmlFor="drawer-input-father">{t('drawer.father')}</label>
                  <select
                    id="drawer-input-father"
                    ref={fatherRef}
                    className="input"
                    value={parentSel.father}
                    onChange={(e) => handleParentChange('father', e.target.value)}
                  >
                    <option value="">{t('drawer.fatherNone')}</option>
                    {fatherOpts.map((p) => (
                      <option key={p.id} value={p.id}>
                        {(p.name || '').trim() || t('data.untitled')}
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              <div className="field-row">
                <div className="field">
                  <label htmlFor="drawer-input-role">{t('drawer.role')}</label>
                  <input
                    id="drawer-input-role"
                    ref={roleRef}
                    className="input"
                    type="text"
                    placeholder={t('drawer.rolePh')}
                    value={fields.role}
                    onChange={(e) => updateField('role', e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor="drawer-input-years">{t('drawer.years')}</label>
                  <input
                    id="drawer-input-years"
                    ref={yearsRef}
                    className="input"
                    type="text"
                    placeholder={t('drawer.yearsPh')}
                    value={fields.years}
                    onChange={(e) => updateField('years', e.target.value)}
                  />
                </div>
              </div>
            </>
          ) : (
            <div className="view-info">
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.fullName')}</span>
                <span className="view-info-value">{(shown.name || '').trim() || '—'}</span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.gender')}</span>
                <span className="view-info-value">{genderBadge ?? t('drawer.genderNone')}</span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.mother')}</span>
                <span className="view-info-value">
                  {(motherOpts.find((p) => p.id === parentSel.mother)?.name || '').trim() || '—'}
                </span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.father')}</span>
                <span className="view-info-value">
                  {(fatherOpts.find((p) => p.id === parentSel.father)?.name || '').trim() || '—'}
                </span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.children')}</span>
                <span className="view-info-value">
                  {childNames.length > 0 ? childNames.join(', ') : '—'}
                </span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.role')}</span>
                <span className="view-info-value">{(fields.role || '').trim() || '—'}</span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.years')}</span>
                <span className="view-info-value">{displayYears(fields.years || '') || '—'}</span>
              </div>
            </div>
          )}

          <div className="field">
            <label htmlFor="drawer-bio-blocks">{t('drawer.bioTitle')}</label>
            <div id="drawer-bio-blocks">
              {/* D1 п.6: bio-блоки следуют за режимом (view — только чтение). */}
              <BioBlocks personId={person?.id ?? null} editing={editing} />
            </div>
          </div>

          <div className="relatives-section">
            <span className="relatives-label">{t('drawer.unionsTitle')}</span>
            {myFamilies.length === 0 ? (
              <div className="union-empty">{t('drawer.unionsEmpty')}</div>
            ) : (
              myFamilies.map((f) => {
                const curId = person?.id ?? ''
                const partnerId = f.a === curId ? f.b : f.a
                const d = unionDraftFor(f)
                const dirty = unionDirty(d, f)
                return (
                  <div key={f.id} className="union-row">
                    {/* D1 п.2: в просмотре — имя партнёра и даты, контролы
                        редактирования скрыты. */}
                    {editing ? (
                      <>
                        <div className="union-head">
                          <span className="union-partner">{personName(tree, partnerId)}</span>
                          <button
                            className="btn btn-sm btn-ghost union-del"
                            type="button"
                            onClick={() => removeUnion(f)}
                          >
                            {t('common.delete')}
                          </button>
                        </div>
                        <div className="field-row">
                          <div className="field">
                            <label htmlFor={`drawer-union-${f.id}-marriage-date`}>{t('drawer.marriageDate')}</label>
                            <input
                              id={`drawer-union-${f.id}-marriage-date`}
                              className="input"
                              type="text"
                              placeholder={t('drawer.marriageDatePh')}
                              value={d.marriage_date}
                              onChange={(e) => setUnionField(f, 'marriage_date', e.target.value)}
                            />
                          </div>
                          <div className="field">
                            <label htmlFor={`drawer-union-${f.id}-end-date`}>{t('drawer.endDate')}</label>
                            <input
                              id={`drawer-union-${f.id}-end-date`}
                              className="input"
                              type="text"
                              placeholder={t('drawer.endDatePh')}
                              value={d.end_date}
                              onChange={(e) => setUnionField(f, 'end_date', e.target.value)}
                            />
                          </div>
                          <div className="field">
                            <label htmlFor={`drawer-union-${f.id}-end-reason`}>{t('drawer.endReason')}</label>
                            <select
                              id={`drawer-union-${f.id}-end-reason`}
                              className="input"
                              value={d.end_reason}
                              onChange={(e) => setUnionField(f, 'end_reason', e.target.value)}
                            >
                              {END_REASONS.map((r) => (
                                <option key={r.value} value={r.value}>
                                  {t(r.labelKey)}
                                </option>
                              ))}
                            </select>
                          </div>
                          {/* Персонные номера брака: ДВА поля — для партнёра a
                              и для партнёра b; лейбл несёт имя человека из
                              данных семьи (t() с плейсхолдером {name}), так
                              однозначно видно, ЧЕЙ это номер. */}
                          <div className="field">
                            <label htmlFor={`drawer-union-${f.id}-order-a`}>
                              {t('drawer.marriageOrderFor', { name: personName(tree, f.a) })}
                            </label>
                            <input
                              id={`drawer-union-${f.id}-order-a`}
                              className="input"
                              type="number"
                              min={1}
                              step={1}
                              placeholder={t('drawer.marriageOrderPh')}
                              value={d.marriage_order_a}
                              onChange={(e) =>
                                setUnionField(f, 'marriage_order_a', e.target.value)
                              }
                            />
                          </div>
                          <div className="field">
                            <label htmlFor={`drawer-union-${f.id}-order-b`}>
                              {t('drawer.marriageOrderFor', { name: personName(tree, f.b) })}
                            </label>
                            <input
                              id={`drawer-union-${f.id}-order-b`}
                              className="input"
                              type="number"
                              min={1}
                              step={1}
                              placeholder={t('drawer.marriageOrderPh')}
                              value={d.marriage_order_b}
                              onChange={(e) =>
                                setUnionField(f, 'marriage_order_b', e.target.value)
                              }
                            />
                          </div>
                        </div>
                        <div className="field">
                          <label htmlFor={`drawer-union-${f.id}-note`}>{t('drawer.note')}</label>
                          <input
                            id={`drawer-union-${f.id}-note`}
                            className="input"
                            type="text"
                            placeholder={t('drawer.notePh')}
                            value={d.note}
                            onChange={(e) => setUnionField(f, 'note', e.target.value)}
                          />
                        </div>
                        <button
                          className="btn btn-sm btn-outline union-save"
                          type="button"
                          disabled={!dirty}
                          onClick={() => saveUnion(f)}
                        >
                          {t('common.save')}
                        </button>
                      </>
                    ) : (
                      <>
                        <div className="union-head">
                          <span className="union-partner">{personName(tree, partnerId)}</span>
                        </div>
                        <div className="view-info-row">
                          <span className="view-info-label">{t('drawer.period')}</span>
                          <span className="view-info-value">
                            {f.marriage_date || f.end_date
                              ? `${f.marriage_date || '???'} — ${f.end_date || '?'}`
                              : t('drawer.periodNotSet')}
                          </span>
                        </div>
                      </>
                    )}
                  </div>
                )
              })
            )}
            {/* D1 п.2: привязка супруга — мутация, только в режиме правки. */}
            {editing && spouseLinkCands.length > 0 && (
              <div className="field">
                <label htmlFor="drawer-union-attach-spouse">{t('drawer.attachSpouse')}</label>
                <select
                  id="drawer-union-attach-spouse"
                  className="input"
                  value=""
                  onChange={(e) => handleLinkSpouse(e.target.value)}
                >
                  <option value="">{t('drawer.attachExisting')}</option>
                  {spouseLinkCands.map((p) => (
                    <option key={p.id} value={p.id}>
                      {(p.name || '').trim() || t('data.untitled')}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>

          {/* D1 п.2: «разрастить дерево» — мутация, только в режиме правки. */}
          {editing && (
            <div className="relatives-section">
              <span className="relatives-label">{t('drawer.growTitle')}</span>
              <div className="relatives-grid">
                <button className="rel-btn" type="button" onClick={() => handleAddRelative('parent')}>
                  {t('feed.addParent')}
                </button>
                <button className="rel-btn" type="button" onClick={() => handleAddRelative('spouse')}>
                  {t('drawer.addSpouse')}
                </button>
                <button className="rel-btn" type="button" onClick={() => handleAddRelative('child')}>
                  {t('feed.addChild')}
                </button>
              </div>
            </div>
          )}

          <div className="media-section">
            <span className="media-heading">
              {media.length > 0 ? t('drawer.mediaCount', { n: media.length }) : t('common.media')}
            </span>
            {media.length === 0 ? (
              <div className="media-empty">{t('drawer.mediaEmpty')}</div>
            ) : (
              <div className="media-grid">
                {media.map((m) => (
                  <MediaTile key={m.id} m={m} seen={viewed.has(m.id)} active={viewer?.id === m.id} onActivate={() => handleOpenMedia(m)} onDelete={editing ? () => handleDeleteMedia(m) : undefined} />
                ))}
              </div>
            )}
            {/* D1 п.2: загрузка/добавление медиа — мутация, только в правке.
                Сетка медиа видна и в просмотре (клик по плитке открывает
                просмотрщик — операция только для чтения). */}
            {editing && (
              <div className="media-actions">
                <button className="btn btn-outline btn-sm" type="button" onClick={() => mediaFileRef.current?.click()}>
                  {t('drawer.uploadFile')}
                </button>
                <button className="btn btn-outline btn-sm" type="button" onClick={handleAddLink}>
                  {t('drawer.byLink')}
                </button>
              </div>
            )}
          </div>
        </div>

        {/* D1 п.1: «Удалить»/«Сохранить»/«Отмена» — только в режиме правки;
            в просмотре карточка закрывается X/Esc. «Отмена» возвращает в
            режим просмотра БЕЗ запроса к API (handleCancelEdit). */}
        {editing && (
          <div className="drawer-footer">
            <button className="btn btn-ghost drawer-delete-btn" type="button" onClick={handleDelete}>
              {t('common.delete')}
            </button>
            <button className="btn btn-outline" type="button" onClick={handleCancelEdit}>
              {t('common.cancel')}
            </button>
            <button className="btn btn-black" type="button" onClick={handleSaveClick}>
              {t('common.save')}
            </button>
          </div>
        )}
      </aside>

      {/* Скрытые file-input'ы — только в режиме правки (acceptance D1: в DOM
          просмотра нет ни одного input/select/textarea). */}
      {editing && (
        <>
          <input ref={photoFileRef} type="file" className="file-input-hidden" accept="image/*" onChange={onPhotoFile} />
          <input ref={mediaFileRef} type="file" className="file-input-hidden" onChange={onMediaFile} />
        </>
      )}

      {/* D1 п.3: подтверждение удаления — полное имя персоны и число медиа;
          диалог общий с экраном «Данные» (ConfirmDialog). */}
      {confirmDelete && person && (
        <ConfirmDialog
          label={t('drawer.deletePersonLabel')}
          danger
          busy={deleting}
          text={
            <>
              {t('drawer.deletePersonText1', { name: (person.name || '').trim() || t('common.untitled') })}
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

      {/* D1 п.4: закрытие edit-режима с несохранёнными изменениями —
          flush откладывается, закрываем без сохранения по подтверждению. */}
      {confirmClose && (
        <ConfirmDialog
          label={t('drawer.closeUnsavedLabel')}
          danger
          text={t('drawer.closeUnsavedText')}
          confirmLabel={t('drawer.closeUnsavedConfirm')}
          onConfirm={() => {
            setConfirmClose(false)
            skipFlushRef.current = true
            onClose()
          }}
          onCancel={() => setConfirmClose(false)}
        />
      )}

      {pickerOpen && person && (
        <DrawerModal title={t('drawer.pickPhoto')} onClose={() => setPickerOpen(false)}>
          <div className="modal-picker-grid">
            {photoFilter(person.media).map((m) => (
              <button key={m.id} type="button" className="modal-picker-item" onClick={() => handlePickPhoto(m)}>
                <img src={resolveMediaUrl(m.url) ?? ''} alt={(m.title || '').trim() || t('common.photo')} />
              </button>
            ))}
          </div>
        </DrawerModal>
      )}

      {viewer &&
        (() => {
          const u = resolveMediaUrl(viewer.url)
          // vTitle — заголовок просмотрщика (локальный `t` здесь затенял бы хук i18n).
          const vTitle = (viewer.title || '').trim() || kindTitle(viewer.kind, t)
          const inlinePdf = isInlinePdf(u)
          // Поворот доступен картинкам: фото и картинка-документы (сканы).
          const canRotate = viewer.kind === 'photo' || isImageDoc(viewer)
          // Навигация просмотрщика: полный список медиа персоны в порядке сетки.
          const navList = media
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
          return (
            <DrawerModal
              title={vTitle}
              nav={nav}
              fullscreen={viewerFull}
              onToggleFullscreen={() => setViewerFull((v) => !v)}
              onRotateCw={canRotate ? () => rotateViewer(90) : undefined}
              onRotateCcw={canRotate ? () => rotateViewer(-90) : undefined}
              onClose={closeViewer}
              bodyClass={inlinePdf ? 'modal-body-pdf' : viewer.kind === 'text' ? 'modal-body-text' : viewer.kind === 'video' ? undefined : 'modal-body-viewer'}
            >
              {viewer.kind === 'video' ? (
                <video className="modal-video" controls preload="metadata" src={u ?? undefined} />
              ) : viewer.kind === 'text' ? (
                <ViewerText url={u ?? ''} />
              ) : inlinePdf ? (
                <iframe className="modal-pdf" src={u ?? ''} title={vTitle} />
              ) : (
                <ViewerImageStage key={viewer.id} src={u ?? ''} alt={vTitle} rot={viewerRot} />
              )}
            </DrawerModal>
          )
        })()}
    </>
  )
}
