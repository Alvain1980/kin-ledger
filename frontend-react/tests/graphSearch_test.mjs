// graphSearch_test.mjs — ЮНИТ-ТЕСТЫ поиска людей для тулбара графа
// (graphSearch.ts). Запуск: node tests/graphSearch_test.mjs
// (Node ≥ 23.6 — type stripping для .ts).
//
// По образцу search_test.mjs: assert + счётчик, итог «graphSearch_test: N/N PASS»,
// exit 1 при провалах.
//
// Покрытия:
//  T1 пустой/пробельный/undefined запрос → пустой список (dropdown не «на всех»).
//  T2 подстрока по ФИО, регистронезависимо, нормализация ё→е (логика из
//     personFilter НЕ дублируется — проверяется паритет с filterPeopleByQuery).
//  T3 форма результата: id/name/years; отсутствующие years → ''; лимит по умолчанию.
//  T4 limit урезает список; limit=0 → пусто.
//  T5 resultAt: границы индекса (отрицательный, >= length, в диапазоне).
//  T6 moveActiveIdx: зацикливание в обе стороны, пустой список → -1.

import assert from 'node:assert/strict'

import { searchPeople, resultAt, moveActiveIdx, SEARCH_MAX_RESULTS } from '../src/components/graphSearch.ts'
import { filterPeopleByQuery } from '../src/screens/personFilter.ts'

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

const people = [
  { id: 'u1', name: 'Соколов Роман', years: '1985' },
  { id: 'u2', name: 'Соколова Виктория', years: '1988' },
  { id: 'u3', name: 'Иванов Пётр', years: '1960–2020' },
  { id: 'u4', name: 'Иванова Мария', years: '' },
  { id: 'u5', name: 'Смирнов Фёдор', years: '1910' },
]

t('T1 пустой, пробельный и undefined запрос → пустой список', () => {
  assert.deepEqual(searchPeople(people, ''), [])
  assert.deepEqual(searchPeople(people, '   '), [])
  assert.deepEqual(searchPeople(people, undefined), [])
  assert.deepEqual(searchPeople(people, null), [])
})

t('T2 подстрока по ФИО: регистр, ё→е — паритет с filterPeopleByQuery', () => {
  // паритет: searchPeople находит ровно то же, что filterPeopleByQuery
  const byQuery = filterPeopleByQuery(people, 'соколов')
  const found = searchPeople(people, 'соколов')
  assert.deepEqual(found.map((r) => r.id), byQuery.map((p) => p.id))
  assert.equal(found.length, 2)
  // ё→е в обе стороны (запрос и имя)
  assert.equal(searchPeople(people, 'соколов роман').length, 1)
  assert.equal(searchPeople(people, 'СОКОЛОВ РОМАН').length, 1)
  assert.equal(searchPeople(people, 'ФЁДОР').length, 1)
  assert.equal(searchPeople(people, 'федор').length, 1)
})

t('T3 форма результата: id/name/years; отсутствующие years → ""; лимит по умолчанию', () => {
  const found = searchPeople(people, 'ивано')
  assert.equal(found.length, 2)
  assert.deepEqual(found[0], { id: 'u3', name: 'Иванов Пётр', years: '1960–2020' })
  assert.deepEqual(found[1], { id: 'u4', name: 'Иванова Мария', years: '' })
  // years отсутствует вовсе → ''
  const noYears = [{ id: 'x', name: 'Без Годов' }]
  assert.deepEqual(searchPeople(noYears, 'без'), [{ id: 'x', name: 'Без Годов', years: '' }])
  assert.equal(SEARCH_MAX_RESULTS, 12)
  const many = Array.from({ length: 20 }, (_, i) => ({ id: `m${i}`, name: 'Поиск_person' }))
  assert.equal(searchPeople(many, 'поиск').length, SEARCH_MAX_RESULTS)
})

t('T4 limit урезает список; limit=0 → пусто', () => {
  assert.equal(searchPeople(people, 'ивано', 1).length, 1)
  assert.equal(searchPeople(people, 'ивано', 1)[0].id, 'u3')
  assert.equal(searchPeople(people, 'ивано', 0).length, 0)
})

t('T5 resultAt: границы индекса', () => {
  const res = [{ id: 'a', name: 'A', years: '' }, { id: 'b', name: 'B', years: '' }]
  assert.equal(resultAt(res, 0).id, 'a')
  assert.equal(resultAt(res, 1).id, 'b')
  assert.equal(resultAt(res, -1), null)
  assert.equal(resultAt(res, 2), null)
  assert.equal(resultAt([], 0), null)
})

t('T6 moveActiveIdx: зацикливание в обе стороны; пустой список → -1', () => {
  assert.equal(moveActiveIdx(-1, 1, 3), 0) // ничто + 1 → первый
  assert.equal(moveActiveIdx(0, 1, 3), 1)
  assert.equal(moveActiveIdx(2, 1, 3), 0) // зацикливание вперёд
  assert.equal(moveActiveIdx(-1, -1, 3), 2) // ничто - 1 → последний
  assert.equal(moveActiveIdx(0, -1, 3), 2)
  assert.equal(moveActiveIdx(0, -5, 3), 1) // большой отрицательный шаг
  assert.equal(moveActiveIdx(0, 7, 3), 1) // большой положительный шаг
  assert.equal(moveActiveIdx(0, 1, 0), -1)
  assert.equal(moveActiveIdx(0, 1, -2), -1)
})

t('T7 дельта 20.12.2026: матч по ФИО-полям (форма id/name/years сохраняется)', () => {
  const withFields = [
    {
      id: 'f1',
      name: 'Иванов Роман',
      last_name: 'Иванов',
      first_name: 'Роман',
      middle_name: '',
      name_note: '',
      years: '1880',
    },
    {
      id: 'f2',
      name: 'Зоя Матвеевна (урожд. Соколова)',
      last_name: '',
      first_name: 'Зоя',
      middle_name: 'Матвеевна',
      name_note: '(урожд. Соколова)',
      years: '1920',
    },
  ]
  // Поиск по части любого поля; форма результата — id/name/years (name из display-строки).
  assert.deepEqual(searchPeople(withFields, 'роман'), [{ id: 'f1', name: 'Иванов Роман', years: '1880' }])
  assert.deepEqual(searchPeople(withFields, 'урожд').map((r) => r.id), ['f2'])
  assert.deepEqual(searchPeople(withFields, 'матвеевна').map((r) => r.id), ['f2'])
  // Паритет с filterPeopleByQuery на ФИО-полях.
  assert.equal(searchPeople(withFields, 'иванов').length, filterPeopleByQuery(withFields, 'иванов').length)
})

console.log(`graphSearch_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)