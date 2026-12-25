// viewPrefs.ts — чистая логика запоминания активного вида ('graph' | 'data' | 'notes')
// между перезагрузками страницы (F5). Решение владельца данных от 20.12.2026:
// выбранный режим просмотра должен запоминаться. Хранилище — клиентское localStorage
// (переживает перезапуск браузера), БЕЗ бэкенда и без разделения пользователей.
// Дельта 25.12.2026 (фича «Заметки»): третье значение 'notes' — текстовый экран
// заметок текущего дерева (screens/NotesScreen.tsx).
//
// Без React (по образцу src/mediaNav.ts): юнит-тесты импортируют модуль напрямую
// (tests/viewPrefs_test.mjs, node type stripping). Runtime-импортов у модуля нет.

/** Активный режим просмотра: граф, данные или заметки. */
export type ViewMode = 'graph' | 'data' | 'notes'

/**
 * Дефолтный вид — 'data' (продуктовое решение). Тот же fallback
 * применяется для первого визита, битого/неизвестного значения и недоступного
 * хранилища.
 */
export const DEFAULT_VIEW: ViewMode = 'data'

/** Ключ хранилища активного вида (неймспейс ft.* — как ft.viewed.* в mediaNav). */
export const VIEW_KEY = 'ft.view'

/** Инжектируемое хранилище (паритет интерфейса Storage: getItem/setItem). */
export interface ViewStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

/**
 * Дефолтное хранилище поверх window.localStorage: значение переживает перезагрузку
 * страницы и перезапуск браузера (в отличие от sessionStorage в mediaNav — другой
 * срок жизни). Приватный режим / переполнение квоты не должно ронять UI: каждый
 * доступ обёрнут в try/catch.
 */
export const defaultStorage: ViewStorage = {
  getItem(key) {
    try {
      return window.localStorage.getItem(key)
    } catch {
      return null
    }
  },
  setItem(key, value) {
    try {
      window.localStorage.setItem(key, value)
    } catch {
      // приватный режим / переполнение квоты — не персистим, но и не падаем
    }
  },
}

/**
 * Читает активный вид: битое/неизвестное значение, пустое хранилище или
 * недоступное хранилище (исключение из getItem) → DEFAULT_VIEW, без исключения.
 * Известные значения: 'graph' | 'data' | 'notes' (дельта 25.12.2026).
 */
export function loadView(storage: ViewStorage): ViewMode {
  let raw: string | null = null
  try {
    raw = storage.getItem(VIEW_KEY)
  } catch {
    return DEFAULT_VIEW
  }
  return raw === 'graph' || raw === 'data' || raw === 'notes' ? raw : DEFAULT_VIEW
}

/**
 * Персистит активный вид best-effort: недоступное хранилище (приватный режим,
 * переполнение квоты, исключение инжектированного хранилища) не пробрасывается
 * вызывающему коду.
 */
export function saveView(storage: ViewStorage, view: ViewMode): void {
  try {
    storage.setItem(VIEW_KEY, view)
  } catch {
    // хранилище недоступно — персист best-effort, вызывающий код не роняем
  }
}
