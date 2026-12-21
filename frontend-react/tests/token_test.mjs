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

import assert from 'node:assert/strict'

import { clearToken, getToken, setToken } from '../src/api/token.ts'
import { isInlinePdf, resolveMediaUrl } from '../src/api/media.ts'

let passed = 0
let failed = 0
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

console.log(`token_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)