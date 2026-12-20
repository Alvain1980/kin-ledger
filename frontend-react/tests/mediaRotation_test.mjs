// mediaRotation_test.mjs — ЮНИТ-ТЕСТЫ логики ручного поворота фото
// (src/mediaNav.ts, секция rotation, дельта 20.12.2026): normalizeRotation,
// сессийный Map mediaId→rotation (get/set/clear) и fallback-логика
// initialRotation (сессия → запись медиа → 0).
// Запуск: node tests/mediaRotation_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу mediaNav_test.mjs: assert + счётчик, итог «mediaRotation_test: N/N PASS»,
// exit 1 при провалах.
//
// Покрытия:
//  T1 normalizeRotation: положительные в [0, 360) не меняются (0/90/180/270).
//  T2 normalizeRotation: отрицательные нормализуются (-90 → 270, -450 → 270).
//  T3 normalizeRotation: >360 нормализуются (450 → 90, 720 → 0).
//  T4 normalizeRotation: некратные 90 тоже попадают в [0, 360) (95 → 95, -1 → 359).
//  T5 сессийный Map: set/get по id; незнакомый id → undefined.
//  T6 clearSessionRotation очищает Map; значения разных id не смешиваются.
//  T7 initialRotation: сессийный Map приоритетнее mediaRotation.
//  T8 initialRotation: без сессии — mediaRotation ?? 0.

import assert from 'node:assert/strict'

import {
  clearSessionRotation,
  getSessionRotation,
  initialRotation,
  normalizeRotation,
  setSessionRotation,
} from '../src/mediaNav.ts'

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

t('T1 normalizeRotation: кратные 90 в [0, 360) не меняются', () => {
  assert.equal(normalizeRotation(0), 0)
  assert.equal(normalizeRotation(90), 90)
  assert.equal(normalizeRotation(180), 180)
  assert.equal(normalizeRotation(270), 270)
})

t('T2 normalizeRotation: отрицательные нормализуются', () => {
  assert.equal(normalizeRotation(-90), 270)
  assert.equal(normalizeRotation(-180), 180)
  assert.equal(normalizeRotation(-270), 90)
  assert.equal(normalizeRotation(-450), 270)
})

t('T3 normalizeRotation: значения >360 нормализуются', () => {
  assert.equal(normalizeRotation(360), 0)
  assert.equal(normalizeRotation(450), 90)
  assert.equal(normalizeRotation(720), 0)
  assert.equal(normalizeRotation(990), 270)
})

t('T4 normalizeRotation: некратные 90 попадают в [0, 360)', () => {
  assert.equal(normalizeRotation(95), 95)
  assert.equal(normalizeRotation(-1), 359)
  assert.equal(normalizeRotation(361), 1)
})

t('T5 сессийный Map: set/get по id; незнакомый id → undefined', () => {
  clearSessionRotation()
  assert.equal(getSessionRotation('m1'), undefined)
  setSessionRotation('m1', 90)
  assert.equal(getSessionRotation('m1'), 90)
  setSessionRotation('m1', 180)
  assert.equal(getSessionRotation('m1'), 180)
})

t('T6 clearSessionRotation очищает Map; id не смешиваются', () => {
  setSessionRotation('m2', 270)
  assert.equal(getSessionRotation('m2'), 270)
  clearSessionRotation()
  assert.equal(getSessionRotation('m1'), undefined)
  assert.equal(getSessionRotation('m2'), undefined)
})

t('T7 initialRotation: сессийный Map приоритетнее mediaRotation', () => {
  clearSessionRotation()
  setSessionRotation('m1', 270)
  assert.equal(initialRotation('m1', 90), 270)
  assert.equal(initialRotation('m1'), 270)
})

t('T8 initialRotation: без сессии — mediaRotation ?? 0', () => {
  clearSessionRotation()
  assert.equal(initialRotation('m3', 90), 90)
  assert.equal(initialRotation('m3', 0), 0)
  assert.equal(initialRotation('m3'), 0)
  assert.equal(initialRotation('m3', undefined), 0)
  clearSessionRotation()
})

console.log(`mediaRotation_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)