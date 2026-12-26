// DataScreen.tsx — экран «Данные»: список людей (колонка слева) + лента выбранного
// человека (справа). Требование: «список людей в колонке, прибитой
// к левому краю, остальное место — под просмотр данных о выбранном человеке
// (его персональная лента)».
//
// Слева — колонка со списком людей (ширину тянет сайзер, прижата к левому краю) + заголовок
// и «+ Добавить человека». Справа — PersonFeed: лента выбранного в списке человека
// (режимы просмотра и общего редактирования).
//
// Выбор для ленты — здесь (feedId); drawer (карточка графа) на этом экране не
// открывается. «+ Добавить человека» создаёт запись в текущем дереве и переключает
// ленту на новосозданного, чтобы её можно было заполнить.

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import type { PersonWithMedia, TreeResponse } from '../api/types'
import { createPerson } from '../api/people'
import PersonFeed from '../components/PersonFeed'
import { errMessage, showToast } from '../components/Toasts'
import { useLang } from '../i18n'
import { displayYears } from '../yearsDisplay'
import { filterPeopleByQuery } from './personFilter'

interface DataScreenProps {
  tree: TreeResponse
  onMutated: (opts?: { focusId?: string }) => Promise<TreeResponse | null>
}

const SIDEBAR_MIN = 200
const SIDEBAR_MAX = 560
const SIDEBAR_DEFAULT = 300
const SIDEBAR_WIDTH_KEY = 'familytree.data-sidebar-width'

export default function DataScreen({ tree, onMutated }: DataScreenProps) {
  const { t } = useLang()
  const [feedId, setFeedId] = useState<string | null>(null)
  // Строка поиска по ФИО (требование): плашка сверху списка,
  // фильтр накладывается на список на лету; выбор ленты при фильтрации не сбрасывается.
  const [query, setQuery] = useState('')
  // Ширина левой колонки (список людей): тянется сайзером между колонкой и лентой;
  // ширину запоминаем в localStorage, чтобы она жила между перезагрузками.
  const [sidebarWidth, setSidebarWidth] = useState(() => {
    try {
      const raw = localStorage.getItem(SIDEBAR_WIDTH_KEY)
      if (raw) {
        const n = parseInt(raw, 10)
        if (!isNaN(n)) return Math.min(SIDEBAR_MAX, Math.max(SIDEBAR_MIN, n))
      }
    } catch {
      /* localStorage недоступен — берём ширину по умолчанию */
    }
    return SIDEBAR_DEFAULT
  })
  const [resizing, setResizing] = useState(false)
  // M1 (волна 2, P0): мобильная stack-навигация «список ↔ лента». На мобильном
  // видна одна из двух колонок: выбор строки списка открывает ленту, кнопка
  // «← К списку» возвращает список. На десктопе состояние игнорируется (CSS).
  const [mobileStack, setMobileStack] = useState(false)
  // M1: возврат обязан вернуть скролл списка (acceptance M1) — при display:none
  // позиция скролла сбрасывается, поэтому запоминаем её и восстанавливаем в
  // useLayoutEffect (после коммита, до пейнта — layout уже доступн; rAF гонится
  // со сбросом скролла браузером после display:none и не срабатывал).
  const listRef = useRef<HTMLDivElement>(null)
  const listScrollRef = useRef(0)
  // M1: предыдущее значение stack-состояния — чтобы отличать «вернулись из ленты
  // в список» (true→false) от прочих рендеров.
  const prevStackRef = useRef(false)
  const dragRef = useRef<{ startX: number; startWidth: number } | null>(null)
  const treeRef = useRef(tree)
  treeRef.current = tree

  // Перетаскивание сайзера: фиксируем точку старта (X мыши + ширина на момент
  // нажатия), затем слушаем pointermove/up на window — drag держится, даже если
  // курсор ушёл за пределы ручки; ширина зажимается в min/max.
  const startResize = useCallback(
    (e: ReactPointerEvent<HTMLDivElement>) => {
      e.preventDefault()
      dragRef.current = { startX: e.clientX, startWidth: sidebarWidth }
      setResizing(true)
    },
    [sidebarWidth],
  )

  useEffect(() => {
    if (!resizing) return
    const onMove = (e: PointerEvent) => {
      const d = dragRef.current
      if (!d) return
      const next = Math.min(
        SIDEBAR_MAX,
        Math.max(SIDEBAR_MIN, d.startWidth + (e.clientX - d.startX)),
      )
      setSidebarWidth(next)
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

  // Сохраняем ширину колонки в localStorage (запись на каждое изменение — для
  // маленькой строки это дёшево), чтобы она восстанавливалась при перезагрузке.
  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_WIDTH_KEY, String(sidebarWidth))
    } catch {
      /* localStorage недоступен — молча пропускаем */
    }
  }, [sidebarWidth])

  // Клавиатура (a11y для role="separator"): стрелки меняют ширину на 16px.
  const onResizerKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowLeft') {
      setSidebarWidth((w) => Math.max(SIDEBAR_MIN, w - 16))
      e.preventDefault()
    } else if (e.key === 'ArrowRight') {
      setSidebarWidth((w) => Math.min(SIDEBAR_MAX, w + 16))
      e.preventDefault()
    }
  }

  // Все люди: tree.people + tree.isolated (изолированные без рёбер).
  const allPeople = useMemo(
    () => [...tree.people, ...(tree.isolated || [])],
    [tree.people, tree.isolated],
  )

  // Отфильтрованный список для отображения: пустой запрос = весь список.
  const visiblePeople = useMemo(() => filterPeopleByQuery(allPeople, query), [allPeople, query])

  // Персона для ленты: сначала в people, затем в isolated — оба несут media
  // (фикс 15.12); media ?? [] — страховка на случай старой выдачи без обёртки.
  const person = useMemo<PersonWithMedia | null>(() => {
    if (!feedId) return null
    const inTree = tree.people.find((p) => p.id === feedId)
    if (inTree) return inTree
    const iso = (tree.isolated || []).find((p) => p.id === feedId)
    return iso ? { ...iso, media: iso.media ?? [] } : null
  }, [feedId, tree])
  // selected задан, но персоны нет (внешнее удаление) → PersonFeed тихо закроет ленту.
  const personGone = Boolean(feedId) && !person

  // M1: персона исчезла извне → возвращаемся к списку (лента пуста).
  useEffect(() => {
    if (personGone) setMobileStack(false)
  }, [personGone])

  // M1: возврат «← К списку» (stack→list) восстанавливает скролл списка.
  // useLayoutEffect срабатывает после коммита DOM и до пейнта. Но браузер
  // сбрасывает scrollTop при переходе display:none→flex ПОСЛЕ layout-эффекта,
  // поэтому дублируем восстановление в rAF (следующий кадр — после усаживания
  // нового layout сайдбара). Без этого «← К списку» терял позицию списка.
  useLayoutEffect(() => {
    const returnedToList = prevStackRef.current && !mobileStack
    prevStackRef.current = mobileStack
    if (!returnedToList) return
    const target = listScrollRef.current
    const restore = () => {
      if (listRef.current) listRef.current.scrollTop = target
    }
    restore()
    requestAnimationFrame(restore)
  }, [mobileStack])

  const handleAddPerson = useCallback(async () => {
    const treeNow = treeRef.current
    // Имя новой записи — ДАННЫЕ (пишется в БД), не UI-строка: намеренно не
    // переводится (данные не локализуются; имя пользователь поправит в ленте).
    const payload: { name: string; tree_id?: string } = { name: 'Новый человек' }
    if (treeNow.tree_id) payload.tree_id = treeNow.tree_id
    try {
      const created = await createPerson(payload)
      const newId = created?.id ?? null
      if (newId) setFeedId(newId)
      await onMutated({})
      if (newId) showToast(t('data.personAdded'))
    } catch (err) {
      showToast(errMessage(err), 'error')
    }
  }, [onMutated, t])

  return (
    <div className={`data-screen${mobileStack ? ' data-screen--stack' : ''}`}>
      <aside className="data-sidebar" style={{ width: sidebarWidth }}>
        <div className="data-sidebar-header">
          <div className="data-screen-heading">
            <h2 className="data-screen-title">{t('data.title')}</h2>
            <span className="data-screen-count">{t('common.countPeople', { n: allPeople.length })}</span>
          </div>
          <button className="btn btn-sm btn-outline" type="button" onClick={handleAddPerson}>
            {t('data.addPerson')}
          </button>
        </div>
        <div className="data-sidebar-search">
          <input
            type="search"
            className="input"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t('data.search')}
            aria-label={t('data.searchAria')}
          />
          {/* Кнопка очистки — нативная (webkit search cancel): появляется при
              непустом значении внутри поля. Своя кнопка-крестик не нужна
              (требование: «нравится тот, что внутри поля»). */}
        </div>
        <div className="data-sidebar-list" ref={listRef}>
          {allPeople.length === 0 ? (
            <p className="data-screen-empty-hint">
              {t('data.empty')}
            </p>
          ) : visiblePeople.length === 0 ? (
            <p className="data-screen-empty-hint">
              {t('data.noFound', { query: query.trim() })}
            </p>
          ) : (
            <ul className="people-list">
              {visiblePeople.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    className={`person-row${p.id === feedId ? ' person-row--active' : ''}`}
                    onClick={() => {
                      // M1: фиксируем позицию скролла списка СИНХРОННО, пока список
                      // ещё видим и проскроллен. onScroll-трекинг не годится: при
                      // display:none (переход в ленту) браузер может эмитить scroll
                      // с scrollTop=0 и перезатереть значение. Восстановит
                      // useLayoutEffect при возврате «← К списку».
                      listScrollRef.current = listRef.current?.scrollTop ?? 0
                      setFeedId(p.id)
                      // M1: на мобильном выбор строки открывает ленту (стек).
                      setMobileStack(true)
                    }}
                  >
                    <span
                      className={`person-row-dot${
                        p.gender === 'm'
                          ? ' person-row-dot--m'
                          : p.gender === 'f'
                            ? ' person-row-dot--f'
                            : ''
                      }`}
                    />
                    <span className="person-row-text">
                      <span className="person-row-name">{p.name || t('data.untitled')}</span>
                      <span className="person-row-meta">
                        {[p.role, displayYears(p.years)].filter(Boolean).join(' · ')}
                      </span>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>
      <div
        className={`data-resizer${resizing ? ' data-resizer--active' : ''}`}
        onPointerDown={startResize}
        onKeyDown={onResizerKeyDown}
        role="separator"
        aria-orientation="vertical"
        aria-label={t('data.resizeColumn')}
        tabIndex={0}
      />
      <section className="data-feed">
        {/* M1: возврат к списку — видна только на мобильном (CSS-медиазапрос). */}
        <button
          type="button"
          className="btn btn-ghost btn-sm data-back-btn"
          onClick={() => {
            // M1: возврат к списку. Скролл восстановит useLayoutEffect по
            // смене mobileStack (stack→list) — здесь только меняем состояние.
            setMobileStack(false)
          }}
        >
          {t('data.backToList')}
        </button>
        <PersonFeed
          person={person}
          tree={tree}
          onMutated={onMutated}
          onDeleted={() => setFeedId(null)}
          onOpenPerson={(id) => setFeedId(id)}
          personGone={personGone}
        />
      </section>
    </div>
  )
}