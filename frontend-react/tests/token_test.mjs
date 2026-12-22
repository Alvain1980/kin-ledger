// token_test.mjs — ЮНИТ-ТЕСТЫ security-слоя фронта (src/api/token.ts +
// resolveMediaUrl из src/api/media.ts), дельта 21.12.2026.
// Запуск: node tests/token_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу mediaNav_test.mjs: assert + счётчик, итог «token_test: N/N PASS»,
// exit 1 при провалах.
//
// Покрытия:
//  T1 без window (Node-рантайм) getToken → null, не роняет.
//  T2 setToken/getToken через localStorage-мок; clearToken стирает.
//  T3 resolveMediaUrl: /media/… + токен → ?token=… (URL-энкод).
//  T4 resolveMediaUrl: без токена → URL без изменений (localhost, auth off).
//  T5 resolveMediaUrl: data:/внешний URL → токен НЕ добавляется.
//  T6 resolveMediaUrl: null/undefined/пусто → null.
//  T7 isInlinePdf: /media/x.pdf?token=… остаётся инлайн-кандидатом.
//  T8 authFetch: заголовок Authorization: Bearer при заданном токене;
//     без токена — без заголовка.
//  T9 authFetch: 401 при неподменённом токене → clearToken + событие
//     familytree:unauthorized (существующее поведение).
//  T10 authFetch-гонка с генерацией (дельта 22.12.2026): запрос ушёл со
//     старым токеном, к моменту 401 в хранилище новый → РЕТРАЙ один раз
//     с новым (200), событие НЕ всплывает, токен сохранён.
//  T11 authFetch: ретрай тоже 401 → clearToken + unauthorized (один ретрай,
//     бесконечного цикла нет).
//  T12 authFetch: 200 → без side-эффектов (события нет, токен цел).

import assert from 'node:assert/strict'

import {
  authFetch,
  clearToken,
  getToken,
  onUnauthorized,
  setToken,
} from '../src/api/token.ts'
import { isInlinePdf, resolveMediaUrl } from '../src/api/media.ts'

let passed = 0
let failed = 0
/** Асинхронные тесты: отложенный последовательный запуск (после синхронных). */
const asyncTests = []
function t(name, fn) {
  try {
    fn()
    passed += 1
    console.log(`  ok ${name}`)
  } catch (e) {
    failed += 1
    console.log(`  FAIL ${name}: ${e.message}`)
  }
}

/** Асинхронный тест: рантайм не интерливинг-шарит window/fetch-моки. */
function tAsync(name, fn) {
  asyncTests.push({ name, fn })
}

/** In-memory паритет localStorage для тестов (window-мок). */
function memWindow() {
  const map = new Map()
  return {
    localStorage: {
      getItem: (k) => (map.has(k) ? map.get(k) : null),
      setItem: (k, v) => map.set(k, String(v)),
      removeItem: (k) => map.delete(k),
    },
  }
}

// T1 — Node-рантайм без window: токен отсутствует, исключений нет.
t('T1 без window getToken → null', () => {
  assert.equal(typeof globalThis.window, 'undefined')
  assert.equal(getToken(), null)
})

// T2 — запись/чтение/стирание через localStorage-мок.
t('T2 setToken/getToken/clearToken через localStorage', () => {
  globalThis.window = memWindow()
  try {
    assert.equal(getToken(), null)
    setToken('abc123')
    assert.equal(getToken(), 'abc123')
    clearToken()
    assert.equal(getToken(), null)
  } finally {
    delete globalThis.window
  }
})

// T3 — /media/… с токеном получает ?token= (энкод).
t('T3 resolveMediaUrl: /media/… + токен → ?token=', () => {
  globalThis.window = memWindow()
  try {
    setToken('tok/ен+')
    const url = resolveMediaUrl('/media/pid/x.jpg')
    assert.equal(url, '/media/pid/x.jpg?token=tok%2F%D0%B5%D0%BD%2B')
  } finally {
    clearToken() // memory-фолбэк не должен течь в следующие тесты
    delete globalThis.window
  }
})

// T4 — без токена поведение не изменилось (localhost, auth выключен).
t('T4 resolveMediaUrl: без токена → URL без изменений', () => {
  assert.equal(resolveMediaUrl('/media/pid/x.jpg'), '/media/pid/x.jpg')
  assert.equal(resolveMediaUrl('media/pid/x.jpg'), '/media/pid/x.jpg')
})

// T5 — data: и внешние URL токен не получают.
t('T5 resolveMediaUrl: data:/внешний URL → без токена', () => {
  globalThis.window = memWindow()
  try {
    setToken('tok')
    const data = 'data:image/png;base64,AAA'
    assert.equal(resolveMediaUrl(data), data)
    const ext = 'https://example.com/x.jpg'
    assert.equal(resolveMediaUrl(ext), ext)
    const proto = '//example.com/x.jpg'
    assert.equal(resolveMediaUrl(proto), proto)
  } finally {
    clearToken()
    delete globalThis.window
  }
})

// T6 — пустые значения → null.
t('T6 resolveMediaUrl: null/undefined/пусто → null', () => {
  assert.equal(resolveMediaUrl(null), null)
  assert.equal(resolveMediaUrl(undefined), null)
  assert.equal(resolveMediaUrl(''), null)
})

// T7 — ?token= не ломает детект инлайн-PDF.
t('T7 isInlinePdf: /media/x.pdf?token=… — инлайн-кандидат', () => {
  assert.equal(isInlinePdf('/media/pid/doc.pdf?token=abc'), true)
  assert.equal(isInlinePdf('/media/pid/doc.pdf'), true)
  assert.equal(isInlinePdf('https://x.com/doc.pdf'), false)
})

// ---------- T8–T12 authFetch (дельта 22.12.2026) ----------
// Асинхронные: запускаются последовательно в конце файла (tAsync), чтобы
// window/fetch-моки одного теста не интерливинг-лись с другим.

/** window-мок с подписчиками событий (для familytree:unauthorized). */
function memWindowWithEvents() {
  const map = new Map()
  const listeners = new Map()
  return {
    localStorage: {
      getItem: (k) => (map.has(k) ? map.get(k) : null),
      setItem: (k, v) => map.set(k, String(v)),
      removeItem: (k) => map.delete(k),
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, [])
      listeners.get(type).push(fn)
    },
    removeEventListener(type, fn) {
      const arr = listeners.get(type)
      if (arr) listeners.set(type, arr.filter((f) => f !== fn))
    },
    dispatchEvent(ev) {
      const arr = listeners.get(ev.type)
      if (arr) for (const fn of [...arr]) fn(ev)
      return true
    },
  }
}

/** Мок fetch с очередью ответов; записывает вызовы в calls. */
function mockFetch(responses) {
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push({ url, auth: init?.headers?.get?.('Authorization') ?? null })
    const res = responses.shift()
    if (res === undefined) throw new Error('mockFetch: нет больше ответов')
    return { status: res.status, ok: res.status < 400 }
  }
  return calls
}

const realFetch = globalThis.fetch

tAsync('T8 authFetch: Bearer при заданном токене, без заголовка без него', async () => {
  globalThis.window = memWindowWithEvents()
  const calls = mockFetch([{ status: 200 }, { status: 200 }])
  try {
    setToken('tok-A')
    await authFetch('/api/tree')
    assert.equal(calls[0].auth, 'Bearer tok-A')
    clearToken()
    await authFetch('/api/tree')
    assert.equal(calls[1].auth, null)
  } finally {
    globalThis.fetch = realFetch
    delete globalThis.window
  }
})

tAsync('T9 authFetch: 401 (токен не менялся) → clearToken + unauthorized', async () => {
  globalThis.window = memWindowWithEvents()
  const calls = mockFetch([{ status: 401 }])
  let events = 0
  try {
    setToken('tok-old')
    const off = onUnauthorized(() => { events += 1 })
    const res = await authFetch('/api/tree')
    off()
    assert.equal(res.status, 401)
    assert.equal(calls.length, 1) // ретрая нет — токен не менялся
    assert.equal(getToken(), null) // токен стёрт
    assert.equal(events, 1) // событие поднято
  } finally {
    globalThis.fetch = realFetch
    delete globalThis.window
  }
})

tAsync('T10 authFetch-гонка: 401, но в хранилище новый токен → ретрай 200, без события', async () => {
  globalThis.window = memWindowWithEvents()
  let events = 0
  const responses = [{ status: 401 }, { status: 200 }]
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push({ url, auth: init?.headers?.get?.('Authorization') ?? null })
    if (calls.length === 1) {
      // имитируем гонку: пока запрос в полёте, пользователь сгенерировал
      // ключ и setToken(новый) уже отработал
      setToken('tok-NEW')
    }
    const res = responses.shift()
    return { status: res.status, ok: res.status < 400 }
  }
  try {
    setToken('tok-OLD')
    const off = onUnauthorized(() => { events += 1 })
    const res = await authFetch('/api/tree')
    off()
    assert.equal(res.status, 200)
    assert.equal(calls.length, 2) // ровно один ретрай
    assert.equal(calls[0].auth, 'Bearer tok-OLD')
    assert.equal(calls[1].auth, 'Bearer tok-NEW') // ретрай с НОВЫМ токеном
    assert.equal(getToken(), 'tok-NEW') // токен сохранён
    assert.equal(events, 0) // TokenGate НЕ мигнул
  } finally {
    globalThis.fetch = realFetch
    delete globalThis.window
  }
})

tAsync('T11 authFetch: ретрай тоже 401 → clearToken + unauthorized (один ретрай)', async () => {
  globalThis.window = memWindowWithEvents()
  let events = 0
  const responses = [{ status: 401 }, { status: 401 }]
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push({ url, auth: init?.headers?.get?.('Authorization') ?? null })
    if (calls.length === 1) {
      // гонка: к моменту 401 токен уже подменён на новый
      setToken('tok-NEW')
    }
    const res = responses.shift()
    return { status: res.status, ok: res.status < 400 }
  }
  try {
    setToken('tok-OLD')
    const off = onUnauthorized(() => { events += 1 })
    const res = await authFetch('/api/tree')
    off()
    assert.equal(res.status, 401)
    assert.equal(calls.length, 2) // ровно один ретрай, без цикла
    assert.equal(calls[1].auth, 'Bearer tok-NEW') // ретрай ушёл с новым
    assert.equal(getToken(), null) // после двойного 401 токен стёрт
    assert.equal(events, 1)
  } finally {
    globalThis.fetch = realFetch
    delete globalThis.window
  }
})

tAsync('T12 authFetch: 200 → без side-эффектов', async () => {
  globalThis.window = memWindowWithEvents()
  let events = 0
  mockFetch([{ status: 200 }])
  try {
    setToken('tok-OK')
    const off = onUnauthorized(() => { events += 1 })
    const res = await authFetch('/api/tree')
    off()
    assert.equal(res.status, 200)
    assert.equal(getToken(), 'tok-OK')
    assert.equal(events, 0)
  } finally {
    globalThis.fetch = realFetch
    delete globalThis.window
  }
})

// Асинхронные тесты — последовательно, после синхронных.
for (const { name, fn } of asyncTests) {
  try {
    await fn()
    passed += 1
    console.log(`  ok ${name}`)
  } catch (e) {
    failed += 1
    console.log(`  FAIL ${name}: ${e.message}`)
  }
}

console.log(`token_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)