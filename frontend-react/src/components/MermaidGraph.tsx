// MermaidGraph.tsx — рендер графа семьи через mermaid (замена React Flow).
//
// Чистый генератор текста — src/mermaidGraph.ts (buildMermaid/clickDirectives/
// kinOf); компонент: инициализация mermaid (тема из настроек + flowchart-
// spacing), рендер svg в контейнер через template (двойная буферизация —
// без флеша), ВЯЗКА слушателей click-директив через bindFunctions (mermaid
// 12: без них слушатели теряются молча), post-process svg-узлов (data-
// атрибуты + CSS-классы ftCurrent/ftKin/ftUnion из styles/app.css),
// zoom/pan (drag + кнопки + колёсико), hover-тултип, клавиатурная навигация,
// тумблер направления TD/LR. Боковая карточка союза (решение владельца
// 26.12.2026): клик по union-узлу ОТКРЫВАЕТ карточку союза (UnionCard) —
// состояние выбора живёт в App (проп selectedFamily + колбэк onUnionSelect,
// без дублирования состояния); клик-открытие/закрытие карточки НЕ рефит-ит
// граф (правило владельца 26.12: зум сохраняется), refit остаётся за drag
// сплиттера и шириной окна при открытой карточке (гард ResizeObserver ниже).
// Волна 1 UX (20.12.2026): поиск по имени в
// тулбаре (прыжок к узлу: центрирование через panRef + ftCurrent-подсветка;
// drawer авто-не открывается — только явный клик по узлу) и подсветка
// кратчайшего пути между двумя персонами (Shift/Ctrl+клик по
// узлу; BFS — components/graphPath.ts; классы ftPath/ftEdgePath; чистая
// логика поиска — components/graphSearch.ts). Ошибка рендера → pre-фолбэк
// «текст вместо схемы».
// Печать/экспорт: рядом с main-графом рендерится LIGHT-копия в .print-root
// (обновляется вместе с main; @media print показывает только её), кнопка
// «SVG» сериализует ПЕЧАТНУЮ копию (всегда light) с белыми узлами.
//
// DOM-идентификаторы mermaid-svg (проверено по экспортам 16.12):
//   узел:   <renderId>-flowchart-<nid>-<N>   (nid = P<idx> | U<idx>)
//   ребро:  <renderId>-L_<fromNid>_<toNid>_<N>
// Поэтому подсветка цепочки и переключение ftCurrent делаются ВЫБОРКОЙ
// по id/дата-атрибутам — без ре-рендера mermaid на каждый клик.

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { PointerEvent as ReactPointerEvent } from 'react'
import mermaid from 'mermaid'
import type { TreeResponse } from '../api/types'
import {
  buildMermaid,
  clickDirectives,
  familyKinOf,
  kinOf,
  svgFilename,
  type GraphDir,
  type MermaidGraph,
} from '../mermaidGraph'
import { moveActiveIdx, resultAt, searchPeople } from './graphSearch'
import { shortestPathToNids, type ShortestPath } from './graphPath'
import { showToast } from './Toasts'
import { useLang } from '../i18n'
import { displayYears } from '../yearsDisplay'

/** Глобальный хук клика: mermaid (securityLevel 'loose') вызывает его из
 * click-директив (click P0 call __ftPerson("<uuid>")). */
type FtWindow = Window & { __ftPerson?: (uuid: string) => void }

interface Props {
  tree: TreeResponse
  /** uuid открытой карточки (drawer) — подсветка её узла; null → без подсветки. */
  currentId?: string | null
  /** Клик по узлу человека → открыть карточку (тот же путь, что и у списка). */
  onOpenPerson: (uuid: string) => void
  /**
   * Выбранная семья (id union-узла U<i>) — боковая карточка союза (решение
   * владельца 26.12.2026): состояние живёт в App (единый источник, без
   * дублирования); подсветка супругов/детей читает это значение как раньше.
   */
  selectedFamily?: string | null
  /**
   * Клик по union-узлу → App переключает боковую карточку союза (повторный
   * клик по тому же узлу — закрыть; другой узел — переключить). null —
   * закрыть карточку (клик по узлу персоны: режимы взаимоисключены).
   */
  onUnionSelect?: (unionId: string | null) => void
  /** Тема из settings App: 'dark' → mermaid-тема 'dark', иначе 'default'. */
  theme?: 'dark' | 'light'
}

const MIN_SCALE = 0.3
const MAX_SCALE = 3
const FIT_MAX_SCALE = 1.5
const ZOOM_STEP = 0.15
// BANNER_SCALE (M3, правило владельца 20.12): порог баннера-подсказки «воспользуйтесь
// поиском» — показ при масштабе графа < 40%; при ≥ 40% баннер скрыт (и сброс
// «×» — баннер снова появится при следующем падении ниже порога).
const BANNER_SCALE = 0.40
const DRAG_THRESHOLD_PX = 4
// ANIM_TAIL_MS (правило 4, qa 26.12): окно подавления рефита после тогла presence
// карточки — покрывает exit-анимацию ширины соседней колонки (drawer 370→0, 280ms,
// app.css): хвост даёт ~17 RO-доставок со стабилизированным presence, без окна
// fitView() дёргается каждый кадр и сбрасывает зум владельца на переходе
// person→union. После конца анимации доставок нет, реальные width-смены рефит-ят.
const ANIM_TAIL_MS = 400

// wrappingWidth: 400 — ДЕФОЛТ mermaid'а это 120 px, и все метки заворачиваются
// в узкую колонку (имя из двух слов → 5–6 строк → «огромная» плашка при мелком
// шрифте; баг 17.12). 400 px хватает на полное имя/брак без переносов — плашки
// получают компактный габарит по строкам (у браков перенос задан <br/> в метке).
// htmlLabels не трогаем: flowchart.htmlLabels в mermaid 12 deprecated и игнорируется.
const FLOWCHART_CONFIG = { nodeSpacing: 48, rankSpacing: 64, wrappingWidth: 400 } as const

// G1 (20.12.2026): ELK placement — победитель свипа nodePlacementStrategy ×
// considerModelOrder (фаза 1, свип 7 вариантов; решение владельца 20.12,
// ГЛОБАЛЬНАЯ раскладка всего графа). Комбинация сдвинула Бориса влево на
// 891 px (2025.66 → 1134.27, впервые ЛЕВЕЕ соседнего узла) и уменьшила пересечения
// рёбер с 4 до 2. Одиночные факторы по свипу: SIMPLE сам по себе даёт −514 px
// (пересечения остаются 4), NONE сам по себе снижает пересечения 4→2 и сдвигает
// Бориса на −338…−464 px в зависимости от placement; −891 — результат именно
// комбинации. elk-секция — верхний уровень mermaid-конфига (сиблинг flowchart);
// initialize мержит её глубоко с дефолтами (assignWithDepth, depth=2), поэтому
// частичный elk не затирает остальные elk-дефолты (preset "default" =
// Brandes-Koepf placement + BALANCED alignment, lineHops и т.д.).
// Финальная конфигурация (решение владельца 20.12, после read-only эксперимента
// фазы 2 через __ftLayoutOverrides: 4 значения considerModelOrder × порядок
// объявления узлов, граф 37 персон): LINEAR_SEGMENTS + PREFER_NODES — единственный
// вариант с НУЛЁМ пересечений рёбер (crossCount 0; NONE даёт 1, NODES_AND_EDGES 3,
// PREFER_EDGES 4), суммарная длина рёбер чуть короче NONE (6607 против 6632), ценой
// полной перестановки графа (холст 2321×1434 → 2558×1414, Морозов уходит с левого
// края в центр). История: победитель фазы 1 — G1 = SIMPLE/NONE (см. выше); при
// откате — вернуть эту строку.
const ELK_CONFIG = { nodePlacementStrategy: 'LINEAR_SEGMENTS', considerModelOrder: 'PREFER_NODES' } as const

// Рантайм-хук для экспериментов раскладки / QA (20.12): window.__ftLayoutOverrides
// (set через playwright addInitScript ДО загрузки страницы) ПОЛНОСТЬЮ ЗАМЕНЯЕТ
// elk-секцию — позволяет read-only замерять альтернативные ELK-конфигурации без
// правки исходников и пересборки. Значение override обязано быть полным elk-
// объектом. Без override — ELK_CONFIG без изменений (в проде no-op). <T,> —
// запятая обязательна в .tsx (иначе парсер принимает <T> за JSX-тег).
const withLayoutOverrides = <T,>(config: T): T => {
  const ov = (window as unknown as { __ftLayoutOverrides?: Record<string, unknown> }).__ftLayoutOverrides
  if (!ov) return config
  return { ...config, elk: { ...ov } } as T
}

export default function MermaidGraph({
  tree,
  currentId,
  onOpenPerson,
  selectedFamily,
  onUnionSelect,
  theme = 'dark',
}: Props) {
  const { t, tp } = useLang()
  const containerRef = useRef<HTMLDivElement>(null)
  // Печать: LIGHT-копия графа в том же render-эффекте (видна только при
  // печати — @media print в app.css; на экране display: none).
  const printRef = useRef<HTMLDivElement>(null)
  // Прокручиваемая область (для fit и координат тултипа) и трансформируемый
  // вьюпорт (transform: translate pan + scale zoom).
  const wrapRef = useRef<HTMLDivElement>(null)
  const viewRef = useRef<HTMLDivElement>(null)
  const tipRef = useRef<HTMLDivElement>(null)
  // Уникальный id рендера на каждый вызов: mermaid.render требует
  // несовпадающий id (внутри использует id для временных DOM-узлов).
  const idCounter = useRef(0)
  // rid последнего main-рендера — для поиска рёбер цепочки по id.
  const ridRef = useRef('')
  // «Вид установлен» (правило владельца 26.12.2026: масштаб пользователя
  // переживает data-перерисовки графа). Ставится в true после первого
  // успешного fit в рендер-эффекте и при любой пользовательской зум/пан-
  // операции (колесо, zoomBy, пан-драг, сброс 100%, прыжок поиска). Пока
  // флаг false либо сменился tree_id — рендер-эффект зовёт fitView; иначе
  // трансформ (scale/panRef) живёт в компоненте и переживает live-save
  // PersonDrawer, поллинг ревизии и F5 (баг «при начале редактирования
  // сбрасывается масштаб» — 26.12.2026).
  const viewEstablishedRef = useRef(false)
  // tree_id последнего прогона рендер-эффекта: переключение дерева
  // (TreeSwitcher → reloadTree) НЕ перемонтирует компонент (App рендерит
  // его по prop tree), поэтому id сверяется через ref. При смене вид
  // сбрасывается — новое дерево fit-ится заново, старым zoom-состоянием
  // его не накрываем.
  const lastTreeIdRef = useRef(tree.tree_id ?? null)
  // Обработчики/текущая персона через ref:mount-эффекты присваиваются
  // ОДИН раз, но замыкания должны всегда видеть свежие значения.
  const onOpenPersonRef = useRef(onOpenPerson)
  onOpenPersonRef.current = onOpenPerson
  const currentIdRef = useRef(currentId ?? null)
  currentIdRef.current = currentId ?? null
  const scaleRef = useRef(1)

  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [dir, setDir] = useState<GraphDir>('TD')
  const [scale, setScale] = useState(1)
  scaleRef.current = scale
  // Баннер-подсказка масштаба (M3, правило владельца 20.12): «×» скрывает до тех
  // пор, пока масштаб не вернётся к ≥ BANNER_SCALE — тогда dismissal
  // сбрасывается и баннер снова появится при следующем падении ниже порога.
  const [bannerDismissed, setBannerDismissed] = useState(false)
  // Пан только в ref: drag не вызывает ре-рендер React (только запись
  // transform в .mermaid-viewport).
  const panRef = useRef({ x: 0, y: 0 })
  const dragRef = useRef({ active: false, moved: false, sx: 0, sy: 0, px: 0, py: 0 })
  // Клик mermaid после drag-жеста — артефакт (pointer capture + click):
  // гасим один тик, иначе drawer открывался бы «сам» после панорамирования.
  const suppressClickRef = useRef(false)
  // Поиск в графе (волна 1): запрос + dropdown + активный индекс стрелок.
  const [query, setQuery] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [activeIdx, setActiveIdx] = useState(-1)
  const searchInputRef = useRef<HTMLInputElement>(null)
  const searchBoxRef = useRef<HTMLDivElement>(null)
  // Путь (волна 1): start/end (uuid) + результат BFS. pathResult === null при
  // незавершённом выборе («выберите второго») и при «пути нет» — различаем по
  // pathEnd; чип в тулбаре показывает оба состояния.
  const [pathStart, setPathStart] = useState<string | null>(null)
  const [pathEnd, setPathEnd] = useState<string | null>(null)
  const [pathResult, setPathResult] = useState<ShortestPath | null>(null)
  // Прыжок поиска (волна 1): uuid персоны, на которую прыгнули. Авто-открытия
  // drawer из поиска НЕТ (условие дизайн-ревью 20.12 до фичи D1: drawer в
  // режиме правки — второй вход в случайную правку запрещён); подсветка
  // ftCurrent живёт здесь, пока пользователь явно не кликнет другой узел.
  const [jumpId, setJumpId] = useState<string | null>(null)
  // Refs для window-эффектов (монтируются один раз, замыкания должны видеть
  // свежие значения — паттерн currentIdRef выше).
  const pathStartRef = useRef<string | null>(null)
  pathStartRef.current = pathStart
  const pathEndRef = useRef<string | null>(null)
  pathEndRef.current = pathEnd
  const pathResultRef = useRef<ShortestPath | null>(null)
  pathResultRef.current = pathResult
  const jumpIdRef = useRef<string | null>(null)
  jumpIdRef.current = jumpId
  // Последняя «нет пути» пара — чтобы toast не повторялся при ре-рендерах
  // (смена направления/дерева) с той же парой.
  const lastNoPathRef = useRef('')

  const built: MermaidGraph = useMemo(() => buildMermaid(tree, dir), [tree, dir])
  // Список результатов поиска (чистая логика — components/graphSearch.ts:
  // нормализация и фильтр — та же personFilter, что на экране «Данные»).
  // Изолированные (нуль рёбер) не включаем: в graph их нет, прыжок был бы
  // в пустоту (в «Данные» изолированные живут отдельной лентой).
  const searchResults = useMemo(
    () => searchPeople(tree.people, query, 12),
    [tree.people, query],
  )
  // renderText = чистый граф + click-директивы. Подсветка (ftCurrent/ftKin/
  // ftUnion) здесь НЕ участвует — вешается DOM-классами без ре-рендера.
  const renderText = useMemo(
    () => [built.text, ...clickDirectives(built.personNodeId)].join('\n'),
    [built],
  )

  // Путь: Shift/Ctrl+клик (или Enter/Space с модификатором) по узлу —
  // вторая точка. Перенаправляем через ref: слушатели в decorate (рендер-
  // эффект) монтируются один раз на [renderText, theme] и не должны
  // захватывать устаревшие замыкания состояний пути.
  const togglePathPointRef = useRef<(uuid: string) => void>(() => {})
  togglePathPointRef.current = (uuid: string) => {
    const start = pathStartRef.current
    const end = pathEndRef.current
    if (start === null) {
      // первая точка: путь не начат
      setPathStart(uuid)
      setPathEnd(null)
      setPathResult(null)
      return
    }
    if (uuid === start) {
      // повторная точка на старте — сброс выбора
      setPathStart(null)
      setPathEnd(null)
      setPathResult(null)
      return
    }
    if (end === uuid) {
      // повторная точка на конце — шаг назад: концы меняются местами
      setPathStart(end)
      setPathEnd(start)
      return
    }
    // второй конец: BFS (результат пересчитает эффект ниже)
    setPathEnd(uuid)
  }

  // Клик по семье (решение владельца 20.12.2026; боковая карточка 26.12.2026):
  // состояние выбора живёт в App (проп selectedFamily — единый источник, без
  // дублирования): клик сообщается колбэком onUnionSelect, App переключает
  // (повторный клик по тому же узлу снимает выделение, другой узел —
  // переключает). Режим взаимоисключен с кругом персоны (клик по персоне
  // сообщает null — см. __ftPerson ниже). Подсветка супругов/детей выбранной
  // семьи живёт здесь же как раньше — эффект highlight читает selectedFamilyRef.
  // Как и у togglePathPointRef: слушатели в decorate монтируются один раз,
  // через ref всегда свежие замыкания.
  const onUnionSelectRef = useRef<((unionId: string | null) => void) | undefined>(undefined)
  onUnionSelectRef.current = onUnionSelect
  const selectedFamilyRef = useRef<string | null>(null)
  selectedFamilyRef.current = selectedFamily ?? null
  const toggleFamilyRef = useRef<(unionId: string) => void>(() => {})
  toggleFamilyRef.current = (unionId: string) => {
    if (suppressClickRef.current) return // синтетический клик после пан-жеста
    onUnionSelectRef.current?.(unionId)
  }
  // Открытие карточки персоны (клик-директива mermaid И клавиатура
  // Enter/Space): выбор семьи сбрасывается (карточка союза закрывается) —
  // режимы взаимоисключены.
  const openPersonRef = useRef<(uuid: string) => void>(() => {})
  openPersonRef.current = (uuid: string) => {
    onUnionSelectRef.current?.(null)
    onOpenPersonRef.current(uuid)
  }

  // applyTransform — запись translate+scale в .mermaid-viewport (императивно:
  // pan-жесты не через React-state).
  const applyTransform = useCallback(() => {
    const v = viewRef.current
    if (!v) return
    v.style.transform = `translate(${panRef.current.x}px, ${panRef.current.y}px) scale(${scaleRef.current})`
  }, [])
  useEffect(() => {
    applyTransform()
  }, [scale, applyTransform])

  // M3 (правило владельца 20.12): при восстановлении масштаба до ≥ BANNER_SCALE
  // сбрасываем закрытие баннера — он снова появится при следующем падении ниже
  // порога. setBannerDismissed(false) при уже false — no-op React (без
  // лишнего ре-рендера).
  useEffect(() => {
    if (scale >= BANNER_SCALE) setBannerDismissed(false)
  }, [scale])

  // centerOnNode: центрирует узел вьюпорта через существующий pan/zoom-
  // механизм (.mermaid-viewport transform: translate+scale — panRef +
  // applyTransform; scrollLeft/scrollTop не трогаем: вьюпорт масштабируется
  // относительно 0 0, не контентом). Координаты — getBoundingClientRect
  // (учитывают transform и скролл). Масштаб НЕ меняем — центрирование на
  // текущем.
  const centerOnNode = useCallback((uuid: string) => {
    const wrap = wrapRef.current
    if (!wrap) return
    const nid = built.personNodeId.get(uuid)
    if (!nid) return
    const cont = containerRef.current
    const el = cont?.querySelector<SVGGraphicsElement>(`[id^="${ridRef.current}-flowchart-${nid}-"]`)
    if (!el) return
    // Прыжок поиска — пользовательский вид: флаг ставится ПОСЛЕ всех проверок,
    // неудачный прыжок (узла нет в графе) не помечает вид и не подавляет
    // первый fit (ревью 26.12 advisory 3).
    viewEstablishedRef.current = true
    const w = wrap.getBoundingClientRect()
    const n = el.getBoundingClientRect()
    // Экран точки = pan + s * content → content = (screen - pan)/s. Хотим
    // pan' + s * content = центр вьюпорта → pan' = pan + центр - screen(узел).
    // Масштаб и скролл из формулы сокращаются (обеими rect'ами учтены).
    panRef.current = {
      x: panRef.current.x + w.width / 2 - (n.left + n.width / 2 - w.left),
      y: panRef.current.y + w.height / 2 - (n.top + n.height / 2 - w.top),
    }
    applyTransform()
  }, [applyTransform, built])

  const zoomBy = useCallback((delta: number) => {
    viewEstablishedRef.current = true // пользовательский зум — вид его, fit не зовём
    setScale((s) => Math.min(MAX_SCALE, Math.max(MIN_SCALE, Math.round((s + delta) * 100) / 100)))
  }, [])
  const resetView = useCallback(() => {
    // G2e: «сброс» = в начало; иначе старый скролл wrap смещает контент
    // (та же проблема, что и в fitView — pan/transform считаются от нуля).
    viewEstablishedRef.current = true // явная пользовательская операция вида
    const wrap = wrapRef.current
    if (wrap) {
      wrap.scrollLeft = 0
      wrap.scrollTop = 0
    }
    panRef.current = { x: 0, y: 0 }
    setScale(1)
    applyTransform()
  }, [applyTransform])
  // fit: вписать svg в видимую область без увеличения beyond FIT_MAX.
  // ПРИРОДНЫЙ размер берём из viewBox (им не правит transform вьюпорта —
  // getBoundingClientRect дал бы уже отмасштабированный габарит, и второй
  // fitView подряд удвоил бы масштаб); фолбэк — rect / текущий scale.
  const fitView = useCallback(() => {
    const svg = containerRef.current?.querySelector('svg')
    const wrap = wrapRef.current
    if (!svg || !wrap) return
    const vb = svg.viewBox?.baseVal
    const cur = scaleRef.current || 1
    const sw = vb && vb.width > 0 ? vb.width : svg.getBoundingClientRect().width / cur
    const sh = vb && vb.height > 0 ? vb.height : svg.getBoundingClientRect().height / cur
    const cw = wrap.clientWidth
    const ch = wrap.clientHeight
    if (!sw || !sh || !cw || !ch) return
    // G2e (волна 2, приёмка): wrap — overflow:auto с РЕАЛЬНЫМ скроллбаром
    // (svg шире вьюпорта). Если пользователь проскроллил wrap, старый скролл
    // смещает fitted-контент на величину scroll'а: pan ниже считается от нуля
    // вьюпорта, а видимое окно — [scrollLeft, scrollLeft+cw]. Сбрасываем скролл
    // в 0 до расчёта: после fit пользователь и так видит весь граф от начала.
    wrap.scrollLeft = 0
    wrap.scrollTop = 0
    // G2 (волна 2, P0): fit с отступом — граф не впритык к краям вьюпорта
    // (план G2: 32px с каждой стороны, на мобильном 16px). На крошечных
    // вьюпортах отступ усекается до четверти стороны (масштаб остаётся
    // положительным); центр остаётся центром — контент отступает ровно с обеих сторон.
    const pad = Math.min(
      window.matchMedia('(max-width: 767px)').matches ? 16 : 32,
      cw / 4,
      ch / 4,
    )
    const s = Math.min((cw - 2 * pad) / sw, (ch - 2 * pad) / sh, FIT_MAX_SCALE)
    panRef.current = {
      x: Math.max(0, (cw - sw * s) / 2),
      y: Math.max(0, (ch - sh * s) / 2),
    }
    setScale(s)
    applyTransform()
  }, [applyTransform])

  // Боковая карточка союза / сплиттер (фича 26.12.2026): ResizeObserver
  // следит за .mermaid-wrap и зовёт fitView (вписать граф в новый вьюпорт)
  // только на настоящие смены раскладки — см. условия гарда ниже.
  // Общее правило вида (владелец 26.12.2026): data-перерисовки графа
  // (live-save PersonDrawer, поллинг ревизии, F5) зум НЕ сбрасывают — fit
  // принадлежит лишь первому рендеру, смене tree_id, явной кнопке «Вписать»
  // и layout-рефитам этого гарда (сплиттер/resize при открытой карточке).
  // Гейт «карточка открыта» — поведение D2 (пан/зум НЕ пересчитывается при
  // открытии/закрытии колонки PersonDrawer) сохраняется: без выбранной семьи
  // изменение размеров transform не трогает.
  // Гард на смену вьюпорта — ТРИ условия, по итогам приёмки 26.12 и правилу
  // владельца:
  // 1) offsetWidth (border-box), а НЕ clientWidth: .mermaid-wrap overflow:auto,
  //    и зум колёсиком увеличивает контент → появляются скроллбары → client-
  //    размеры меняются на ширину скроллбара при не изменившемся layout-
  //    размере. С client-мерами observer принял зум за смену вьюпорта и
  //    fitView откатывал масштаб пользователя («зум не работает при открытой
  //    карточке»); offset-мера при скроллбарах стабильна.
  // 2) ТОЛЬКО ширина: высота .mermaid-wrap меняется и без смены раскладки —
  //    баннер-подсказка масштаба (in-flow полоса после графа, решение 20.12:
  //    не оверлей) монтируется/размонтируется на пороге BANNER_SCALE и
  //    отнимает/возвращает ~27px, чипы пути переносаются в тулбаре.
  //    Height-only смена не должна откатывать зум пользователя («цикл
  //    баннера» 40%: 36%→44%→откат); до фичи карточки авто-refit не было
  //    вовсе, и height-only ресайзы (окно по высоте) граф не пересчитывали —
  //    сохраняем это.
  // 3) Открытие/закрытие карточки КЛИКОМ по union-узлу НЕ рефит-ит (владелец
  //    26.12: «сделай, чтобы масштабирование не менялось, когда по блоку
  //    брака тыкаешь; сейчас запускается вписывание — не удобно»): зум
  //    принадлежит владельцу, граф в урезанном вьюпорте просто становится
  //    скроллящимся. Тогл распознаётся как смена presence (selectedFamily
  //    null ↔ семья) в том же доставке observer-а, что и width-смена.
  //    Refit остаётся за drag сплиттера и шириной окна при открытой карточке.
  // 4) Хвост width-анимации соседней колонки после тогла НЕ рефит-ит:
  //    exit-анимация drawer'а 280ms (width 370→0, элемент остаётся смонтированным
  //    до конца), UnionCard монтируется мгновенно — в хвосте ~17 доставок со
  //    стабилизированным presence; refit пропускается в окне ANIM_TAIL_MS после
  //    тогла (qa 26.12: person→union сбрасывал зум владельца 0.5→fit). Реальные
  //    width-смены после окна рефит-ят как обычно.
  useEffect(() => {
    const wrap = wrapRef.current
    if (!wrap || typeof ResizeObserver === 'undefined') return
    let lastW = wrap.offsetWidth
    let lastPresence = selectedFamilyRef.current !== null
    let lastToggleAt = 0
    const ro = new ResizeObserver(() => {
      const w = wrap.offsetWidth
      if (w === lastW) return
      const presence = selectedFamilyRef.current !== null
      const cardToggle = presence !== lastPresence
      lastW = w
      lastPresence = presence
      // Width-смена вместе с кликом открытия/закрытия карточки — без refit
      // (правило 3); зум владельца сохраняется
      if (cardToggle) {
        lastToggleAt = performance.now()
        return
      }
      // Хвост width-анимации соседней колонки после тогла — без refit
      // (правило 4): drawer закрывается 280ms, UnionCard монтируется мгновенно,
      // хвостовые доставки идут со стабилизированным presence
      if (presence && performance.now() - lastToggleAt < ANIM_TAIL_MS) return
      if (presence) fitView()
    })
    ro.observe(wrap)
    return () => ro.disconnect()
  }, [fitView])

  // Тема + flowchart-spacing — до рендера: эффект объявлен ПЕРЕД рендер-
  // эффектом, поэтому при смене темы mermaid.initialize выполняется первым;
  // securityLevel 'loose' ОБЯЗАТЕЛЕН: mermaid 12 вешает click-директивы
  // (setClickFun) только при 'loose' — ужесточение сломает клик по персона
  // (открытие карточки). XSS из пользовательских имён закрыт на источнике:
  // escapeLabel (mermaidGraph.ts) экранирует & < > " и управляющие символы —
  // HTML из имени в граф не проходит (P1-3, ревью 25.12.2026).
  useEffect(() => {
    mermaid.initialize(
      withLayoutOverrides({
        startOnLoad: false,
        securityLevel: 'loose',
        theme: theme === 'dark' ? 'dark' : 'default',
        flowchart: FLOWCHART_CONFIG,
        elk: ELK_CONFIG,
      }),
    )
  }, [theme])

  // Порядок рендера (зафиксирован): main-рендер при ТЕКУЩЕЙ теме →
  // mermaid.initialize('default') → print-рендер LIGHT-копии в .print-root →
  // initialize обратно к main-теме (в finally). mermaid.initialize глобален,
  // поэтому переключение последовательное внутри then main-рендера; сам
  // main-рендер не затрагивается. Печать всегда даёт актуальную light-копию
  // (и window.print(), и Ctrl+P). bindFunctions ТОЛЬКО у main-контейнера:
  // у печатной копии клик-слушателей нет. Ошибка print-рендера не ломает
  // main-рендер: отдельный try/catch, print-root остаётся пустым.
  // Двойная буферизация: svg парсится в <template> и подменяется replace-
  // Children'ом — без флеша пустого контейнера при смене темы/направления.
  // Отмена при размонтировании/смене зависимостей — один cancelled-гард на
  // оба рендера (гонка async render'ов).
  useEffect(() => {
    let cancelled = false
    // Смена tree_id с прошлого прогона эффекта = переключение дерева
    // (TreeSwitcher → reloadTree): компонент НЕ перемонтируется, id
    // сверяется через ref. Граф со сменившимся id fit-ится заново — старым
    // zoom-состоянием чужой граф не накрываем.
    const treeChanged = (tree.tree_id ?? null) !== lastTreeIdRef.current
    lastTreeIdRef.current = tree.tree_id ?? null
    const rid = `ft-mermaid-${(idCounter.current += 1)}`
    const printRid = `ft-mermaid-print-${(idCounter.current += 1)}`
    ridRef.current = rid
    const mainTheme = theme === 'dark' ? 'dark' : 'default'

    // post-process: data-атрибуты людей и браков; интерактив — tabindex/
    // role/aria + Enter/Space открывает карточку. Печатная копия — только
    // классы/атрибуты (без фокуса и слушателей).
    const decorate = (container: HTMLElement, renderId: string, interactive: boolean) => {
      for (const [uuid, nid] of built.personNodeId) {
        const el = container.querySelector<SVGGElement>(`[id^="${renderId}-flowchart-${nid}-"]`)
        if (!el) continue
        el.setAttribute('data-ft-person', uuid)
        // Базовая обводка по полу (решение 19.12.2026): классы вешаются в
        // decorate, поэтому доходят и до экранной копии, и до печатной.
        const person = tree.people.find((p) => p.id === uuid)
        if (person?.gender === 'm') el.classList.add('ftGenderM')
        else if (person?.gender === 'f') el.classList.add('ftGenderF')
        if (!interactive) continue
        el.setAttribute('tabindex', '0')
        el.setAttribute('role', 'button')
        el.setAttribute(
          'aria-label',
          person ? `${person.name}${person.years ? `, ${displayYears(person.years)}` : ''}` : uuid,
        )
        el.addEventListener('keydown', (e: Event) => {
          const ke = e as KeyboardEvent
          if (ke.key === 'Enter' || ke.key === ' ') {
            ke.preventDefault()
            // Shift/Ctrl+Enter — вторая точка пути (та же жест, что клик с
            // модификатором через __ftPerson с capture-перехватом).
            if (ke.shiftKey || ke.ctrlKey || ke.metaKey) {
              togglePathPointRef.current(uuid)
              return
            }
            openPersonRef.current(uuid)
          }
        })
      }
      for (const u of built.unions) {
        const el = container.querySelector<SVGGElement>(`[id^="${renderId}-flowchart-${u.id}-"]`)
        if (!el) continue
        el.classList.add('ftUnion')
        el.setAttribute('data-ft-union', u.id)
        if (!interactive) continue
        // Клик по семье (решение 20.12.2026): DOM-слушатель (НЕ click-директива
        // mermaid — текст графа менять нельзя; wave1 считает узлы/рёбра и
        // snapshot-тесты). Подсвечивает супругов и детей семьи; повторный клик
        // — снятие (toggle внутри toggleFamilyRef).
        el.addEventListener('click', () => {
          toggleFamilyRef.current(u.id)
        })
      }
    }

    mermaid
      .render(rid, renderText)
      .then(async ({ svg, bindFunctions }) => {
        if (cancelled || !containerRef.current) return
        const tpl = document.createElement('template')
        tpl.innerHTML = svg
        containerRef.current.replaceChildren(...Array.from(tpl.content.childNodes))
        // mermaid 12: слушатели click-директив вешаются ТОЛЬКО через
        // bindFunctions(element); innerHTML заменил узлы — вешаем на каждом
        // рендере (старые слушатели уходят вместе со старыми узлами).
        bindFunctions?.(containerRef.current)
        decorate(containerRef.current, rid, true)
        // mermaid инлайн-ставит на svg width:100% + max-width:<прир.>px;
        // внутри .mermaid-viewport (width: max-content) 100% НЕ резолвится
        // (svg схлопывался до дефолтных 300px — весь граф сжимался) — переводим
        // max-width в явную ширину, тогда max-content вьюпорта получает
        // реальный размер, а fitView меряет настоящий габарит графа.
        const svgEl = containerRef.current.querySelector('svg')
        const mw = svgEl
          ? /max-width:\s*([\d.]+)px/.exec(svgEl.getAttribute('style') ?? '')
          : null
        if (svgEl && mw) svgEl.style.width = `${mw[1]}px`
        applyHighlightRef.current?.()
        // Правило владельца 26.12.2026 («при начале редактирования человека
        // сбрасывается масштаб графа»): data-перерисовка зум НЕ сбрасывает.
        // Пути data-обновления (live-save PersonDrawer: debounce 500 мс →
        // saveEditsNow → onMutated → App.reloadTree; поллинг ревизии; F5)
        // меняют tree-проп, а scale/panRef живут в этом компоненте и
        // переживают его. fitView зовём только пока вид не установлен (первый
        // рендер) либо при смене tree_id. Явные fit-ы живут мимо этого
        // гарда: кнопка «Вписать» в тулбаре и layout-рефиты RO-гарда
        // (сплиттер/resize при открытой карточке).
        if (!viewEstablishedRef.current || treeChanged) {
          fitView()
          viewEstablishedRef.current = true
        }
        setError(null)
        setLoading(false)
        // Печатная копия: light-тема, отдельный try/catch от main.
        try {
          mermaid.initialize(
            withLayoutOverrides({
              startOnLoad: false,
              securityLevel: 'loose',
              theme: 'default',
              flowchart: FLOWCHART_CONFIG,
              elk: ELK_CONFIG,
            }),
          )
          const { svg: printSvg } = await mermaid.render(printRid, renderText)
          if (cancelled || !printRef.current) return
          const ptpl = document.createElement('template')
          ptpl.innerHTML = printSvg
          printRef.current.replaceChildren(...Array.from(ptpl.content.childNodes))
          decorate(printRef.current, printRid, false)
        } catch {
          if (printRef.current) printRef.current.innerHTML = ''
        } finally {
          mermaid.initialize(
            withLayoutOverrides({
              startOnLoad: false,
              securityLevel: 'loose',
              theme: mainTheme,
              flowchart: FLOWCHART_CONFIG,
              elk: ELK_CONFIG,
            }),
          )
        }
      })
      .catch((e: unknown) => {
        if (cancelled) return
        setError(e instanceof Error ? e.message : String(e))
      })
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [renderText, theme])

  // applyHighlight держим в ref: рендер-эффект выше вызывает её, не
  // перечисляя в зависимостях (иначе лишние ре-рендеры при смене currentId
  // не нужны — highlight живёт в своём эффекте ниже).
  const applyHighlightRef = useRef<(() => void) | null>(null)

  const applyHighlight = useCallback(() => {
    const cont = containerRef.current
    if (!cont) return
    const personEls = Array.from(cont.querySelectorAll<SVGElement>('[data-ft-person]'))
    const unionEls = Array.from(cont.querySelectorAll<SVGElement>('[data-ft-union]'))
    const uuid = currentIdRef.current
    for (const el of personEls)
      el.classList.remove(
        'ftKin',
        'ftKinParentM',
        'ftKinParentF',
        'ftKinParentU',
        'ftKinChild',
        'ftKinSpouse',
        'ftCurrent',
        'ftPath',
      )
    for (const el of unionEls) el.classList.remove('ftKin', 'ftPath', 'ftCurrent')
    cont.querySelectorAll('.ftEdgeKin').forEach((el) => el.classList.remove('ftEdgeKin'))
    cont.querySelectorAll('.ftEdgePath').forEach((el) => el.classList.remove('ftEdgePath'))
    for (const el of personEls) {
      const uid = el.getAttribute('data-ft-person') ?? ''
      // ftCurrent = открытая карточка ИЛИ цель прыжка поиска (jumpId):
      // прыжок подсвечивает узел БЕЗ открытия drawer (условие дизайн-
      // ревью 20.12.2026); явный клик по другому узлу снимает jumpId.
      // При выбранной семье якоря персоны гаснут — режимы взаимоисключены
      // (решение владельца 20.12.2026): якорь клика остаётся один, на union-
      // узле семьи (ветка familyId ниже).
      el.classList.toggle(
        'ftCurrent',
        !selectedFamilyRef.current && (uid === uuid || uid === jumpIdRef.current),
      )
    }
    // Путь (волна 1): узлы/рёбра кратчайшего пути — ftPath/ftEdgePath.
    // Приоритет классов (явно): ftPath ПЕРЕКРЫВАЕТ ftCurrent и kin-категории
    // (правила в app.css стоят после и имеют ту же специфичность + !important);
    // ftEdgePath перекрывает ftEdgeKin. Без пути — прежняя логика круга.
    const path = pathResultRef.current
    if (path) {
      const pathPersons = new Set(path.personUuids)
      const pathUnions = new Set(path.unionNids)
      for (const el of personEls) {
        if (pathPersons.has(el.getAttribute('data-ft-person') ?? '')) {
          el.classList.add('ftPath')
        }
      }
      for (const el of unionEls) {
        if (pathUnions.has(el.getAttribute('data-ft-union') ?? '')) {
          el.classList.add('ftPath')
        }
      }
      for (const [from, to] of path.edges) {
        // BFS обходит граф в обе стороны, поэтому пара пути может идти в
        // обратную ориентацию относительно built.edges — id ребра mermaid
        // direction-sensitive, пробуем оба направления.
        const el =
          cont.querySelector(`[id^="${ridRef.current}-L_${from}_${to}_"]`) ??
          cont.querySelector(`[id^="${ridRef.current}-L_${to}_${from}_"]`)
        el?.classList.add('ftEdgePath')
      }
    }
    // Режим выбранной семьи (решение владельца 20.12.2026): клик по union-узлу
    // подсвечивает ОБА супруга и ВСЕХ детей этой семьи (familyKinOf — правило
    // атрибуции 18.12, те же рёбра, что рисует buildMermaid). Режимы
    // взаимоисключены: при выбранной семье круг персоны currentId НЕ рисуется
    // (клик по персоне сообщает null через onUnionSelect — см. openPersonRef
    // выше).
    const familyId = selectedFamilyRef.current
    if (familyId) {
      const kin = familyKinOf(tree, familyId)
      const spouseNids = kin.spouses.map((u) => built.personNodeId.get(u) ?? u)
      const childNids = kin.children.map((u) => built.personNodeId.get(u) ?? u)
      for (const el of personEls) {
        const uid = el.getAttribute('data-ft-person') ?? ''
        el.classList.toggle('ftKinSpouse', kin.spouses.includes(uid))
        el.classList.toggle('ftKinChild', kin.children.includes(uid))
      }
      const uEl = unionEls.find((el) => el.getAttribute('data-ft-union') === familyId)
      uEl?.classList.add('ftCurrent')
      // Рёбра «узел семьи ↔ супруг» и «узел семьи ↔ ребёнок»: пара из
      // built.edges (nid-пространство; spouseIds/children уже uuid → nidOf).
      const inFamily = new Set<string>([familyId, ...spouseNids, ...childNids])
      const rid = ridRef.current
      for (const [from, to] of built.edges) {
        if (!inFamily.has(from) || !inFamily.has(to)) continue
        const el = cont.querySelector(`[id^="${rid}-L_${from}_${to}_"]`)
        el?.classList.add('ftEdgeKin')
      }
      return
    }
    if (!uuid) return
    const kin = kinOf(tree, uuid)
    // Категории круга — своим классом на каждую (цвет в app.css): родители
    // ПО ПОЛУ, как точки в режиме «данные» (мужчина --male, женщина --female,
    // пол не задан --unknown), супруги accent (жёлтый), дети success (зелёный).
    const genderOf = new Map(tree.people.map((p) => [p.id, p.gender]))
    for (const el of personEls) {
      const uid = el.getAttribute('data-ft-person') ?? ''
      if (kin.parents.includes(uid)) {
        const g = genderOf.get(uid)
        el.classList.add(g === 'm' ? 'ftKinParentM' : g === 'f' ? 'ftKinParentF' : 'ftKinParentU')
      }
      el.classList.toggle('ftKinChild', kin.children.includes(uid))
      el.classList.toggle('ftKinSpouse', kin.partners.includes(uid))
    }
    for (const el of unionEls) {
      el.classList.toggle('ftKin', kin.unions.includes(el.getAttribute('data-ft-union') ?? ''))
    }
    // Рёбра цепочки: оба конца в множестве {персона, круг, её браки}.
    // built.edges — в nid-пространстве mermaid (P<i>/U<i>, см. mermaidGraph.ts),
    // а kinOf отдаёт uuid — переводим множество в nid, иначе inChain.has(nid)
    // всегда false и ftEdgeKin не вешался (баг, QA 19.12.2026). Union-узлы
    // kin.unions уже в форме U<i> — перевод через fallback (?? id) их не тронет.
    const nidOf = (id: string) => built.personNodeId.get(id) ?? id
    const inChain = new Set<string>([
      nidOf(uuid),
      ...kin.parents.map(nidOf),
      ...kin.children.map(nidOf),
      ...kin.partners.map(nidOf),
      ...kin.unions,
    ])
    const rid = ridRef.current
    for (const [from, to] of built.edges) {
      if (!inChain.has(from) || !inChain.has(to)) continue
      const el = cont.querySelector(`[id^="${rid}-L_${from}_${to}_"]`)
      el?.classList.add('ftEdgeKin')
    }
  }, [tree, built])
  applyHighlightRef.current = applyHighlight

  // Смена открытой карточки — только DOM-классы, без ре-рендера mermaid.
  useEffect(() => {
    applyHighlight()
  }, [currentId, applyHighlight])

  // Смена прыжка/пути — та же перекраска DOM-классами.
  useEffect(() => {
    applyHighlight()
  }, [jumpId, pathResult, applyHighlight])

  // Выбор семьи (20.12.2026): перекраска DOM-классами без ре-рендера.
  useEffect(() => {
    applyHighlight()
  }, [selectedFamily, applyHighlight])

  // Выбор семьи при смене дерева сбрасывает App (switchToTree/смена вида —
  // состояние unionCardId живёт там же, где selectedId): здесь сбрасывать
  // нечего, дублирования состояния нет (решение 26.12.2026).

  // Путь (волна 1): вторая точка выбрана → BFS по built.edges (неориенто-
  // ванный граф, union-узлы — узлы графа; чистая логика — graphPath.ts).
  // «Пути нет» — toast один раз на пару (повторные ре-рендеры не шумят).
  useEffect(() => {
    if (!pathStart || !pathEnd) {
      setPathResult(null)
      return
    }
    const path = shortestPathToNids(built, pathStart, pathEnd)
    setPathResult(path)
    const nameOf = (id: string) => tree.people.find((p) => p.id === id)?.name ?? id
    if (!path) {
      const key = `${pathStart}→${pathEnd}`
      if (lastNoPathRef.current !== key) {
        lastNoPathRef.current = key
        showToast(t('graph.pathNoneToast', { a: nameOf(pathStart), b: nameOf(pathEnd) }), 'info')
      }
    } else {
      lastNoPathRef.current = ''
    }
  }, [built, pathStart, pathEnd, tree, t])

  // Escape (волна 1): capture-фаза на window — ПЕРЕД drawer-слушателем
  // (он на bubble-фазе window; stopPropagation в capture гасит и его).
  // Приоритет: (1) открыт список поиска → закрыть его; (2) идёт выбор пути
  // (есть точка) и drawer закрыт → сбросить путь; (3) иначе — не
  // вмешиваемся: существующий сброс круга работает через закрытие drawer
  // (currentId → null → kin-классы снимаются applyHighlight); прыжковую
  // подсветку тихо гасим, не перехватывая клавишу.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return
      if (searchOpen) {
        e.stopPropagation()
        setSearchOpen(false)
        setActiveIdx(-1)
        return
      }
      const drawerOpen = currentIdRef.current !== null
      if ((pathStartRef.current !== null || pathEndRef.current !== null) && !drawerOpen) {
        e.stopPropagation()
        setPathStart(null)
        setPathEnd(null)
        setPathResult(null)
        return
      }
      if (jumpIdRef.current) setJumpId(null)
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [searchOpen])

  // Hover-тултип (делегирование на контейнер — он переживает подмену svg):
  // имя · годы · роль персоны под курсором; позиционируется относительно
  // .mermaid-wrap с учётом скролла. Показ мгновенный (класс is-visible),
  // уход — CSS-затухание ~1s (волна 2, правило владельца 20.12): mousemove
  // по пустому месту графа тоже гасит подсказку (фикс бага «виснет до
  // mouseleave контейнера»).
  useEffect(() => {
    const cont = containerRef.current
    const wrap = wrapRef.current
    const tip = tipRef.current
    if (!cont || !wrap || !tip) return
    const byId = new Map(tree.people.map((p) => [p.id, p]))
    let lastEl: Element | null = null
    const show = (e: MouseEvent) => {
      const el = (e.target as Element).closest?.('[data-ft-person]') ?? null
      if (!el) {
        // Уход мышки с узла в пустое место графа: снимаем is-visible —
        // запускается CSS-затухание ~1s (transition в базе .mermaid-tip).
        // Повторный hover во время затухания возвращает is-visible →
        // opacity мгновенно 1 (transition 0s в .mermaid-tip.is-visible),
        // затухание прерывается (желаемое поведение владельца 20.12).
        if (tip.classList.contains('is-visible')) {
          tip.classList.remove('is-visible')
          lastEl = null
        }
        return
      }
      const person = byId.get(el.getAttribute('data-ft-person') ?? '')
      if (!person) return
      if (el !== lastEl) {
        lastEl = el
        tip.textContent = [person.name, displayYears(person.years), person.role].filter(Boolean).join(' · ')
      }
      const r = wrap.getBoundingClientRect()
      const x = Math.max(0, Math.min(e.clientX - r.left + wrap.scrollLeft + 14, wrap.scrollLeft + r.width - 290))
      const y = Math.min(e.clientY - r.top + wrap.scrollTop + 18, wrap.scrollTop + r.height - 48)
      tip.style.left = `${x}px`
      tip.style.top = `${y}px`
      tip.classList.add('is-visible')
    }
    const hide = () => {
      lastEl = null
      tip.classList.remove('is-visible')
    }
    cont.addEventListener('mouseover', show)
    cont.addEventListener('mousemove', show)
    cont.addEventListener('mouseleave', hide)
    return () => {
      cont.removeEventListener('mouseover', show)
      cont.removeEventListener('mousemove', show)
      cont.removeEventListener('mouseleave', hide)
    }
  }, [tree])

  // Клик — единовременное присвоение при маунте; после drag-жеста mermaid
  // роняет синтетический click — suppressClickRef гасит его один тик.
  // Shift/Ctrl-клик (волна 1): capture-фаза на window перехватывает клик ДО
  // хука __ftPerson (click-директива mermaid срабатывает на bubbling-фазе
  // узла): точка пути выбирается, drawer НЕ открывается. Явный клик по узлу
  // снимает прыжковую подсветку другой персоны (jumpId).
  useEffect(() => {
    const onClickCapture = (e: MouseEvent) => {
      if (!e.shiftKey && !e.ctrlKey && !e.metaKey) return
      const el = (e.target as Element).closest?.('[data-ft-person]')
      if (!el) return
      const uuid = el.getAttribute('data-ft-person')
      if (!uuid) return
      e.preventDefault()
      e.stopPropagation()
      togglePathPointRef.current(uuid)
    }
    window.addEventListener('click', onClickCapture, true)
    const w = window as FtWindow
    w.__ftPerson = (uuid: string) => {
      if (suppressClickRef.current) return
      // Клик по персоне снимает выбор семьи (режимы взаимоисключены —
      // решение владельца 20.12.2026): openPersonRef сбрасывает его и
      // открывает карточку; подсветка круга персоны живёт сама.
      openPersonRef.current(uuid)
      setJumpId((prev) => (prev === uuid ? prev : null))
    }
    return () => {
      window.removeEventListener('click', onClickCapture, true)
      w.__ftPerson = undefined
    }
  }, [])

  // Drag-панорамирование (.mermaid-wrap): window-слушатели на время жеста,
  // БЕЗ pointer capture — capture перенацеливает click на элемент захвата и
  // убивал бы клик по узлу. Порог DRAG_THRESHOLD_PX отличает клик от жеста;
  // после жеста suppressClickRef гасит синтетический click mermaid (один тик).
  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return
    const d = dragRef.current
    d.active = true
    d.moved = false
    d.sx = e.clientX
    d.sy = e.clientY
    d.px = panRef.current.x
    d.py = panRef.current.y
    const move = (ev: PointerEvent) => {
      const dx = ev.clientX - d.sx
      const dy = ev.clientY - d.sy
      if (!d.moved && Math.hypot(dx, dy) > DRAG_THRESHOLD_PX) d.moved = true
      if (d.moved) {
        viewEstablishedRef.current = true // пользовательский пан — вид его
        wrapRef.current?.classList.add('dragging')
        panRef.current = { x: d.px + dx, y: d.py + dy }
        applyTransform()
      }
    }
    const up = () => {
      window.removeEventListener('pointermove', move)
      window.removeEventListener('pointerup', up)
      window.removeEventListener('pointercancel', up)
      d.active = false
      wrapRef.current?.classList.remove('dragging')
      if (d.moved) {
        suppressClickRef.current = true
        setTimeout(() => {
          suppressClickRef.current = false
        }, 0)
      }
    }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    window.addEventListener('pointercancel', up)
  }

  // Зум колёсиком: мультипликативный, с привязкой к курсору — точка под
  // курсором остаётся на месте. transform-origin 0 0 (app.css): контентная
  // точка v под курсором c: v = (c - pan)/s; после зума pan' = c - k*(c - pan),
  // k = ns/s. Нативный слушатель с passive:false — React-овский onWheel
  // пассивный, preventDefault в нём не работает (страница скроллилась бы
  // вместо зума). deltaMode=1 (строки) нормализуем в пиксели.
  useEffect(() => {
    const wrap = wrapRef.current
    if (!wrap) return
    const onWheel = (e: WheelEvent) => {
      e.preventDefault()
      const r = wrap.getBoundingClientRect()
      const cx = e.clientX - r.left + wrap.scrollLeft
      const cy = e.clientY - r.top + wrap.scrollTop
      const dy = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY
      const s = scaleRef.current || 1
      const ns = Math.min(MAX_SCALE, Math.max(MIN_SCALE, s * Math.exp(-dy * 0.0015)))
      if (ns === s) return
      viewEstablishedRef.current = true // пользовательский зум — вид его
      const k = ns / s
      panRef.current = {
        x: cx - k * (cx - panRef.current.x),
        y: cy - k * (cy - panRef.current.y),
      }
      scaleRef.current = ns // до рендера: два тика подряд не считают по старому scale
      setScale(ns)
    }
    wrap.addEventListener('wheel', onWheel, { passive: false })
    return () => wrap.removeEventListener('wheel', onWheel)
  }, [])

  // Печать: кнопка зовёт только window.print() — light-копия уже лежит в
  // .print-root (рендерится вместе с main на каждом изменении).
  const handlePrint = () => window.print()

  // Прыжок по результату поиска (волна 1 + M3, правило владельца 20.12):
  // центрирование узла + ftCurrent (jumpId). Drawer НЕ открывается
  // автоматически — только явным кликом по узлу (условие дизайн-ревью
  // 20.12.2026 до фичи D1: иначе второй вход в drawer-правку данных из
  // поиска). M3: правило зума поиска-прыжка — если текущий масштаб < 75%,
  // поднять до 75% и центрировать на человеке; если ≥ 75% — масштаб НЕ
  // менять, только позиционирование. scaleRef.current выставляем ДО рендера
  // (паттерн колёсика, см. onWheel): applyTransform сразу пишет новый
  // transform в DOM — centerOnNode меряет rect уже с новым масштабом.
  const handleSearchPick = (uuid: string) => {
    const target = Math.max(scaleRef.current || 1, 0.75)
    if (target > scaleRef.current) {
      scaleRef.current = target
      setScale(target)
      applyTransform()
    }
    centerOnNode(uuid)
    setJumpId(uuid)
    setSearchOpen(false)
    setActiveIdx(-1)
    searchInputRef.current?.blur()
  }

  // Сброс выбора пути (чип «×» и Escape).
  const resetPath = () => {
    setPathStart(null)
    setPathEnd(null)
    setPathResult(null)
  }

  const personName = (id: string) => tree.people.find((p) => p.id === id)?.name ?? id

  // SVG-экспорт: ВСЕГДА light (решение) — тема
  // экрана на экспорт не влияет. Источник: ПЕЧАТНАЯ копия (.print-root);
  // фолбэк на main — если print-рендер когда-то упал. Далее: xmlns/
  // xmlns:xlink при отсутствии, белый фон узлов + уменьшенный шрифт браков
  // <style>-ом (!important перебивает правила темы mermaid), XMLSerializer →
  // Blob → временный <a download>.click(), revokeObjectURL через setTimeout.
  const handleExportSvg = () => {
    const svg = printRef.current?.querySelector('svg') ?? containerRef.current?.querySelector('svg')
    if (!svg) return
    const clone = svg.cloneNode(true) as SVGSVGElement
    // mermaid инлайн-ставит max-width на svg (приоритет выше классового CSS):
    // в отдельном просмотрщике svg это ограничивало бы ширину — гасим на клоне.
    clone.style.maxWidth = 'none'
    if (!clone.getAttribute('xmlns')) clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
    if (!clone.getAttribute('xmlns:xlink')) {
      clone.setAttributeNS('http://www.w3.org/2000/xmlns/', 'xmlns:xlink', 'http://www.w3.org/1999/xlink')
    }
    // Белый фон узлов: правила темы mermaid лежат в <style> внутри svg
    // с селекторами вида `#<id> .node rect{fill:#1f2020}` (обычная
    // важность); наш appended-стиль стоит ПОСЛЕ и с !important — перебивает
    // их в автономном файле независимо от id/специфичности. Шрифт браков
    // (ftUnion) уменьшается тем же правилом.
    const st = document.createElementNS('http://www.w3.org/2000/svg', 'style')
    st.textContent =
      '.node rect,.node circle,.node ellipse,.node polygon,.node path{fill:#ffffff!important}' +
      '.ftUnion .nodeLabel,.ftUnion span,.ftUnion div,.ftUnion text{font-size:11px!important}'
    clone.appendChild(st)
    const xml = `<?xml version="1.0" encoding="UTF-8"?>\n${new XMLSerializer().serializeToString(clone)}`
    const blob = new Blob([xml], { type: 'image/svg+xml' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = svgFilename(tree.family_name)
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 0)
  }

  return (
    <>
      <div className="mermaid-toolbar">
        {/* Поиск в графе (волна 1): поле слева от кнопок (место выбрано так:
            зум/печать — правее по существующей раскладке; поиск — первое,
            что видит глаз, и dropdown результатов раскрывается вниз поверх
            графа, не сдвигая его). Живая фильтрация — personFilter (та же,
            что на экране «Данные»). Enter/клик по результату — прыжок:
            центрирование + ftCurrent, drawer НЕ открывается автоматически. */}
        <div className="mermaid-search">
          <input
            ref={searchInputRef}
            type="search"
            className="input mermaid-search-input"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              setActiveIdx(-1)
              setSearchOpen(true)
            }}
            onFocus={() => setSearchOpen(true)}
            onBlur={(e) => {
              // Клик по результату фокус не снимает (mousedown preventDefault),
              // поэтому blur = реальный уход из поля: закрываем список.
              const rt = e.relatedTarget as Node | null
              if (rt && searchBoxRef.current?.contains(rt)) return
              setSearchOpen(false)
            }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown') {
                e.preventDefault()
                setSearchOpen(true)
                setActiveIdx((i) => moveActiveIdx(i, 1, searchResults.length))
              } else if (e.key === 'ArrowUp') {
                e.preventDefault()
                setActiveIdx((i) => moveActiveIdx(i, -1, searchResults.length))
              } else if (e.key === 'Enter') {
                e.preventDefault()
                const r = resultAt(searchResults, activeIdx) ?? searchResults[0]
                if (r) handleSearchPick(r.id)
              }
            }}
            placeholder={t('graph.searchPh')}
            aria-label={t('graph.searchAria')}
          />
          {searchOpen && (searchResults.length > 0 || query.trim() !== '') && (
            <div className="mermaid-search-list" ref={searchBoxRef} role="listbox">
              {searchResults.length === 0 ? (
                <div className="mermaid-search-empty">{t('graph.noFound')}</div>
              ) : (
                searchResults.map((r, i) => (
                  <button
                    key={r.id}
                    type="button"
                    role="option"
                    aria-selected={i === activeIdx}
                    className={`mermaid-search-item${i === activeIdx ? ' is-active' : ''}`}
                    onMouseDown={(e) => {
                      // preventDefault: фокус остаётся в поле, blur-закрытие
                      // не сносит список до момента клика.
                      e.preventDefault()
                      handleSearchPick(r.id)
                    }}
                  >
                    <span className="mermaid-search-name">{r.name}</span>
                    {r.years ? <span className="mermaid-search-years">{displayYears(r.years)}</span> : null}
                  </button>
                ))
              )}
            </div>
          )}
        </div>
        {/* Чип пути (волна 1): виден при незавершённом выборе («выберите
            вторую персону»), при «пути нет» и при готовом пути (число рёбер
            со склонением). × — сброс. */}
        {(pathStart !== null || pathEnd !== null) && (
          <div className="mermaid-path-chip" role="status">
            <span className="mermaid-path-text">
              {pathStart !== null && pathEnd === null && t('graph.pathPickSecond')}
              {pathStart !== null && pathEnd !== null && pathResult === null &&
                t('graph.pathNone', { a: personName(pathStart), b: personName(pathEnd) })}
              {pathResult &&
                `${t('graph.path', {
                  a: personName(pathResult.personUuids[0]),
                  b: personName(pathResult.personUuids[pathResult.personUuids.length - 1]),
                })} · ${pathResult.edges.length} ${tp('graph.path.edges', pathResult.edges.length)}`}
            </span>
            <button
              type="button"
              className="mermaid-path-clear"
              aria-label={t('graph.resetPath')}
              onClick={resetPath}
            >
              ×
            </button>
          </div>
        )}
        <button type="button" className="btn btn-sm btn-black" onClick={handlePrint}>
          {t('graph.print')}
        </button>
        <button type="button" className="btn btn-sm btn-black" onClick={handleExportSvg}>
          SVG
        </button>
        <span className="mermaid-toolbar-spacer" />
        <button
          type="button"
          className="btn btn-sm btn-black"
          onClick={() => zoomBy(-ZOOM_STEP)}
          aria-label={t('graph.zoomOut')}
        >
          −
        </button>
        <span className="mermaid-zoom-pct">{Math.round(scale * 100)}%</span>
        <button
          type="button"
          className="btn btn-sm btn-black"
          onClick={() => zoomBy(ZOOM_STEP)}
          aria-label={t('graph.zoomIn')}
        >
          +
        </button>
        <button type="button" className="btn btn-sm btn-black" onClick={fitView}>
          {t('graph.fit')}
        </button>
        <button type="button" className="btn btn-sm btn-black" onClick={resetView}>
          100%
        </button>
        <button
          type="button"
          className="btn btn-sm btn-black"
          title={t('graph.direction')}
          onClick={() => setDir((d) => (d === 'TD' ? 'LR' : 'TD'))}
        >
          {dir === 'TD' ? t('graph.horizontal') : t('graph.vertical')}
        </button>
      </div>
      <div
        className="mermaid-wrap"
        ref={wrapRef}
        onPointerDown={onPointerDown}
      >
        {error !== null && (
          <pre className="mermaid-error">{`${error}\n\n${renderText}`}</pre>
        )}
        <div className="mermaid-viewport" ref={viewRef}>
          <div ref={containerRef} />
        </div>
        {loading && error === null && <div className="mermaid-loading">{t('graph.rendering')}</div>}
        <div className="mermaid-tip" ref={tipRef} />
      </div>
      {/* Печатная копия: light mermaid, видна только при печати (@media print). */}
      <div className="print-root" ref={printRef} />
      {/* Баннер-подсказка масштаба (M3, правило владельца 20.12): показ при
          scale < BANNER_SCALE (40%) — подсказка воспользоваться поиском
          (прыжок поднимет масштаб до 75%). «×» скрывает до восстановления
          масштаба ≥ 40% (dismissed сбрасывается эффектом по [scale]).
          Последний ребёнок фрагмента — после .mermaid-wrap, не мешает
          порядку toolbar/wrap (D0b); скрыт условно — на лейаут не влияет. */}
      {scale < BANNER_SCALE && !bannerDismissed && (
        <div className="graph-scale-hint" role="status">
          <span className="graph-scale-hint-text">
            {t('graph.scaleHint')}
          </span>
          <button
            type="button"
            className="graph-scale-hint-close"
            aria-label={t('graph.hideHint')}
            onClick={() => setBannerDismissed(true)}
          >
            ×
          </button>
        </div>
      )}
    </>
  )
}