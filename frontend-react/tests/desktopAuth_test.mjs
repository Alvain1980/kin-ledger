// desktopAuth_test.mjs — ЮНИТ-ТЕСТЫ моста desktop-автологина (src/desktop.ts
// + интеграция с src/api/token.ts), W10, 24.12.2026.
// Запуск: node tests/desktopAuth_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу token_test.mjs: assert + счётчик, итог «desktopAuth_test: N/N PASS»,
// exit 1 при провалах. Асинхронные тесты — tAsync (последовательно в конце).
//
// Покрытия:
//  T1 без window getDesktopToken → null (Node-рантайм, не роняет).
//  T2 fast path: api уже инжекчен (окно pywebview) → токен получен;
//     setToken → getToken() === токен (проверка App «!getToken()» ложна,
//     TokenGate НЕ показан, загрузка продолжается).
//  T3 api.get_token → null (сервер без токена) → null → TokenGate.
//  T4 api.get_token бросает → null (метод не бросает наружу; контракт js_api).
//  T5 канал события: объект window.pywebview есть, api инжектится позже —
//     событие 'pywebviewready' (паттерн pywebview 6.2.1 js/finish.js) → токен.
//  T6 браузер: объект window.pywebview так и не появляется → null по
//     grace-таймауту (TokenGate; загрузка не подвешена).
//  T7 объект есть, api не инжектится никогда → null по hard-таймауту.
//  T8 пустая строка от get_token → null (как «токена нет»).

import assert from 'node:assert/strict'

import { getDesktopToken } from '../src/desktop.ts'
import { clearToken, getToken, setToken } from '../src/api/token.ts'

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

/** Асинхронный тест: рантайм не интерливинг-шарит window-моки. */
function tAsync(name, fn) {
  asyncTests.push({ name, fn })
}

/** In-memory паритет localStorage + опциональный pywebview-мок (token_test). */
function memWindow(opts = {}) {
  const map = new Map()
  const listeners = new Map()
  const win = {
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
  if (opts.pywebview !== undefined) win.pywebview = opts.pywebview
  return win
}

// Т1 — Node-рантайм без window: null, исключений нет (синхронно не резолвится
// промис — проверяем асинхронно в T-блоке ниже; здесь только проверка, что
// вызов не бросает).
t('T1 без window getDesktopToken не бросает', () => {
  assert.equal(typeof globalThis.window, 'undefined')
  const p = getDesktopToken({ graceMs: 10, timeoutMs: 10 })
  assert.ok(p instanceof Promise)
  void p
})

tAsync('T1b без window getDesktopToken → null', async () => {
  assert.equal(typeof globalThis.window, 'undefined')
  const token = await getDesktopToken({ graceMs: 10, timeoutMs: 10 })
  assert.equal(token, null)
})

tAsync('T2 fast path: api инжекчен → токен → setToken → TokenGate не нужен', async () => {
  globalThis.window = memWindow({
    pywebview: { api: { get_token: async () => 'tok-desktop-1' } },
  })
  try {
    const token = await getDesktopToken({ graceMs: 50, timeoutMs: 50 })
    assert.equal(token, 'tok-desktop-1')
    // Симуляция App.load: токен сохранён → проверка «!getToken()» ЛОЖНА →
    // TokenGate не показывается, загрузка продолжается с Authorization.
    setToken(token)
    assert.equal(getToken(), 'tok-desktop-1')
    const needsGate = !getToken()
    assert.equal(needsGate, false)
  } finally {
    clearToken()
    delete globalThis.window
  }
})

tAsync('T3 get_token → null (сервер без токена) → TokenGate', async () => {
  globalThis.window = memWindow({
    pywebview: { api: { get_token: async () => null } },
  })
  try {
    const token = await getDesktopToken({ graceMs: 50, timeoutMs: 50 })
    assert.equal(token, null)
  } finally {
    delete globalThis.window
  }
})

tAsync('T4 get_token бросает → null (без исключения наружу)', async () => {
  globalThis.window = memWindow({
    pywebview: {
      api: {
        get_token: () => {
          throw new Error('boom')
        },
      },
    },
  })
  try {
    const token = await getDesktopToken({ graceMs: 50, timeoutMs: 50 })
    assert.equal(token, null)
  } finally {
    delete globalThis.window
  }
})

tAsync('T5 событие pywebviewready: api инжектится после старта', async () => {
  // Объект window.pywebview есть (десктоп), api ещё не инжекчен —
  // гонка готовности pywebview 6.2.1. Инжект + событие диспатчатся
  // синхронно после вызова getDesktopToken (слушатель уже подписан).
  const win = memWindow({ pywebview: {} })
  globalThis.window = win
  try {
    const p = getDesktopToken({ graceMs: 200, timeoutMs: 200 })
    win.pywebview.api = { get_token: async () => 'tok-late' }
    win.dispatchEvent({ type: 'pywebviewready' })
    const token = await p
    assert.equal(token, 'tok-late')
  } finally {
    delete globalThis.window
  }
})

tAsync('T6 браузер: window.pywebview не появляется → null по grace', async () => {
  globalThis.window = memWindow() // без pywebview
  try {
    const started = Date.now()
    const token = await getDesktopToken({ graceMs: 60, timeoutMs: 2000 })
    assert.equal(token, null)
    // Таймаут действительно сработал (не бесконечное ожидание).
    assert.ok(Date.now() - started >= 50, 'grace-таймаут не отработал')
  } finally {
    delete globalThis.window
  }
})

tAsync('T7 объект есть, api не инжектится → null по hard-таймауту', async () => {
  globalThis.window = memWindow({ pywebview: {} }) // объект без api
  try {
    const token = await getDesktopToken({ graceMs: 20, timeoutMs: 60 })
    assert.equal(token, null)
  } finally {
    delete globalThis.window
  }
})

tAsync('T8 пустая строка от get_token → null', async () => {
  globalThis.window = memWindow({
    pywebview: { api: { get_token: async () => '' } },
  })
  try {
    const token = await getDesktopToken({ graceMs: 50, timeoutMs: 50 })
    assert.equal(token, null)
  } finally {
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

console.log(`desktopAuth_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)