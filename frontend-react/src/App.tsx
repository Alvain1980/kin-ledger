// App — рендер дерева семьи графом mermaid (замена React Flow,
// продуктовое решение: полная замена RF).
//
// Пайплайн: GET /api/ui/settings + GET /api/tree (vite-прокси на :8770,
// только GET) → применение настроек (data-theme + CSS-переменные) →
// переключатель вида 'graph' | 'data' | 'notes' (Заметки, 25.12.2026): <MermaidGraph>
// (mermaid-рендер; клик по узлу человека → window.__ftPerson → setSelectedId —
// ТОТ ЖЕ путь открытия карточки, что и раньше по клику person-узла),
// <DataScreen> или <NotesScreen> (заметки дерева, 25.12.2026).
//
// Устарело вместе с RF и удалено: слой ручных позиций/drag (UI_DESIGN_
// DECISIONS §4), FitOnLoad, controlled nodes-мердж, фоновые оси супружеских
// пар. Раскладка полностью делегирована mermaid (graph TD → dagre).
// Дельта 20.12.2026 (настройки + i18n): ВСЕ ключи /api/ui/settings (контракт
// cd26535) применяются — applySettings выставляет data-theme и CSS-
// переменные на :root; правка настроек — через SettingsDrawer (patchSettings:
// optimistic PATCH + откат с toast); язык интерфейса — стор i18n (ft.lang).
// Дельта 21.12.2026 (security-слой): токен в localStorage
// ('familytree:token'), заголовок Authorization на всех запросах
// (authFetch); 401 → полноэкранный TokenGate; публичный GET /api/meta
// решает, нужен ли токен; meta.network_mode → баннер «Сервер доступен
// по сети».

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { Family, PersonWithMedia, ServerMeta, TreeResponse, UiSettings } from './api/types'
import MermaidGraph from './components/MermaidGraph'
import PersonDrawer from './components/PersonDrawer'
import UnionCard from './components/UnionCard'
import { ToastStack, showToast, errMessage } from './components/Toasts'
import TokenGate from './components/TokenGate'
import TreeSwitcher from './components/TreeSwitcher'
import SettingsDrawer, { FONT_STACKS } from './components/SettingsDrawer'
import LangPopover from './components/LangPopover'
import DataScreen from './screens/DataScreen'
import NotesScreen from './screens/NotesScreen'
import { useLang } from './i18n'
import { defaultStorage, loadView, saveView, type ViewMode } from './viewPrefs'
import { authFetch, getToken, onUnauthorized, setToken } from './api/token'
import { getRevision, revisionChanged } from './api/revision'
import { getDesktopToken } from './desktop'

// Дефолты = бэкенд (UiSettings в familytree/models.py, контракт cd26535);
// fallback, если /api/ui/settings недоступен (приложение не должно падать
// из-за одной ошибки). Значения применяются applySettings-ом на boot.
const DEFAULT_SETTINGS: UiSettings = {
  theme: 'dark',
  circle_size: 124,
  font_size: 14,
  texture_opacity: 1,
  mcp_enabled: false,
  font_family: 'sans',
}

/** Настройки грузятся НЕЗАВИСИМО от дерева (P-03): любая ошибка
 * (сеть, non-OK HTTP, битый JSON) → дефолты; дерево не падает из-
 * за сбоя настроек. */
async function loadSettings(): Promise<UiSettings> {
  try {
    const res = await authFetch('/api/ui/settings')
    if (!res.ok) return DEFAULT_SETTINGS
    return { ...DEFAULT_SETTINGS, ...(await res.json()) }
  } catch {
    return DEFAULT_SETTINGS
  }
}

/** Настройки → применение дешёвыми механизмами (дельта 20.12.2026):
 * data-theme + CSS-переменные на :root (дефолты переменных в app.css =
 * текущему виду до применения). Потребители: --font-ui → body (font_family);
 * --node-font-size → подписи узлов графа (font_size; union-узлы остаются
 * 11px — решение владельца 20.12); --circle-size → .avatar-preview
 * (circle_size); --texture-opacity → ::before-слой текстуры .mermaid-wrap
 * (texture_opacity). Тотального рефактора app.css нет — только переменные. */
function applySettings(s: UiSettings) {
  const root = document.documentElement
  root.setAttribute('data-theme', s.theme)
  root.style.setProperty('--font-ui', FONT_STACKS[s.font_family])
  root.style.setProperty('--node-font-size', `${s.font_size}px`)
  root.style.setProperty('--circle-size', `${s.circle_size}px`)
  root.style.setProperty('--texture-opacity', String(s.texture_opacity))
}

type LoadState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'unauthorized'; invalid: boolean }
  | { status: 'ready'; tree: TreeResponse; settings: UiSettings }

export default function App() {
  const [state, setState] = useState<LoadState>({ status: 'loading' })
  // Язык интерфейса (i18n-стор): строки топбара/статусов — через t()/tp().
  const { t, tp } = useLang()
  // id текущего дерева (макро-уровень): нужен reloadTree при мутациях и
  // TreeSwitcher. Обновляется при загрузке, переключении и перезапросе дерева.
  const currentTreeIdRef = useRef<string | null>(null)
  // Актуальные настройки для optimistic-патчей (зеркало state.settings).
  const settingsRef = useRef<UiSettings | null>(null)
  // Режим сервера (публичный GET /api/meta, security-слой 21.12.2026):
  // network_mode → баннер «Сервер доступен по сети»; auth_required →
  // TokenGate, если в браузере нет токена.
  const [meta, setMeta] = useState<ServerMeta | null>(null)
  // Ключ перезагрузки: инкремент после ввода токена в TokenGate — эффект
  // load() переподнимается уже с заголовком Authorization.
  const [reloadKey, setReloadKey] = useState(0)
  // Последняя известная ревизия БД (GET /api/revision, автообновление при
  // внешних изменениях 26.12.2026). null — ещё не получали (первая загрузка).
  const revisionRef = useRef<number | null>(null)
  // Ключ перезагрузки заметок: инкремент заставляет NotesScreen перечитать
  // заметки (refreshKey входит в deps его загрузочного эффекта).
  const [notesRefreshKey, setNotesRefreshKey] = useState(0)
  // Синхронизация ревизии (best-effort: ошибки глотаем — следующий опрос/
  // focus повторит). Вызывается ПЕРЕД запросом данных (начальная загрузка и
  // reloadTree): изменение, упавшее между синком и загрузкой, поймает
  // следующий опрос (лишняя перезагрузка безвредна), а синк после — риск
  // пропустить изменение.
  const syncRevision = useCallback(async () => {
    try {
      revisionRef.current = await getRevision()
    } catch {
      // сервер недоступен — пропускаем цикл
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    async function load() {
      try {
        // Публичный эндпоинт (без auth): режим сервера и нужен ли токен.
        let serverMeta: ServerMeta | null = null
        try {
          const metaRes = await fetch('/api/meta')
          if (metaRes.ok) serverMeta = (await metaRes.json()) as ServerMeta
        } catch {
          // бэкенд не поднялся — meta остаётся null, ошибку покажет /api/tree
        }
        if (cancelled) return
        setMeta(serverMeta)
        // Сервер требует токен, а в браузере его нет → экран ввода ключа
        // (не тратим запрос на /api/tree, который вернул бы 401).
        if (serverMeta?.auth_required && !getToken()) {
          // Автологин desktop-окна (W10, 24.12.2026): у pywebview-окна
          // ОТДЕЛЬНЫЙ localStorage (профиль storage_path в DATA_DIR,
          // exe_launcher.py), токен из браузера сюда не доезжает. Спрашиваем
          // актуальный токен у ланчера через js_api (desktop.ts: окно →
          // _DesktopJsApi.get_token). Токен получен → setToken и продолжаем
          // загрузку (проверка выше уже ложна → /api/tree с Authorization);
          // None/ошибка/таймаут (браузер, нет js_api) → TokenGate как раньше.
          const desktopToken = await getDesktopToken()
          if (cancelled) return
          if (desktopToken) {
            setToken(desktopToken)
          } else {
            setState({ status: 'unauthorized', invalid: false })
            return
          }
        }
        // Ревизия-базис (автообновление 26.12.2026): синк ДО запроса дерева —
        // изменение, упавшее между синком и загрузкой, поймает следующий
        // опрос (перезагрузка безвредна).
        await syncRevision()
        const [settings, treeRes] = await Promise.all([
          loadSettings(),
          authFetch('/api/tree'),
        ])
        if (cancelled) return
        if (treeRes.status === 401) {
          // Ключ неверный (authFetch уже стёр токен): гейт с ошибкой.
          setState({ status: 'unauthorized', invalid: true })
          return
        }
        if (!treeRes.ok) {
          throw new Error(`/api/tree → HTTP ${treeRes.status}`)
        }
        const tree = (await treeRes.json()) as TreeResponse
        if (!cancelled) {
          currentTreeIdRef.current = tree.tree_id ?? null
          setState({ status: 'ready', tree, settings })
        }
      } catch (e) {
        if (!cancelled) {
          setState({
            status: 'error',
            message: e instanceof Error ? e.message : String(e),
          })
        }
      }
    }
    load()
    return () => {
      cancelled = true
    }
  }, [reloadKey])

  // 401 с ЛЮБОГО authFetch в рантайме (мутации из глубины дерева) — токен
  // уже стёрт, показываем TokenGate поверх UI.
  useEffect(
    () =>
      onUnauthorized(() => {
        setState({ status: 'unauthorized', invalid: true })
      }),
    [],
  )

  // Ввод ключа в TokenGate: сохраняем и перезапускаем загрузку с новым
  // заголовком Authorization.
  const handleTokenSubmit = useCallback((token: string) => {
    setToken(token)
    setReloadKey((k) => k + 1)
  }, [])

  // Настройки — эффект (не side effect внутри useMemo). applySettings идемпотентен:
  // повторный прогон при ready выставляет те же CSS-переменные.
  useEffect(() => {
    if (state.status === 'ready') {
      settingsRef.current = state.settings
      applySettings(state.settings)
    }
  }, [state])

  // ---------- Вид (граф ↔ данные ↔ заметки) ----------
  // Дефолт — экран «Данные»; граф доступен по
  // переключателю в топбаре.
  // Продуктовое решение: помнить режим между F5 — viewPrefs.ts (localStorage,
  // ключ ft.view); без бэкенда и без разделения пользователей. Первый визит / битое
  // значение → DEFAULT_VIEW ('data'); недоступное хранилище (приватный режим) не роняет
  // приложение.
  const [view, setView] = useState<ViewMode>(() => loadView(defaultStorage))
  // Персист при смене вида. Выбран useEffect, а не обёртка setView: единая точка
  // покрывает все места вызова (включая будущие); лишняя запись прочитанного при
  // mount идемпотентна (то же значение) — допустимо.
  useEffect(() => {
    saveView(defaultStorage, view)
  }, [view])

  // ---------- Drawer персоны (перенос legacy drawer.js, этап 1) ----------
  // selectedId = открытая персона (клик по узлу mermaid-графа); null — закрыт.
  const [selectedId, setSelectedId] = useState<string | null>(null)

  // ---------- Боковая карточка союза (решение владельца 26.12.2026) ----------
  // Клик по union-узлу графа ОТКРЫВАЕТ карточку союза UnionCard: unionCardId =
  // id union-узла U<i> (i — индекс в tree.families, как строит buildMermaid).
  // Повторный клик по тому же узлу закрывает карточку, другой узел —
  // переключает; клик по узлу персоны сообщает null (режимы взаимоисключены).
  // Правило владельца 26.12 «какой блок активен, та карточка справа»: правая
  // панель ОДНА — открытие союза закрывает карточку человека (и наоборот:
  // клик по персоне сбрасывает союз в MermaidGraph.openPersonRef; кнопка
  // супруга внутри UnionCard тоже закрывает карточку союза).
  // Единый источник состояния — здесь: MermaidGraph лишь сообщает клики
  // (проп onUnionSelect), подсветка супругов/детей читает тот же проп
  // selectedFamily (поведение highlight 20.12.2026 не тронуто).
  const [unionCardId, setUnionCardId] = useState<string | null>(null)
  const handleUnionSelect = useCallback((unionId: string | null) => {
    const opening = unionId !== null && unionId !== unionCardId
    setUnionCardId((prev) => (prev === unionId ? null : unionId))
    if (opening) setSelectedId(null)
  }, [unionCardId])
  // Семья для карточки: разбор U<i> → tree.families[i]. Битый id или семья вне
  // массива (внешняя мутация, смена дерева) → null: карточка не рендерится
  // (тихо, тот же паттерн F4, что personGone у PersonDrawer).
  const unionCardFamily = useMemo<Family | null>(() => {
    if (state.status !== 'ready' || !unionCardId) return null
    const m = /^U(\d+)$/.exec(unionCardId)
    if (!m) return null
    return state.tree.families[Number(m[1])] ?? null
  }, [state, unionCardId])

  // Drawer и карточка союза принадлежат виду графа: при смене вида закрываем
  // оба (в виде «Данные» выбор живёт в ленте DataScreen, id здесь не
  // используются).
  useEffect(() => {
    setSelectedId(null)
    setUnionCardId(null)
  }, [view])

  // Единая точка перезапроса после любой мутации (legacy onMutated):
  // GET /api/tree → setState ready (MermaidGraph перерисует текст).
  // focusId → открыть drawer созданной персоны. Возвращает новое дерево
  // (drawer'у нужен дифф people до/после для определения нового id).
  // seq-guard: только самый свежий запрос меняет state (гонка параллельных
  // мутаций — legacy этого не гасил).
  const reloadSeq = useRef(0)
  const reloadTree = useCallback(async (opts?: { focusId?: string; treeId?: string }): Promise<TreeResponse | null> => {
    const seq = ++reloadSeq.current
    // Текущее дерево: явный treeId (переключение) либо то, что открыто сейчас.
    // Без этого мутация во втором дереве перезапросила бы первое (дефолт бэка).
    const treeId = opts?.treeId ?? currentTreeIdRef.current
    const url = treeId ? `/api/tree?tree_id=${encodeURIComponent(treeId)}` : '/api/tree'
    // Синк ревизии перед запросом данных (автообновление 26.12.2026): наша
    // собственная запись не должна быть воспринята «внешней» на следующем
    // опросе (иначе — лишний перерисовка графа); изменение, упавшее между
    // синком и загрузкой, поймает следующий опрос.
    await syncRevision()
    try {
      const res = await authFetch(url)
      // 401: authFetch стёр токен и поднял familytree:unauthorized (TokenGate);
      // тост об ошибке не нужен — экран ключа уже на переднем плане.
      if (res.status === 401) return null
      if (!res.ok) throw new Error(`/api/tree → HTTP ${res.status}`)
      const tree = (await res.json()) as TreeResponse
      if (seq !== reloadSeq.current) return tree
      currentTreeIdRef.current = tree.tree_id ?? null
      setState((prev) =>
        prev.status === 'ready' ? { status: 'ready', tree, settings: prev.settings } : prev,
      )
      if (opts?.focusId) setSelectedId(opts.focusId)
      return tree
    } catch (err) {
      // Ревью 12.12 F3: после успешной мутации перезапрос иногда падает —
      // пользователь иначе видит устаревшее дерево без объяснения.
      showToast(errMessage(err), 'error')
      return null
    }
  }, [])

  // Открытая персона: сначала в людях дерева, затем в isolated. Изолированные
  // (нуль рёбер) в people не входят (фильтр бэка 12.12), но это именно те, кого
  // только что создали через «+ Добавить человека» — без fallback карточка
  // новосозданного не открылась бы. isolated несут media (фикс 15.12);
  // media ?? [] — страховка на случай старой выдачи без обёртки.
  const selectedPerson = useMemo<PersonWithMedia | null>(() => {
    if (state.status !== 'ready' || !selectedId) return null
    const inTree = state.tree.people.find((p) => p.id === selectedId)
    if (inTree) return inTree
    const iso = (state.tree.isolated || []).find((p) => p.id === selectedId)
    return iso ? { ...iso, media: iso.media ?? [] } : null
  }, [state, selectedId])

  // ---------- Настройки: optimistic PATCH (дельта 20.12.2026) ----------
  // Единая точка правки любого ключа /api/ui/settings: мгновенный optimistic
  // setState (UI живёт на лету, applySettings эффектом [state]), затем PATCH;
  // при ошибке — откат к снимку до патча + toast. theme-тогг топбара и все
  // контролы SettingsDrawer идут через эту функцию (один стор настроек).
  // Гонка двух быстрых патчей не сериализуется сознательно (контролы
  // дискретны; последний PATCH побеждает на бэкенде).
  const patchSettings = useCallback(async (patch: Partial<UiSettings>) => {
    const prev = settingsRef.current
    if (!prev) return
    setState((s) =>
      s.status === 'ready' ? { ...s, settings: { ...s.settings, ...patch } } : s,
    )
    try {
      const res = await authFetch('/api/ui/settings', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      })
      // 401: токен стёрт, TokenGate покажет onUnauthorized — откат тихий.
      if (res.status === 401) return
      if (!res.ok) throw new Error(`/api/ui/settings → HTTP ${res.status}`)
    } catch (err) {
      // Настройка не применилась — откат к снимку и сообщение пользователю.
      setState((s) => (s.status === 'ready' ? { ...s, settings: prev } : s))
      showToast(errMessage(err), 'error')
    }
  }, [])

  // ---------- Тема (быстрая победа топбара, 20.12.2026) ----------
  // PATCH /api/ui/settings (частичное слияние; бэкенд валидирует theme —
  // невалидная даёт 422, см. smoke_test.py). После успеха обновляем state:
  // MermaidGraph перерисовывает mermaid по prop theme (эффекты [theme] и
  // [renderText, theme]), data-theme применяется эффектом [state] — полный
  // reload НЕ нужен (капкан «fill от прежнего рендера» был про правку raw
  // атрибута в DOM в обход state).
  const toggleTheme = useCallback(async () => {
    const cur = settingsRef.current
    if (!cur) return
    await patchSettings({ theme: cur.theme === 'dark' ? 'light' : 'dark' })
  }, [patchSettings])

  // ---------- Панель настроек (дельта 20.12.2026) ----------
  const [settingsOpen, setSettingsOpen] = useState(false)

  // ADDITIVE-импорт (feat/import-as-new-tree): после успешного импорта
  // список деревьев устарел — remount TreeSwitcher (key) перезапрашивает
  // /api/trees, новые деревья сразу видны в переключателе.
  const [treesKey, setTreesKey] = useState(0)
  const handleDataImported = useCallback(() => setTreesKey((k) => k + 1), [])

  // ---------- Автообновление при внешних изменениях (26.12.2026) ----------
  // Опрос GET /api/revision каждые ~5 секунд + одноразовая проверка на
  // window focus (фоновая вкладка троттлит таймеры — на фокусе проверяем
  // сразу). Значение изменилось → перезагружаем дерево (reloadTree),
  // заметки (notesRefreshKey → NotesScreen) и список деревьев (treesKey →
  // TreeSwitcher). Только в состоянии 'ready' (на loading/unauthorized
  // опрос не идёт); guard inFlight — фокус во время опроса не дублирует
  // запрос. Own-mutations гасятся синком ревизии в reloadTree.
  useEffect(() => {
    if (state.status !== 'ready') return
    let inFlight = false
    const check = async () => {
      if (inFlight) return
      inFlight = true
      try {
        const next = await getRevision()
        if (revisionChanged(revisionRef.current, next)) {
          revisionRef.current = next
          void reloadTree()
          setNotesRefreshKey((k) => k + 1)
          setTreesKey((k) => k + 1)
        } else {
          revisionRef.current = next
        }
      } catch {
        // сетевая ошибка — пропускаем цикл; следующий опрос/focus повторит
      } finally {
        inFlight = false
      }
    }
    const onFocus = () => void check()
    const timer = window.setInterval(() => void check(), 5000)
    window.addEventListener('focus', onFocus)
    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', onFocus)
    }
  }, [state.status, reloadTree])

  // ---------- Хоткей F5: принудительное обновление фронта (владелец 26.12.2026) ----------
  // Автообновление следит за /api/revision, но правки БД, сделанные мимо
  // бэкенда (ручной SQL), счётчик не бампают — фронт их не видит, граф
  // остаётся старым. В desktop-окне pywebview нативная перезагрузка страницы
  // тоже не привязана. Хоткей прогоняет тот же триплет, что и попадание
  // опроса: дерево (граф), заметки, список деревьев. preventDefault заменяет
  // нативный reload браузера in-app-обновлением (вид и выбор сохраняются);
  // e.repeat не даёт спамить зажатой клавишей.
  useEffect(() => {
    if (state.status !== 'ready') return
    const onKey = (e: KeyboardEvent) => {
      // Модификаторы не перехватываем: Ctrl+F5 (hard reload) и прочие
      // сочетания остаются нативными (advisory ревью 26.12.2026)
      if (e.key !== 'F5' || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return
      e.preventDefault()
      void reloadTree().then((tree) => {
        if (tree) showToast(t('app.refreshed'))
      })
      setNotesRefreshKey((k) => k + 1)
      setTreesKey((k) => k + 1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [state.status, reloadTree, t])

  // Переключение дерева (макро-уровень): выбранная персона И карточка союза
  // привязаны к предыдущему дереву (U<i> — индекс в families ЭТОГО дерева) —
  // сбрасываем оба и перезагружаем дерево.
  const switchToTree = useCallback(
    async (treeId: string) => {
      setSelectedId(null)
      setUnionCardId(null)
      currentTreeIdRef.current = treeId
      await reloadTree({ treeId })
    },
    [reloadTree],
  )

  // Security-слой (21.12.2026): сервер требует ключ, а в браузере его нет
  // (или ключ неверный) — полноэкранный ввод вместо UI. meta (W10) — для
  // сценарного хинта TokenGate (network/file/env).
  if (state.status === 'unauthorized') {
    return <TokenGate onSubmit={handleTokenSubmit} invalid={state.invalid} meta={meta} />
  }

  if (state.status === 'loading') {
    return <div className="app-status">{t('app.loading')}</div>
  }

  if (state.status === 'error') {
    return (
      <div className="app-status app-status-error">
        <h1>{t('app.backendDown')}</h1>
        <p>{state.message}</p>
        <p>
          {t('app.backendHint1')} <code>python run.py</code> {t('app.backendHint2')}{' '}
          <code>FamilyTree/</code> {t('app.backendHint3')}
        </p>
      </div>
    )
  }

  const { tree, settings } = state

  return (
    <div className="app">
      {/* Security-слой (21.12.2026): сервер слушает сеть — предупреждающий
          баннер. Ключ вводится через TokenGate, запросы уходят с Bearer. */}
      {meta?.network_mode && (
        <div className="network-banner" role="status">
          <span className="network-banner-icon" aria-hidden="true">⚠</span>
          <span>{t('network.banner')}</span>
          <span className="network-banner-hint">{t('network.bannerHint')}</span>
        </div>
      )}
      <header className="topbar">
        <div className="topbar-left">
          <TreeSwitcher
            key={treesKey}
            currentTreeId={tree.tree_id ?? null}
            onSelectTree={(id) => void switchToTree(id)}
          />
          <span className="family-name">{tree.family_name}</span>
          <span className="tree-meta">
            {t('app.meta', {
              people: tree.stats.people_count,
              gens: tree.stats.generations,
              familiesCount: tree.families.length,
              unionForm: tp('app.meta.unions', tree.families.length),
            })}
          </span>
        </div>
        <div className="topbar-right">
          <LangPopover />
          <button
            type="button"
            className="theme-toggle-btn"
            onClick={() => void toggleTheme()}
            title={settings.theme === 'dark' ? t('app.themeToLight') : t('app.themeToDark')}
            aria-label={t('app.themeTitle')}
          >
            {/* Иконка = ТЕКУЩАЯ тема (дизайн-ревью, план 0.1): ☾ в тёмной,
                ☀ в светлой; title — целевое состояние (действие кнопки). */}
            {settings.theme === 'dark' ? '☾' : '☀'}
          </button>
          <button
            type="button"
            className="icon-btn settings-gear-btn"
            onClick={() => setSettingsOpen(true)}
            title={t('settings.title')}
            aria-label={t('settings.title')}
          >
            ⚙
          </button>
          <div className="view-toggle" role="tablist" aria-label={t('app.viewMode')}>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'data'}
              className={`view-toggle-btn${view === 'data' ? ' is-active' : ''}`}
              onClick={() => setView('data')}
            >
              {t('app.viewData')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'graph'}
              className={`view-toggle-btn${view === 'graph' ? ' is-active' : ''}`}
              onClick={() => setView('graph')}
            >
              {t('app.viewGraph')}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={view === 'notes'}
              className={`view-toggle-btn${view === 'notes' ? ' is-active' : ''}`}
              onClick={() => setView('notes')}
            >
              {t('app.viewNotes')}
            </button>
          </div>
        </div>
      </header>

      {/* D2 (волна 2): экран «Граф» — флекс-раскладка .graph-layout:
          граф-колонка (.graph-main: тулбар + вьюпорт) + боковая колонка
          карточки (PersonDrawer). На десктопе drawer — колонка layout и
          сжимает граф, а не накрывает его (app.css, @media min-width:768px);
          на мобильном drawer остаётся full-screen sheet (M2, fixed).
          Карточка союза (решение владельца 26.12.2026): между графом и
          карточкой — сплиттер (первый ребёнок UnionCard), ширина персистится
          в localStorage; клик-открытие/закрытие карточки граф НЕ рефит-ит
          (правило владельца 26.12: зум сохраняется), refit остаётся за drag
          сплиттера и шириной окна при открытой карточке (гард ResizeObserver
          в MermaidGraph). */}
      {view === 'graph' ? (
        <div className="graph-layout">
          <div className="graph-main">
            <MermaidGraph
              tree={tree}
              currentId={selectedId}
              onOpenPerson={setSelectedId}
              // Боковая карточка союза (26.12.2026): состояние выбора живёт
              // здесь (unionCardId) — граф лишь сообщает клики, подсветка
              // супругов/детей читает selectedFamily как раньше.
              selectedFamily={unionCardId}
              onUnionSelect={handleUnionSelect}
              theme={settings.theme}
            />
          </div>
          {/* key = id семьи: при переключении союза карточка перемонтируется —
              черновики не текут между союзами. Семья исчезла (внешняя
              мутация) → unionCardFamily null, карточка тихо не рендерится. */}
          {unionCardFamily && (
            <UnionCard
              key={unionCardFamily.id}
              tree={tree}
              family={unionCardFamily}
              onMutated={reloadTree}
              onClose={() => setUnionCardId(null)}
              // Кнопка супруга: активным становится блок персоны → карточка
              // союза закрывается (правило владельца 26.12: правая панель одна)
              onOpenPerson={(id) => {
                setUnionCardId(null)
                setSelectedId(id)
              }}
            />
          )}
          <PersonDrawer
            tree={tree}
            person={selectedPerson}
            onMutated={reloadTree}
            onClose={() => setSelectedId(null)}
            // selectedId задан, но персоны нигде нет → персона исчезла
            // (внешняя мутация): закрытие drawer'а должно быть тихим (F4).
            personGone={selectedId !== null && selectedPerson === null}
          />
        </div>
      ) : view === 'notes' ? (
        <NotesScreen treeId={tree.tree_id ?? ''} refreshKey={notesRefreshKey} />
      ) : (
        <DataScreen tree={tree} onMutated={reloadTree} />
      )}

      {/* Панель настроек (дельта 20.12.2026): правый drawer; закрытие —
          Esc/фон/крестик внутри компонента. */}
      <div
        className={`settings-backdrop${settingsOpen ? ' open' : ''}`}
        aria-hidden="true"
        onClick={() => setSettingsOpen(false)}
      />
      <SettingsDrawer
        open={settingsOpen}
        settings={settings}
        onPatch={(patch) => void patchSettings(patch)}
        onClose={() => setSettingsOpen(false)}
        onImported={handleDataImported}
        version={meta?.version ?? null}
      />
      <ToastStack />
    </div>
  )
}