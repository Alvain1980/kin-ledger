// Единый bearer-токен «Родового» (security-слой, 21.12.2026).
//
// ОДИН токен на всё: Web UI (этот модуль), REST /api/* и MCP /mcp.
// Источник: env FAMILYTREE_TOKEN на бэкенде либо автоген <DATA_DIR>/token
// в network-режиме (familytree/config.py::resolve_token); пользователь
// копирует его из консоли/файла.
//
// Хранение: localStorage, ключ 'familytree:token'. Все запросы идут через
// authFetch (заголовок Authorization: Bearer); при 401 токен стирается и
// всплывает событие familytree:unauthorized — App показывает TokenGate.
// Для <img>/<iframe>/<video>/<a> (headers не приложить) resolveMediaUrl
// добавляет ?token= к same-origin /media/…-URL (бэкенд принимает и его).
//
// Storage-safe: приватный режим / переполнение квоты не роняют UI — есть
// memory-фолбэк на время сессии (те же паттерны, что viewPrefs/i18n).

const TOKEN_KEY = 'familytree:token'
const UNAUTHORIZED_EVENT = 'familytree:unauthorized'

/** Memory-фолбэк, когда localStorage недоступен (private mode и т.п.). */
let memoryToken: string | null = null

/** Токен из localStorage (или memory-фолбэк); null, если токена нет. */
export function getToken(): string | null {
  try {
    const stored = window.localStorage.getItem(TOKEN_KEY)
    if (stored) return stored
  } catch {
    // хранилище недоступно — fall back на память сессии
  }
  return memoryToken
}

/** Сохранить токен (localStorage + memory-фолбэк). */
export function setToken(token: string): void {
  memoryToken = token
  try {
    window.localStorage.setItem(TOKEN_KEY, token)
  } catch {
    // хранилище недоступно — best-effort, UI не роняем
  }
}

/** Стереть токен (localStorage + memory). */
export function clearToken(): void {
  memoryToken = null
  try {
    window.localStorage.removeItem(TOKEN_KEY)
  } catch {
    // best-effort
  }
}

/** Сигнал «нужен токен» (401 с любого authFetch): App покажет TokenGate. */
export function dispatchUnauthorized(): void {
  try {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
  } catch {
    // window недоступен (нет рантайма) — событие не кому слать
  }
}

/** Подписка на событие 401; возвращает функцию отписки. */
export function onUnauthorized(handler: () => void): () => void {
  try {
    window.addEventListener(UNAUTHORIZED_EVENT, handler)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, handler)
  } catch {
    return () => undefined
  }
}

/**
 * fetch с заголовком `Authorization: Bearer <token>` (если токен задан).
 * При 401: токен стирается и всплывает familytree:unauthorized — caller
 * обрабатывает ответ как обычно (App на событии покажет TokenGate).
 */
export async function authFetch(
  input: string,
  init: RequestInit = {},
): Promise<Response> {
  const headers = new Headers(init.headers)
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  const res = await fetch(input, { ...init, headers })
  if (res.status === 401) {
    clearToken()
    dispatchUnauthorized()
  }
  return res
}