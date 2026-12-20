// plural_test.mjs — ЮНИТ-ТЕСТЫ русской плюрализации (src/plural.ts).
// Запуск: node tests/plural_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу search_test.mjs: assert + счётчик, итог «plural_test: N/N PASS»,
// exit 1 при провалах.
//
// Формы — как в плане T1: 1 союз · 2–4 союза · 5–20 союзов · 21 союз ·
// 22–24 союза · 25+ союзов.

import assert from 'node:assert/strict'
import { pluralRu } from '../src/plural.ts'

const FORMS = ['союз', 'союза', 'союзов']

let passed = 0
let failed = 0

function check(n, expected) {
  const actual = pluralRu(n, FORMS)
  if (actual === expected) {
    passed += 1
  } else {
    failed += 1
    console.error(`FAIL: pluralRu(${n}) = ${actual}, ожидалось ${expected}`)
  }
}

// Один/пара/много по n%10.
check(1, 'союз')
check(2, 'союза')
check(3, 'союза')
check(4, 'союза')
check(5, 'союзов')
check(10, 'союзов')

// Исключение 11..14 (n%100). 13 — та же ветка «много», но непокрытая ранее
// (ник с приёмки волны 1: 11/12/14 уже покрывали ветку, 13 — нет).
check(11, 'союзов')
check(12, 'союзов')
check(13, 'союзов')
check(14, 'союзов')

// Края десятков: 21/22/25.
check(21, 'союз')
check(22, 'союза')
check(25, 'союзов')

// Большие числа и нуль.
check(100, 'союзов')
check(101, 'союз')
check(111, 'союзов')
check(121, 'союз')
check(0, 'союзов')

// Другой набор форм — функция не зашита под «союзы».
assert.equal(pluralRu(2, ['человек', 'человека', 'человек']), 'человека')
assert.equal(pluralRu(5, ['человек', 'человека', 'человек']), 'человек')
passed += 2

console.log(`plural_test: ${passed}/${passed + failed} PASS`)
process.exit(failed === 0 ? 0 : 1)