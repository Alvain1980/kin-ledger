// mediaNav.ts — чистая логика просмотра медиа: wrap-around навигация стрелками
// (модалка viewer и инлайн-развёртка PDF ленты), хранение отметок «просмотрено»
// по человеку в sessionStorage (живут до закрытия вкладки; перезагрузка в той
// же вкладке их сохраняет, новая вкладка — начинает заново) и ручной поворот
// фото: нормализация градусов + сессийный Map mediaId→rotation.
//
// Без React (по образцу screens/personFilter.ts): тестируется node-скриптом
// tests/mediaNav_test.mjs через type stripping. Относительные runtime-импорты —
// с явным расширением .ts (node ESM; см. tsconfig allowImportingTsExtensions).

import { isInlinePdf, resolveMediaUrl } from './api/media.ts'
import type { Media } from './api/types.ts'

/** Инжектируемое хранилище отметок просмотренного (паритет sessionStorage). */
export interface ViewedStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

/** Ключ хранилища просмотренных медиа персоны. */
export function viewedKey(personId: string): string {
  return `ft.viewed.${personId}`
}

/**
 * Дефолтное хранилище поверх sessionStorage: отметки живут до закрытия вкладки;
 * перезагрузка в той же вкладке их сохраняет, новая вкладка начинает заново.
 * Приватный режим / заблокированное хранилище не должно ронять UI: каждый
 * доступ обёрнут в try/catch.
 */
export const defaultStorage: ViewedStorage = {
  getItem(key) {
    try {
      return window.sessionStorage.getItem(key)
    } catch {
      return null
    }
  },
  setItem(key, value) {
    try {
      window.sessionStorage.setItem(key, value)
    } catch {
      // приватный режим / переполнение квоты — не персистим, но и не падаем
    }
  },
}

/**
 * Wrap-around сдвиг индекса в цикле из length элементов: с конца на начало
 * и обратно. length <= 1 → current (сдвигаться некуда).
 */
export function shiftIndex(current: number, delta: 1 | -1, length: number): number {
  if (length <= 1) return current
  return ((current + delta) % length + length) % length
}

/**
 * Медиа, которое в ленте (PersonFeed) раскрывается ИНЛАЙН (same-origin PDF),
 * а не модалкой viewer. Критерий тот же, что у handleOpenMedia ленты:
 * поверх isInlinePdf/resolveMediaUrl из api/media (новый предикат не изобретаем).
 */
export function isInlineMedia(m: Media): boolean {
  return isInlinePdf(resolveMediaUrl(m.url))
}

/**
 * Подсписок инлайн-открываемых медиа в исходном порядке сетки — цикл для
 * стрелок инлайн-развёртки PDF в ленте.
 */
export function inlineNavList(media: Media[]): Media[] {
  return media.filter(isInlineMedia)
}

/**
 * Просмотренные медиа персоны (Set id). Битый JSON / не-массив / недоступное
 * хранилище → пустой Set без исключения.
 */
export function loadViewed(storage: ViewedStorage, personId: string): Set<string> {
  let raw: string | null = null
  try {
    raw = storage.getItem(viewedKey(personId))
  } catch {
    return new Set()
  }
  if (!raw) return new Set()
  try {
    const parsed: unknown = JSON.parse(raw)
    if (!Array.isArray(parsed)) return new Set()
    return new Set(parsed.filter((x): x is string => typeof x === 'string'))
  } catch {
    return new Set()
  }
}

/**
 * Пометить медиа просмотренным: возвращает НОВЫЙ Set и персистит JSON-массив
 * id в storage. Повторная метка того же id Set не растёт; сбой персиста
 * (приватный режим) не роняет вызывающий код.
 */
export function markViewed(storage: ViewedStorage, personId: string, mediaId: string): Set<string> {
  const next = loadViewed(storage, personId)
  next.add(mediaId)
  try {
    storage.setItem(viewedKey(personId), JSON.stringify(Array.from(next)))
  } catch {
    // хранилище недоступно — вернём состояние, персист best-effort
  }
  return next
}

// ----------------------------------------------------------------- rotation

/**
 * Сессийный Map поворотов mediaId → градусы (дельта 20.12.2026: персист ручного
 * поворота фото). После PATCH /api/media/{id} объект person.media в React-
 * состоянии остаётся устаревшим (rotation с момента загрузки дерева), поэтому
 * в рамках сессии Map — свежий источник истины для просмотрщика; после
 * перезагрузки страницы поворот берётся из ответа API (поле rotation в media).
 * Map per-tab: для v1 приемлемо.
 */
const sessionRotations = new Map<string, number>()

/** Нормализует угол поворота в [0, 360): -90 → 270, 450 → 90, 720 → 0. */
export function normalizeRotation(deg: number): number {
  return ((deg % 360) + 360) % 360
}

/** Поворот медиа из сессийного Map; undefined — если в этой сессии не крутили. */
export function getSessionRotation(mediaId: string): number | undefined {
  return sessionRotations.get(mediaId)
}

/** Ставит поворот медиа в сессийный Map (персист на сервер делает вызывающий). */
export function setSessionRotation(mediaId: string, rotation: number): void {
  sessionRotations.set(mediaId, rotation)
}

/** Полностью очищает сессийный Map поворотов (для тестов). */
export function clearSessionRotation(): void {
  sessionRotations.clear()
}

/**
 * Начальный поворот просмотрщика: сессийный Map (свежий в этой вкладке) →
 * rotation из записи медиа (ответ API после перезагрузки) → 0.
 */
export function initialRotation(mediaId: string | undefined, mediaRotation?: number): number {
  if (mediaId !== undefined) {
    const session = sessionRotations.get(mediaId)
    if (session !== undefined) return session
  }
  return mediaRotation ?? 0
}
