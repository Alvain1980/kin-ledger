// bioCategories_test.mjs — ЮНИТ-ТЕСТЫ таксономии категорий биографии (src/bioCategories.ts).
// Запуск: node --test tests/bioCategories_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу plural_test.mjs: assert + счётчик, итог «bioCategories_test: N/N PASS»,
// exit 1 при провалах.

import assert from 'node:assert/strict'
import { BIO_CATEGORIES, catLabel, fallbackLabel } from '../src/bioCategories.ts'

// Эталонные пары из задачи DS1 (порядок = порядок в селекте).
const EXPECTED = [
  ['summary', 'Выжимка'],
  ['life', 'Факты из жизни'],
  ['education', 'Образование'],
  ['health', 'О здоровье'],
  ['war', 'Война и награды'],
  ['titles', 'Титулы и звания'],
  ['stories', 'Случаи и предания'],
  ['documents', 'Документы и источники'],
  ['questions', 'Открытые вопросы'],
  ['legacy', 'Перенесённое описание'],
]

let passed = 0
let failed = 0

function check(actual, expected, message) {
  if (actual === expected) {
    passed += 1
  } else {
    failed += 1
    console.error(`FAIL: ${message} — получено ${JSON.stringify(actual)}, ожидалось ${JSON.stringify(expected)}`)
  }
}

// Точные пары ключ → подпись для всех десяти ключей.
for (const [key, label] of EXPECTED) {
  check(BIO_CATEGORIES.find(([k]) => k === key)?.[1], label, `подпись для ключа '${key}'`)
}

// Порядок ключей совпадает с эталонным (он же порядок опций в селекте).
check(
  JSON.stringify(BIO_CATEGORIES.map(([key]) => key)),
  JSON.stringify(EXPECTED.map(([key]) => key)),
  'порядок ключей BIO_CATEGORIES',
)

// Решения владельца данных от 20.12.2026.
check(catLabel('titles'), 'Титулы и звания', "catLabel('titles')")
check(catLabel('health'), 'О здоровье', "catLabel('health')")

// Fallback неизвестного ключа — обёртка «Другое (…)», сырой ключ не показывается.
check(catLabel('zzz_unknown'), 'Другое (zzz_unknown)', "catLabel('zzz_unknown')")
check(fallbackLabel('zzz_unknown'), 'Другое (zzz_unknown)', "fallbackLabel('zzz_unknown')")

// Ключи уникальны (дубликат сломал бы и поиск подписи, и key у опций).
const keys = BIO_CATEGORIES.map(([key]) => key)
check(new Set(keys).size, keys.length, 'уникальность ключей BIO_CATEGORIES')

console.log(`bioCategories_test: ${passed}/${passed + failed} PASS`)
process.exit(failed === 0 ? 0 : 1)