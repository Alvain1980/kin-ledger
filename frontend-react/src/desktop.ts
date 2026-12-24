// desktop.ts — мост фронт ↔ бэкенд pywebview-окна (W10, автологин первого
// запуска, 24.12.2026).
//
// Окно desktop (exe_launcher.py: webview.start(private_mode=False,
// storage_path=DATA_DIR/webview-storage)) имеет ОТДЕЛЬНЫЙ localStorage —
// профиль отдельно от системного браузера, поэтому токен, введённый ранее в
// браузере, сюда не попадает. Ланчер отдаёт актуальный токен через js_api
// (_DesktopJsApi.get_token в exe_launcher.py): фронт запрашивает его один
// раз и входит автоматически. Безопасность: токен не логируется, не попадает
// в URL/HTML — get_token есть in-process вызов окно ↔ фронт.
//
// Паттерн готовности (pywebview 6.2.1, js/finish.js): после загрузки страницы
// бэкенд инжектит window.pywebview._createApi(...) и диспатчит на window
// CustomEvent 'pywebviewready'. К моменту выполнения скриптов страницы api
// ещё может НЕ быть инжектом (гонка), а событие — успеть выстрелить раньше
// подписки, поэтому два канала + таймауты:
//   1. fast path — api уже инжекчен (window.pywebview.api.get_token есть);
//   2. событие 'pywebviewready' (подписываемся до инжекта);
//   3. polling window.pywebview.api (страховка: событие пропущено/другой
//      бэкенд; заодно ловит ПОЗДНИЙ инжект самого объекта window.pywebview).
// Десктоп-детект: наличие window.pywebview. Обычный браузер: объект не
// появляется — ждём лишь короткий grace-период (поздний инжект у десктопа
// всё же возможен), затем null → TokenGate беззатратно.
//
// Storage-safe: весь доступ к window — в try/catch (приватный режим/iframe).

/** js_api-поверхность ланчера (_DesktopJsApi): get_token + backup (feat/data-backup, пункт B). */
export interface DesktopApi {
  get_token: () => unknown
}

/** Backup-методы js_api (_DesktopJsApi, пункт B волны feat/data-backup;
 * additive-разделение с feat/import-as-new-tree): выбор пути — нативные
 * диалоги (pick), импорт — по готовому пути (подтверждение в ConfirmDialog
 * делает UI ДО записи в БД). Результаты — dict {"ok": ...} (контракт
 * «методы не бросают наружу»). */
export interface DesktopBackupApi {
  backup_export: () => Promise<unknown>
  backup_pick_archive: () => Promise<unknown>
  backup_pick_folder: () => Promise<unknown>
  backup_import_archive: (path: string) => Promise<unknown>
  backup_import_folder: (path: string) => Promise<unknown>
}

interface PywebviewWindow extends Window {
  pywebview?: {
    api?: DesktopApi
  }
}

/** Опции ожидания (тесты подкручивают таймауты; App использует дефолты). */
export interface DesktopTokenOptions {
  /** Сколько ждать появления объекта window.pywebview (поздний инжект), мс. */
  graceMs?: number
  /** Сколько ждать api.get_token после появления объекта, мс. */
  timeoutMs?: number
}

const DEFAULT_GRACE_MS = 1500
const DEFAULT_TIMEOUT_MS = 5000
const POLL_INTERVAL_MS = 50

/** Есть ли объект window.pywebview (инжект бэкендом) — десктоп-детект. */
function hasPywebview(): boolean {
  try {
    return typeof window !== 'undefined' && Boolean((window as PywebviewWindow).pywebview)
  } catch {
    return false
  }
}

/** Текущий api с get_token; null — ещё не инжекчен. */
function currentApi(): DesktopApi | null {
  try {
    if (typeof window === 'undefined') return null
    const api = (window as PywebviewWindow).pywebview?.api
    return typeof api?.get_token === 'function' ? api : null
  } catch {
    return null
  }
}

/** Токен из desktop-окна; null — нет pywebview / нет токена / ошибка / таймаут.
 *
 * Вызывающий (App.load) при null ведёт себя как раньше — показывает
 * TokenGate. Ошибки get_token гасятся (контракт js_api — метод не бросает,
 * но страхуемся и мы): промис всегда резолвится, никогда не реджектится.
 */
export function getDesktopToken(opts: DesktopTokenOptions = {}): Promise<string | null> {
  const graceMs = Math.max(0, opts.graceMs ?? DEFAULT_GRACE_MS)
  const timeoutMs = Math.max(0, opts.timeoutMs ?? DEFAULT_TIMEOUT_MS)
  return new Promise((resolve) => {
    if (typeof window === 'undefined') {
      resolve(null)
      return
    }
    const win = window as PywebviewWindow
    let done = false
    let requested = false // get_token вызывался ли уже (гонка каналов)
    let poll: ReturnType<typeof setInterval> | null = null
    let hardDeadline: number | null = null // ставится при появлении объекта
    const graceDeadline = Date.now() + graceMs

    const finish = (token: string | null) => {
      if (done) return
      done = true
      try {
        win.removeEventListener('pywebviewready', onReady)
      } catch {
        // окно закрывается — слушатель и так умрёт
      }
      if (poll !== null) clearInterval(poll)
      resolve(token)
    }

    /** Вызвать get_token один раз; результат/ошибка/пустая строка → finish. */
    const acceptApi = (api: DesktopApi | null) => {
      if (done || requested || !api) return
      requested = true
      void Promise.resolve()
        .then(() => api.get_token())
        .then((token) => finish(typeof token === 'string' && token.length > 0 ? token : null))
        .catch(() => finish(null))
    }

    const onReady = () => acceptApi(currentApi())

    // Fast path: api уже инжекчен — без слушателей и таймеров.
    const early = currentApi()
    if (early) {
      acceptApi(early)
      return
    }

    try {
      win.addEventListener('pywebviewready', onReady)
    } catch {
      // слушатель не зарегистрировался — остаётся polling
    }

    poll = setInterval(() => {
      if (done) return
      const api = currentApi()
      if (api) {
        acceptApi(api)
        return
      }
      if (hasPywebview()) {
        // Объект появился — ждём api до hardDeadline (таймер ставим один раз).
        if (hardDeadline === null) hardDeadline = Date.now() + timeoutMs
        if (Date.now() >= hardDeadline) finish(null)
        return
      }
      // Объекта нет: обычный браузер (или поздний инжект не пришёл) —
      // по истечении grace-периода сдаёмся в TokenGate.
      if (Date.now() >= graceDeadline) finish(null)
    }, POLL_INTERVAL_MS)
  })
}

/** Текущий api с backup-методами; null — не десктоп-окно / api ещё не
 * инжекчен / методов нет. Детект — тот же паттерн, что у getDesktopToken
 * (window.pywebview, W10): обычный браузер объект не получает → null.
 *
 * Полный набор (все пять методов) обязателен: ADDITIVE-разделение
 * (feat/import-as-new-tree) — импорт идёт ПОСЛЕ выбора пути через pick-
 * диалог и ConfirmDialog; partial-набор (например, только import без pick)
 * => null, чтобы UI не показывал импорт, который не сможет запросить путь. */
export function getDesktopBackupApi(): DesktopBackupApi | null {
  try {
    if (typeof window === 'undefined') return null
    const api = (window as PywebviewWindow).pywebview?.api as
      | (DesktopApi & Partial<DesktopBackupApi>)
      | undefined
    if (!api) return null
    const required = [
      'backup_export',
      'backup_pick_archive',
      'backup_pick_folder',
      'backup_import_archive',
      'backup_import_folder',
    ] as const
    for (const key of required) {
      if (typeof api[key] !== 'function') return null
    }
    return api as DesktopBackupApi
  } catch {
    return null
  }
}