// viewPrefs_test.mjs — ЮНИТ-ТЕСТЫ модуля запоминания вида (src/viewPrefs.ts):
// round-trip, известные/битые/неизвестные значения, пустое и падающее хранилище.
// Запуск: node --test tests/*.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу mediaNav_test.mjs: t() + счётчик, итог «viewPrefs_test: N/N PASS»,
// exit 1 при провалах.
//
// Покрытия:
//  T1 round-trip: saveView → loadView возвращает тот же режим (in-memory хранилище),
//     включая третье значение 'notes' (дельта 25.12.2026, фича «Заметки»).
//  T2 известные значения 'graph'/'data'/'notes' читаются как есть (занарыленное
//     хранилище).
//  T3 битые значения (сломанный JSON, 'null', '123', '') → DEFAULT_VIEW без исключения.
//  T4 пустое хранилище (getItem → null) → DEFAULT_VIEW.
//  T5 хранилище-исключение (getItem/setItem бросает) → fallback без исключения.
//  T6 неизвестное значение 'video' → DEFAULT_VIEW.
//  T7 контракт: DEFAULT_VIEW === 'data', VIEW_KEY === 'ft.view', saveView пишет
//      только в VIEW_KEY (без посторонних ключей).
//  T8 defaultStorage без localStorage (приватный режим / Node) не роняет UI.
//  T9 'notes' переживает round-trip и не смешивается с 'graph'/'data' (регресс
//      дельты 25.12.2026: loadView обязан принимать третье значение ViewMode).

import assert from 'node:assert/strict'

import {
  DEFAULT_VIEW,
  VIEW_KEY,
  defaultStorage,
  loadView,
  saveView,
} from '../src/viewPrefs.ts'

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

/** In-memory паритет localStorage для тестов. */
function memStorage() {
  const map = new Map()
  return {
    map,
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
  }
}

t('T1 round-trip save → load', () => {
  const s = memStorage()
  saveView(s, 'graph')
  assert.equal(loadView(s), 'graph')
  assert.equal(s.map.get(VIEW_KEY), 'graph')
  saveView(s, 'data')
  assert.equal(loadView(s), 'data')
  saveView(s, 'notes') // дельта 25.12.2026 (Заметки)
  assert.equal(loadView(s), 'notes')
  assert.equal(s.map.get(VIEW_KEY), 'notes')
})

t('T2 известные значения читаются как есть', () => {
  const s = memStorage()
  s.map.set(VIEW_KEY, 'graph')
  assert.equal(loadView(s), 'graph')
  s.map.set(VIEW_KEY, 'data')
  assert.equal(loadView(s), 'data')
  s.map.set(VIEW_KEY, 'notes')
  assert.equal(loadView(s), 'notes')
})

t('T3 битые значения → DEFAULT_VIEW', () => {
  for (const bad of ['{сломанный json', 'null', '123', '']) {
    const s = memStorage()
    s.map.set(VIEW_KEY, bad)
    assert.equal(loadView(s), DEFAULT_VIEW, `битое значение: ${JSON.stringify(bad)}`)
  }
})

t('T4 пустое хранилище → DEFAULT_VIEW', () => {
  const s = memStorage()
  assert.equal(loadView(s), DEFAULT_VIEW)
})

t('T5 хранилище-исключение — fallback без исключения', () => {
  const boom = {
    getItem: () => {
      throw new Error('denied')
    },
    setItem: () => {
      throw new Error('denied')
    },
  }
  assert.equal(loadView(boom), DEFAULT_VIEW)
  saveView(boom, 'graph') // не должно бросить
  saveView(boom, 'notes') // не должно бросить
})

t('T6 неизвестное значение → DEFAULT_VIEW', () => {
  const s = memStorage()
  s.map.set(VIEW_KEY, 'video')
  assert.equal(loadView(s), DEFAULT_VIEW)
})

t('T7 контракт: DEFAULT_VIEW, VIEW_KEY, цель записи', () => {
  assert.equal(DEFAULT_VIEW, 'data')
  assert.equal(VIEW_KEY, 'ft.view')
  const s = memStorage()
  saveView(s, 'graph')
  assert.equal(s.map.get(VIEW_KEY), 'graph')
  assert.equal(s.map.size, 1) // без посторонних ключей
})

t('T8 defaultStorage без localStorage не роняет UI', () => {
  // В Node нет window/localStorage — доступы внутри try/catch дефолта.
  assert.equal(defaultStorage.getItem(VIEW_KEY), null)
  defaultStorage.setItem(VIEW_KEY, 'graph')
})

t("T9 'notes' — отдельное значение ViewMode (регресс дельты 25.12.2026)", () => {
  const s = memStorage()
  // Переключение graph → notes → data не теряет режим (persist в App.tsx).
  saveView(s, 'graph')
  assert.equal(loadView(s), 'graph')
  saveView(s, 'notes')
  assert.equal(loadView(s), 'notes')
  saveView(s, 'data')
  assert.equal(loadView(s), 'data')
  // 'Notes'/'NOTES'/пробелы — НЕ известные значения → DEFAULT_VIEW.
  for (const bad of ['Notes', 'NOTES', ' notes', 'notes ']) {
    s.map.set(VIEW_KEY, bad)
    assert.equal(loadView(s), DEFAULT_VIEW, `неизвестное: ${JSON.stringify(bad)}`)
  }
})

console.log(`viewPrefs_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)
