// UnionCard.tsx — боковая карточка союза (решение владельца 26.12.2026): клик
// по union-узлу в графе ОТКРЫВАЕТ карточку союза. Состояние выбора живёт в App
// (единый источник — MermaidGraph лишь сообщает клик через проп onUnionSelect);
// между графом и карточкой — сплиттер (role="separator", стрелки ±16px),
// ширина персистится в localStorage ('familytree.union-card-width' — конвенция
// ключей DataScreen-сайಡბარа 'familytree.data-sidebar-width').
//
// Read-first (паттерн D1 PersonDrawer): открытие = ПРОСМОТР (период/причина/
// номера/пометка — только чтение), «Править» переводит в режим правки.
// Сохранение — PATCH /api/families/{id} только изменёнными полями (None не
// шлём — PATCH-семантика проекта); персонные номера валидируются «целое ≥ 1»
// (тост drawer.marriageOrderInvalid; разбор — drawerState.parseMarriageOrder).
// Имена супругов — кнопки, открывающие дровер персоны (существующий путь App
// onOpenPerson). Dirty-логика: «Сохранить» disabled при равных значениях.
// На мобильном — full-screen sheet (паттерн M2: @media max-width:767px в
// app.css; сплиттер скрыт).

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import type {
  CreatePersonRequest,
  Family,
  TreeResponse,
  UpdateFamilyRequest,
} from '../api/types'
import * as api from '../api/people'
import {
  END_REASONS,
  orderToStr,
  parseMarriageOrder,
  personName,
  unionDraftFrom,
  unionDirty,
  type UnionDraft,
} from './drawerState'
import { errMessage, showToast } from './Toasts'
import { useLang } from '../i18n'

// Ширина карточки: clamp + дефолт + ключ localStorage (конвенция 'familytree.*').
const UNION_CARD_MIN = 280
const UNION_CARD_MAX = 720
const UNION_CARD_DEFAULT = 360
const UNION_CARD_WIDTH_KEY = 'familytree.union-card-width'

export interface UnionCardProps {
  tree: TreeResponse
  /** Союз (семья) — данные карточки. App перемонтирует карточку по key при
   *  переключении союза (черновики не текут между союзами). */
  family: Family
  /** Перезапрос /api/tree после любой мутации (App.reloadTree) — подписи графа
   *  (период на плашке union-узла) обновляются вместе с деревом. */
  onMutated: (opts?: { focusId?: string }) => Promise<TreeResponse | null>
  /** Закрытие карточки (×): App setUnionCardId(null). */
  onClose: () => void
  /** Открыть дровер персоны (имена супругов) — тот же путь, что onOpenPerson графа. */
  onOpenPerson: (uuid: string) => void
}

export default function UnionCard({
  tree,
  family,
  onMutated,
  onClose,
  onOpenPerson,
}: UnionCardProps) {
  const { t } = useLang()
  // Read-first: draft === null = режим просмотра; «Править» создаёт черновик
  // из текущих значений семьи; «Отмена»/успешное сохранение его сбрасывают.
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState<UnionDraft | null>(null)
  // Busy-guard кнопки «+ Ребёнок»: пока pending, кнопка disabled
  // (двойной клик не создаст двух детей).
  const [pending, setPending] = useState(false)
  // Синхронный гард реентри: disabled={pending} применяется МЕЖДУ макро-
  // задачами, поэтому два клика, диспатченных синхронно в один тик, обходят
  // state-гард (qa 26.12 A3: один клик кнопки — две персоны в копии БД). Реф
  // ставится синхронно в начале обработчика и снимается в finally.
  const pendingRef = useRef(false)

  // ---------- Сплиттер: ширина карточки (паттерн DataScreen-сайಡბარа) ----------
  // Ширину запоминаем в localStorage, чтобы она жила между перезагрузками;
  // drag держится window-слушателями (pointermove/up), даже если курсор ушёл
  // за пределы ручки; ширина зажимается в min/max.
  const [cardWidth, setCardWidth] = useState(() => {
    try {
      const raw = localStorage.getItem(UNION_CARD_WIDTH_KEY)
      if (raw) {
        const n = parseInt(raw, 10)
        if (!isNaN(n)) return Math.min(UNION_CARD_MAX, Math.max(UNION_CARD_MIN, n))
      }
    } catch {
      /* localStorage недоступен — берём ширину по умолчанию */
    }
    return UNION_CARD_DEFAULT
  })
  const [resizing, setResizing] = useState(false)
  const dragRef = useRef<{ startX: number; startWidth: number } | null>(null)

  const startResize = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      e.preventDefault()
      dragRef.current = { startX: e.clientX, startWidth: cardWidth }
      setResizing(true)
    },
    [cardWidth],
  )

  useEffect(() => {
    if (!resizing) return
    const onMove = (e: PointerEvent) => {
      const d = dragRef.current
      if (!d) return
      // Карточка СПРАВА от графа: тянем ручку влево (clientX уменьшается) —
      // карточка ШИРЕ (startWidth + (startX - clientX)).
      const next = Math.min(
        UNION_CARD_MAX,
        Math.max(UNION_CARD_MIN, d.startWidth + (d.startX - e.clientX)),
      )
      setCardWidth(next)
    }
    const onUp = () => {
      dragRef.current = null
      setResizing(false)
    }
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'
    return () => {
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
      document.body.style.cursor = ''
      document.body.style.userSelect = ''
    }
  }, [resizing])

  // Сохраняем ширину в localStorage (запись на каждое изменение — для одного
  // числа это дёшево), чтобы она восстанавливалась при перезагрузке.
  useEffect(() => {
    try {
      localStorage.setItem(UNION_CARD_WIDTH_KEY, String(cardWidth))
    } catch {
      /* localStorage недоступен — молча пропускаем */
    }
  }, [cardWidth])

  // Клавиатура (a11y для role="separator"): стрелки меняют ширину на 16px.
  // Карточка справа: ArrowLeft — ШИРЕ, ArrowRight — УЗЛЕ.
  const onResizeKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowLeft') {
      setCardWidth((w) => Math.min(UNION_CARD_MAX, w + 16))
      e.preventDefault()
    } else if (e.key === 'ArrowRight') {
      setCardWidth((w) => Math.max(UNION_CARD_MIN, w - 16))
      e.preventDefault()
    }
  }

  // ---------- Черновик / сохранение ----------
  const d = draft ?? unionDraftFrom(family)
  const dirty = draft !== null && unionDirty(d, family)
  const nameA = personName(tree, family.a)
  const nameB = personName(tree, family.b)

  const setField = (key: keyof UnionDraft, value: string) => {
    setDraft((prev) => ({ ...(prev ?? unionDraftFrom(family)), [key]: value }))
  }

  const startEdit = () => {
    setDraft(unionDraftFrom(family))
    setEditing(true)
  }

  const cancelEdit = () => {
    setDraft(null)
    setEditing(false)
  }

  /** Сохранить: PATCH только изменённых полей (None — не шлём; паритет
   *  PersonDrawer.saveUnion). Валидация номеров — на каждый FIELD независимо. */
  const save = () => {
    if (!draft) return
    const patch: UpdateFamilyRequest = {}
    if (draft.marriage_date !== family.marriage_date) patch.marriage_date = draft.marriage_date
    if (draft.end_date !== family.end_date) patch.end_date = draft.end_date
    if (draft.end_reason !== family.end_reason) {
      patch.end_reason = draft.end_reason as Family['end_reason']
    }
    if (draft.note !== family.note) patch.note = draft.note
    // Персонные номера: валидация «целое ≥ 1» и PATCH — для каждого поля
    // независимо (тост при невалидном значении любого из полей).
    for (const key of ['marriage_order_a', 'marriage_order_b'] as const) {
      const saved = key === 'marriage_order_a' ? family.marriage_order_a : family.marriage_order_b
      if (draft[key] !== orderToStr(saved)) {
        const { value, invalid } = parseMarriageOrder(draft[key])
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
        await api.updateFamily(family.id, patch)
        setDraft(null)
        setEditing(false)
        await onMutated({})
        showToast(t('drawer.unionSaved'))
      } catch (err) {
        showToast(errMessage(err), 'error')
      }
    })()
  }

  /** «+ Ребёнок»: создать ребёнка ЭТОГО союза (POST /api/people,
   *  parent_ids=[a, b] — бэкенд делает обоих супругов родителями). Имя —
   *  заглушка: данные, не UI-строка (конвенция drawerState.relativePayloads
   *  «+ Ребёнок» — 'Новый родственник'); пользователь поправит в ленте
   *  (тост unionCard.childAdded). busy-guard: disabled при pending. */
  const addChild = () => {
    if (pendingRef.current) return
    pendingRef.current = true
    setPending(true)
    void (async () => {
      try {
        const payload: CreatePersonRequest = {
          name: 'Новый родственник',
          parent_ids: [family.a, family.b],
        }
        // Ребёнок обязан попасть в ТО ЖЕ дерево, что и союз: без tree_id
        // бэк засадил бы его в первое (дефолтное) дерево.
        if (tree.tree_id) payload.tree_id = tree.tree_id
        const created = await api.createPerson(payload)
        const newId = created?.id ?? null
        if (newId) {
          // Карточка союза закрывается ДО перезапроса: reloadTree ставит
          // selectedId до своего resolve, и порядок onClose-после-await дал бы
          // промежуточный кадр с двумя открытыми панелями (правило «одна правая
          // панель», решение владельца 26.12.2026).
          onClose()
          await onMutated({ focusId: newId })
          showToast(t('unionCard.childAdded'))
        } else {
          // id не извлечён — перезапрос дерева в любом случае (legacy-фолбэк).
          showToast(t('drawer.createdNoId'), 'error')
          await onMutated({})
        }
      } catch (err) {
        // Ошибка сети/валидации: карточка НЕ закрывается.
        showToast(errMessage(err), 'error')
      } finally {
        pendingRef.current = false
        setPending(false)
      }
    })()
  }

  // Причина окончания в режиме просмотра: значение семьи → подпись из
  // единого списка END_REASONS (аномалия данных → «Период открыт»).
  const reasonLabel =
    END_REASONS.find((r) => r.value === family.end_reason)?.labelKey ?? 'drawer.endReasonPeriod'

  return (
    <aside className="union-card" style={{ width: cardWidth }}>
      <div
        className={`graph-splitter${resizing ? ' graph-splitter--active' : ''}`}
        onPointerDown={startResize}
        onKeyDown={onResizeKeyDown}
        role="separator"
        aria-orientation="vertical"
        aria-label={t('unionCard.resize')}
        tabIndex={0}
      />
      <div className="union-card-main">
        <div className="union-card-header">
          <span className="union-card-title">{t('unionCard.title')}</span>
          <div className="union-card-header-actions">
            {!editing && (
              <>
                <button
                  type="button"
                  className="btn btn-sm btn-outline union-card-child-btn"
                  disabled={pending}
                  onClick={addChild}
                >
                  {t('unionCard.addChild')}
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-outline union-card-edit-btn"
                  onClick={startEdit}
                >
                  {t('drawer.edit')}
                </button>
              </>
            )}
            <button
              type="button"
              className="icon-btn"
              onClick={onClose}
              aria-label={t('common.close')}
              title={t('common.close')}
            >
              ×
            </button>
          </div>
        </div>
        <div className="union-card-spouses">
          <button
            type="button"
            className="btn btn-ghost btn-sm union-spouse-btn"
            onClick={() => onOpenPerson(family.a)}
          >
            {nameA}
          </button>
          <span className="union-spouse-sep" aria-hidden="true">
            +
          </span>
          <button
            type="button"
            className="btn btn-ghost btn-sm union-spouse-btn"
            onClick={() => onOpenPerson(family.b)}
          >
            {nameB}
          </button>
        </div>
        <div className="union-card-body">
          {editing ? (
            <>
              <div className="field-row">
                <div className="field">
                  <label htmlFor={`union-card-${family.id}-marriage-date`}>
                    {t('drawer.marriageDate')}
                  </label>
                  <input
                    id={`union-card-${family.id}-marriage-date`}
                    className="input"
                    type="text"
                    placeholder={t('drawer.marriageDatePh')}
                    value={d.marriage_date}
                    onChange={(e) => setField('marriage_date', e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`union-card-${family.id}-end-date`}>
                    {t('drawer.endDate')}
                  </label>
                  <input
                    id={`union-card-${family.id}-end-date`}
                    className="input"
                    type="text"
                    placeholder={t('drawer.endDatePh')}
                    value={d.end_date}
                    onChange={(e) => setField('end_date', e.target.value)}
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor={`union-card-${family.id}-end-reason`}>
                  {t('drawer.endReason')}
                </label>
                <select
                  id={`union-card-${family.id}-end-reason`}
                  className="input"
                  value={d.end_reason}
                  onChange={(e) => setField('end_reason', e.target.value)}
                >
                  {END_REASONS.map((r) => (
                    <option key={r.value} value={r.value}>
                      {t(r.labelKey)}
                    </option>
                  ))}
                </select>
              </div>
              {/* Персонные номера брака: ДВА поля с лейблами-именами — те же
                  ключи i18n, что в union-редакторе PersonDrawer
                  (drawer.marriageOrderFor {name}). */}
              <div className="field-row">
                <div className="field">
                  <label htmlFor={`union-card-${family.id}-order-a`}>
                    {t('drawer.marriageOrderFor', { name: nameA })}
                  </label>
                  <input
                    id={`union-card-${family.id}-order-a`}
                    className="input"
                    type="number"
                    min={1}
                    step={1}
                    placeholder={t('drawer.marriageOrderPh')}
                    value={d.marriage_order_a}
                    onChange={(e) => setField('marriage_order_a', e.target.value)}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`union-card-${family.id}-order-b`}>
                    {t('drawer.marriageOrderFor', { name: nameB })}
                  </label>
                  <input
                    id={`union-card-${family.id}-order-b`}
                    className="input"
                    type="number"
                    min={1}
                    step={1}
                    placeholder={t('drawer.marriageOrderPh')}
                    value={d.marriage_order_b}
                    onChange={(e) => setField('marriage_order_b', e.target.value)}
                  />
                </div>
              </div>
              <div className="field">
                <label htmlFor={`union-card-${family.id}-note`}>{t('drawer.note')}</label>
                <input
                  id={`union-card-${family.id}-note`}
                  className="input"
                  type="text"
                  placeholder={t('drawer.notePh')}
                  value={d.note}
                  onChange={(e) => setField('note', e.target.value)}
                />
              </div>
              <div className="union-card-actions">
                <button
                  type="button"
                  className="btn btn-sm btn-outline"
                  disabled={!dirty}
                  onClick={save}
                >
                  {t('common.save')}
                </button>
                <button type="button" className="btn btn-sm btn-ghost" onClick={cancelEdit}>
                  {t('common.cancel')}
                </button>
              </div>
            </>
          ) : (
            <div className="view-info">
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.period')}</span>
                <span className="view-info-value">
                  {family.marriage_date || family.end_date
                    ? `${family.marriage_date || '???'} — ${family.end_date || '?'}`
                    : t('drawer.periodNotSet')}
                </span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.endReason')}</span>
                <span className="view-info-value">{t(reasonLabel)}</span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">
                  {t('drawer.marriageOrderFor', { name: nameA })}
                </span>
                <span className="view-info-value">
                  {orderToStr(family.marriage_order_a) || '—'}
                </span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">
                  {t('drawer.marriageOrderFor', { name: nameB })}
                </span>
                <span className="view-info-value">
                  {orderToStr(family.marriage_order_b) || '—'}
                </span>
              </div>
              <div className="view-info-row">
                <span className="view-info-label">{t('drawer.note')}</span>
                <span className="view-info-value">{family.note || '—'}</span>
              </div>
            </div>
          )}
        </div>
      </div>
    </aside>
  )
}