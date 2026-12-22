// i18n — ресурсная архитектура переводов FamilyTree («Родовое»).
//
// КАК ДОБАВИТЬ ЯЗЫК (контрибьютору):
//   1. Скопируй src/i18n/locales/en.json в src/i18n/locales/<код>.json и переведи значения.
//   2. Готово — импорт.meta.glob подхватит файл автоматически, регистрация строкой НЕ нужна;
//      язык сам появится в поповере глобуса и в списке языков в настройках (самоназвание — ключ __name).
//   3. Кастомное правило плюрализации (если отличается от ru/one-other) — одна ветка в plurals.ts.
//
// Фреймворк переводов НЕ содержит: только реестр локалей, типизацию ключей (baseline —
// ru.json), стор языка (localStorage 'ft.lang', дефолт 'ru', safe try/catch), хук
// useLang() → { lang, setLang, t, tp, locales } и синхронизацию document.documentElement.lang.
// Компоненты вызывают только t()/tp() — при добавлении языка код UI не меняется никогда.
//
// Сообщения ошибок с бэкенда остаются русскими (серверный слой) и намеренно не
// переводятся — это зафиксировано в задаче i18n от 20.12.2026.

import { useCallback, useSyncExternalStore } from 'react'
import ru from './locales/ru.json'
import { pluralPick, type PluralForms } from './plurals.ts'

// ---------- Реестр локалей (авто-обнаружение) ----------

/** Все locale-ресурсы, eager-импортированные Vite (новый файл = новый язык). */
const modules = import.meta.glob('./locales/*.json', { eager: true }) as Record<
  string,
  { default: Record<string, unknown> }
>

/** Язык по имени файла: './locales/de.json' → 'de'. */
function codeOf(path: string): string {
  return path.split('/').pop()!.replace(/\.json$/, '')
}

/** Коды всех зарегистрированных локалей (порядок = порядок в реестре). */
export const LANG_CODES: string[] = Object.keys(modules)
  .map(codeOf)
  .sort()

// ---------- Типизация ключей (baseline — ru.json) ----------

/** Сообщения ru-локали (источник истины по ключам). */
export type Messages = typeof ru

/** Ключ сообщения; типобезопасен по ключам ru.json. */
export type MessageKey = keyof Messages & string

/** Язык: известные коды с автокомплитом + произвольный код новой локали. */
export type Lang = 'ru' | (string & {})

/** Описание локали для UI-реестров (глобус-поповер, список языков в настройках). */
export interface LocaleInfo {
  code: string
  /** Самоназвание языка из ресурса (ключ __name) — не хардкодим. */
  name: string
}

// ---------- Стор языка (localStorage 'ft.lang') ----------

const LANG_KEY = 'ft.lang'
const DEFAULT_LANG = 'ru'

/** safe-чтение: приватный режим / переполнение квоты не роняют UI (как viewPrefs). */
function storageGet(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function storageSet(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // хранилище недоступно — персист best-effort, UI не роняем
  }
}

/** Начальный язык: валидный код из реестра, иначе дефолт 'ru'. */
function initialLang(): Lang {
  const raw = storageGet(LANG_KEY)
  return raw !== null && (LANG_CODES as string[]).includes(raw) ? (raw as Lang) : DEFAULT_LANG
}

let current: Lang = initialLang()
const listeners = new Set<() => void>()

/** Применяет <html lang> (для скринридеров и гидов переводчика). */
function applyDocLang(lang: Lang): void {
  if (typeof document !== 'undefined') {
    document.documentElement.lang = lang
  }
}
applyDocLang(current)

/** Устанавливает язык: пишет ft.lang, синхронизирует <html lang>, будит подписчиков. */
export function setLang(lang: Lang): void {
  if (lang === current) return
  if (!(LANG_CODES as string[]).includes(lang)) return
  current = lang
  storageSet(LANG_KEY, lang)
  applyDocLang(lang)
  listeners.forEach((l) => l())
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

function getSnapshot(): Lang {
  return current
}

// ---------- Перевод ----------

/** Ресурс локали (messages); неизвестный код → ru (страховка, реестр его не допустит). */
function messagesOf(lang: Lang): Record<string, unknown> {
  const path = `./locales/${lang}.json`
  const mod = modules[path]
  if (mod) return mod.default
  return ru as unknown as Record<string, unknown>
}

/** Подстановка {placeholder} в шаблон сообщения. */
function interpolate(text: string, params?: Record<string, string | number>): string {
  if (!params) return text
  return text.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in params ? String(params[name]) : whole,
  )
}

/**
 * Переводит ключ текущему языку. params — подстановка плейсхолдеров {имя}.
 * Ключ вне ru-базы не типобезопасен (MessageKey); unknown-ключ в рантайме
 * вернул бы сам ключ — контрибьютор добавляет ключ во все локали сразу.
 */
export function t(key: MessageKey, params?: Record<string, string | number>, lang?: Lang): string {
  const l = lang ?? current
  const value = messagesOf(l)[key]
  if (typeof value !== 'string') return key
  return interpolate(value, params)
}

/**
 * Плюральный перевод: ключ указывает на объект форм {one, few?, many?, other?};
 * форма выбирается правилом локали (ru — pluralRu-логика, прочие — one/other).
 */
export function tp(
  key: MessageKey,
  n: number,
  lang?: Lang,
): string {
  const l = lang ?? current
  const forms = messagesOf(l)[key] as PluralForms | undefined
  if (!forms || typeof forms !== 'object') return key
  return pluralPick(forms, n, l)
}

/** Заголовок медиа по типу: ключ media.kind.<kind>; неизвестный тип → fallback.
 * Передан t — хелпер остаётся чистым (без обращения к текущему языку напрямую). */
export function kindTitle(
  kind: string,
  t: (key: MessageKey, params?: Record<string, string | number>) => string,
): string {
  const key = `media.kind.${kind}` as MessageKey
  const value = t(key)
  return value === key ? t('common.media') : value
}

/** Реестр локалей для UI (глобус-поповер, список языков в настройках): код + самоназвание. */
export function listLocales(): LocaleInfo[] {
  const infos: LocaleInfo[] = LANG_CODES.map((code) => {
    const name = messagesOf(code).__name
    return { code, name: typeof name === 'string' ? name : code }
  })
  // Дефолтный язык первым, остальные — по коду (детерминированный порядок).
  return infos.sort((a, b) => {
    if (a.code === DEFAULT_LANG) return -1
    if (b.code === DEFAULT_LANG) return 1
    return a.code.localeCompare(b.code)
  })
}

// ---------- Хук ----------

export interface LangStore {
  lang: Lang
  setLang: (lang: Lang) => void
  t: (key: MessageKey, params?: Record<string, string | number>) => string
  tp: (key: MessageKey, n: number) => string
  /** Реестр локалей (для реестров языка в UI). */
  locales: LocaleInfo[]
}

/**
 * Стор языка для компонентов: смена языка перерисовывает всё дерево
 * (useSyncExternalStore), строки — только через t()/tp().
 */
export function useLang(): LangStore {
  const lang = useSyncExternalStore(subscribe, getSnapshot, getSnapshot)
  const set = useCallback((l: Lang) => setLang(l), [])
  const tt = useCallback(
    (key: MessageKey, params?: Record<string, string | number>) => t(key, params, lang),
    [lang],
  )
  const ttp = useCallback((key: MessageKey, n: number) => tp(key, n, lang), [lang])
  return { lang, setLang: set, t: tt, tp: ttp, locales: listLocales() }
}