// copyPersonId_test.mjs — ЮНИТ-ТЕСТ форматтера строки копирования person_id
// (drawerState.ts :: formatPersonIdCopy, бейдж PersonIdBadge в PersonDrawer +
// PersonFeed). Запуск: node --test tests/copyPersonId_test.mjs
// (Node ≥ 23.6 — type stripping для .ts; импорт — с явным расширением .ts).
//
// Формат из ТЗ фичи «копировать id»:
//   "person_id": "<значение>"
// двойные кавычки вокруг ключа И вокруг значения, запятая-пробел между,
// без фигурных скобок.
//
// По образцу drawer_test.mjs: assert + счётчик, итог «copyPersonId_test: N/N PASS»,
// exit 1 при провалах.

import assert from 'node:assert/strict'

import { formatPersonIdCopy } from '../src/components/drawerState.ts'

let passed = 0
let total = 0
const failures = []
function check(name, fn) {
  total++
  try {
    fn()
    passed++
    console.log(`  ok  ${name}`)
  } catch (e) {
    failures.push({ name, message: e.message })
    console.error(`  FAIL ${name}: ${e.message}`)
  }
}

console.log('C1 formatPersonIdCopy (формат строки буфера из ТЗ):')

check('C1a точный формат из примера ТЗ (id 99df219216624744bbac7ecf4b3a77ae)', () => {
  assert.equal(
    formatPersonIdCopy('99df219216624744bbac7ecf4b3a77ae'),
    '"person_id": "99df219216624744bbac7ecf4b3a77ae"',
  )
})

check('C1b кавычки: двойные вокруг ключа и вокруг значения, между — запятая-пробел', () => {
  const s = formatPersonIdCopy('abc123')
  assert.ok(s.startsWith('"person_id": "'), 'начало строки: "person_id": "')
  assert.ok(s.endsWith('"'), 'конец строки: закрывающая двойная кавычка значения')
  assert.equal(s, '"person_id": "abc123"')
})

check('C1c без фигурных скобок и любых обёрток', () => {
  const s = formatPersonIdCopy('abc123')
  assert.ok(!s.includes('{') && !s.includes('}'), 'никаких фигурных скобок')
})

check('C1d значение — прозрачная подстановка (не триммерится, не экранируется)', () => {
  assert.equal(formatPersonIdCopy('a b'), '"person_id": "a b"')
  assert.equal(formatPersonIdCopy(''), '"person_id": ""')
})

// ---------- итог ----------
console.log('')
if (failures.length > 0) {
  console.error(`copyPersonId_test: ${passed}/${total} PASS — ${failures.length} провал(ов):`)
  for (const f of failures) console.error(`  FAIL ${f.name}: ${f.message}`)
  process.exit(1)
} else {
  console.log(`copyPersonId_test: ${passed}/${total} PASS`)
}