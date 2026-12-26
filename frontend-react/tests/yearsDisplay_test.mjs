// yearsDisplay_test.mjs — ЮНИТ-ТЕСТЫ компактного вида years (src/yearsDisplay.ts).
// Решение владельца 27.12.2026: «ум. 1936» → «-1936» (дефис вместо «ум.»), регистр
// префикса не важен; диапазоны и «род. …» не трогаются.
// Запуск: node --test tests/yearsDisplay_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу bioCategories_test.mjs: check-счётчик, итог «yearsDisplay_test: N/N PASS»,
// exit 1 при провалах.

import { displayYears, isDeathOnly } from '../src/yearsDisplay.ts'

// Эталонные пары: [вход, ожидаемый выход] — решение владельца 27.12.2026.
const CASES = [
  // Только дата смерти — дефис вместо «ум.»; регистр префикса не важен.
  ['ум. 1936', '-1936'],
  ['ум. 2026 (осень)', '-2026 (осень)'],
  ['ум. ок. 1929', '-ок. 1929'],
  ['УМ. 1972', '-1972'],
  // Трим перед префиксом и нормализация пробелов после точки.
  [' ум. 1936 ', '-1936'],
  ['ум.  2026', '-2026'],
  // Диапазоны и birth-only — без изменений («ум.» в середине строки — не префикс).
  ['род. 1939', 'род. 1939'],
  ['1949 — 29.03.2005', '1949 — 29.03.2005'],
  ['род. 30.09.1948 — ум. 26.01.1999', 'род. 30.09.1948 — ум. 26.01.1999'],
  ['ок. 1881 — 07.04.1955', 'ок. 1881 — 07.04.1955'],
  // Пустая строка → пустая; только пробелы → пустая.
  ['', ''],
  ['   ', ''],
  // Голый «ум.» без даты — контракт A2: исходная строка, а не «-».
  ['ум.', 'ум.'],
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

for (const [input, expected] of CASES) {
  check(displayYears(input), expected, `displayYears(${JSON.stringify(input)})`)
}

// Предикат isDeathOnly — единственный источник истины о death-only years
// (его же используют displayYears и personLabel метки mermaid-узла).
const DEATH_CASES = [
  ['ум. 1936', true],
  ['род. 1939', false],
  ['1949 — 29.03.2005', false],
  ['ок. 1881 — 07.04.1955', false],
  ['ум. ок. 2000-х (требует сверки)', true],
  ['', false],
]

for (const [input, expected] of DEATH_CASES) {
  check(isDeathOnly(input), expected, `isDeathOnly(${JSON.stringify(input)})`)
}

console.log(`yearsDisplay_test: ${passed}/${passed + failed} PASS`)
process.exit(failed === 0 ? 0 : 1)
