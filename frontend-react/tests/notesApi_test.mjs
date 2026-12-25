// notesApi_test.mjs — ЮНИТ-ТЕСТЫ API-клиента заметок (src/api/notes.ts,
// фича «Заметки», 25.12.2026): URL, метод, заголовки, тела, возвраты и ошибки
// (404 с сообщением бэкенда, non-JSON тело → fallback по статусу). С WYSIWYG
// (25.12.2026) заметка — HTML-строка; API-клиент не меняется, T7 — HTML round-trip.
// Запуск: node --test tests/*.mjs   (Node ≥ 23.6 — type stripping для .ts).
//
// По образцу viewPrefs_test.mjs: t() + счётчик, итог «notesApi_test: N/N PASS»,
// exit 1 при провалах.
//
// fetch мок (globalThis.fetch): authFetch не добавляет Authorization (в Node нет
// токена: window отсутствует → memoryToken null), res.status проверяется — мок
// возвращает {ok, status, json}. Цепочка notes.ts → token.ts резолвится в Node:
// явные .ts-расширения (people.ts не импортируется — в нём импорт без расширения).

import assert from 'node:assert/strict'

import { getTreeNotes, putTreeNotes } from '../src/api/notes.ts'

let passed = 0
let failed = 0
function t(name, fn) {
  return Promise.resolve()
    .then(fn)
    .then(() => {
      passed += 1
      console.log(`  ok ${name}`)
    })
    .catch((e) => {
      failed += 1
      console.log(`  FAIL ${name}: ${e.message}`)
    })
}

/** Мок fetch, собирающий вызовы; handler(url, init) → ответ. */
function mockFetch(handler) {
  const calls = []
  globalThis.fetch = async (url, init) => {
    calls.push({ url, init })
    return handler(url, init)
  }
  return calls
}

const jsonResponse = (status, body) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
})

await t('T1 getTreeNotes: URL и текст заметок', async () => {
  const calls = mockFetch(() => jsonResponse(200, { notes: 'текст заметок' }))
  const notes = await getTreeNotes('tree-1')
  assert.equal(notes, 'текст заметок')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/api/trees/tree-1/notes')
  // GET — метод в init не задан (fetch default).
  assert.equal(calls[0].init?.method ?? 'GET', 'GET')
})

await t('T2 getTreeNotes: encodeURIComponent для id', async () => {
  const calls = mockFetch(() => jsonResponse(200, { notes: '' }))
  await getTreeNotes('a/b c')
  assert.equal(calls[0].url, '/api/trees/a%2Fb%20c/notes')
})

await t('T3 putTreeNotes: PUT, JSON-заголовок, тело, возврат', async () => {
  const calls = mockFetch(() => jsonResponse(200, { notes: 'новый' }))
  const accepted = await putTreeNotes('tree-1', 'новый')
  assert.equal(accepted, 'новый')
  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, '/api/trees/tree-1/notes')
  assert.equal(calls[0].init?.method, 'PUT')
  // authFetch передаёт в fetch экземпляр Headers — content-type нормализован.
  const headers = calls[0].init?.headers
  assert.equal(headers.get('content-type'), 'application/json')
  assert.deepEqual(JSON.parse(calls[0].init?.body), { notes: 'новый' })
})

await t('T4 putTreeNotes: пустая строка — легальное состояние', async () => {
  const calls = mockFetch(() => jsonResponse(200, { notes: '' }))
  const accepted = await putTreeNotes('tree-1', '')
  assert.equal(accepted, '')
  assert.deepEqual(JSON.parse(calls[0].init?.body), { notes: '' })
})

await t('T5 404 → Error с сообщением бэкенда', async () => {
  mockFetch(() => jsonResponse(404, { error: 'tree not found: x' }))
  await assert.rejects(() => getTreeNotes('x'), /tree not found: x/)
  await assert.rejects(() => putTreeNotes('x', 'y'), /tree not found: x/)
})

await t('T6 non-JSON тело ошибки → fallback HTTP <status>', async () => {
  mockFetch(() => ({
    ok: false,
    status: 500,
    json: async () => {
      throw new Error('not json')
    },
  }))
  await assert.rejects(() => getTreeNotes('x'), /HTTP 500/)
})

await t('T7 HTML-заметка round-trip (WYSIWYG, 25.12.2026): строка передаётся как есть', async () => {
  const html = '<p>Жирный <b>текст</b> и <a href="https://x.ru">ссылка</a></p>'
  const calls = mockFetch(() => jsonResponse(200, { notes: html }))
  const accepted = await putTreeNotes('tree-1', html)
  assert.equal(accepted, html)
  assert.deepEqual(JSON.parse(calls[0].init?.body), { notes: html })
  const fetched = await getTreeNotes('tree-1')
  assert.equal(fetched, html)
})
console.log(`notesApi_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)
