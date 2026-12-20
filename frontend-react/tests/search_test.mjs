// search_test.mjs — ЮНИТ-ТЕСТЫ фильтра списка людей по ФИО (personFilter.ts).
// Запуск: node tests/search_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу drawer_test.mjs / place_test.mjs: assert + счётчик,
// итог «search_test: N/N PASS», exit 1 при провалах.
//
// Покрытия:
//  T1 пустой/пробельный запрос → тот же массив (без фильтрации).
//  T2 подстрока по ФИО, регистронезависимо.
//  T3 нормализация ё→е в обе стороны (запрос и имя).
//  T4 нет совпадений → пустой массив.
//  T5 null/undefined/'' имя не роняет фильтр.
//  T6 порядок списка сохраняется.
//  T7 дельта 20.12.2026: матч по отдельным ФИО-полям (last/first/middle/
//     name_note), а не только по display-строке name.

import assert from 'node:assert/strict'

import { filterPeopleByQuery, normalizeForSearch } from '../src/screens/personFilter.ts'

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

const P = (name) => ({ id: name, name })
const people = [P('Соколов Роман'), P('Соколова Виктория'), P('Петров Пётр')]

t('T1 пустой и пробельный запрос возвращают исходный массив', () => {
  assert.equal(filterPeopleByQuery(people, ''), people)
  assert.equal(filterPeopleByQuery(people, '   '), people)
  assert.equal(filterPeopleByQuery(people, null), people)
  assert.equal(filterPeopleByQuery(people, undefined), people)
})

t('T2 подстрока по ФИО, регистронезависимо', () => {
  assert.deepEqual(filterPeopleByQuery(people, 'соколов').map((p) => p.id), [
    'Соколов Роман',
    'Соколова Виктория',
  ])
  // Запрос с ё находит имя без ё и наоборот — одна и та же буква после нормализации.
  assert.deepEqual(filterPeopleByQuery(people, 'ПЁТР').map((p) => p.id), ['Петров Пётр'])
  assert.deepEqual(filterPeopleByQuery(people, 'петр').map((p) => p.id), ['Петров Пётр'])
})

t('T3 нормализация ё→е работает с обеих сторон', () => {
  const withYo = [P('Ёлка Наталья'), P('Елена')]
  // Запрос без ё находит имя с ё, и запрос с ё — имя без ё.
  assert.deepEqual(filterPeopleByQuery(withYo, 'елка').map((p) => p.name), ['Ёлка Наталья'])
  assert.deepEqual(filterPeopleByQuery(withYo, 'ЁЛКА').map((p) => p.name), ['Ёлка Наталья'])
  assert.deepEqual(filterPeopleByQuery(withYo, 'ёлка').map((p) => p.name), ['Ёлка Наталья'])
  assert.equal(normalizeForSearch('Ёж ЁЖ'), 'еж еж')
})

t('T4 нет совпадений → пустой массив', () => {
  assert.deepEqual(filterPeopleByQuery(people, 'сидор'), [])
})

t('T5 null/undefined/отсутствующее имя не роняет фильтр', () => {
  const broken = [
    { id: 'a', name: null },
    { id: 'b', name: undefined },
    { id: 'c' },
    P('Анна'),
  ]
  assert.deepEqual(filterPeopleByQuery(broken, 'анна').map((p) => p.id), ['Анна'])
  assert.equal(filterPeopleByQuery(broken, '').length, 4)
})

t('T6 порядок списка сохраняется', () => {
  const shuffled = [P('Виктория Соколова'), P('Пётр Петров'), P('Роман Соколов')]
  assert.deepEqual(filterPeopleByQuery(shuffled, 'сокол').map((p) => p.name), [
    'Виктория Соколова',
    'Роман Соколов',
  ])
})

t('T7 матч по отдельным ФИО-полям (дельта 20.12.2026)', () => {
  // name — тех-запись, ФИО живёт в полях: запрос ловится ТОЛЬКО через поле.
  const byFields = [
    { id: 'a', name: 'Тех-запись', last_name: 'Смирнов', first_name: 'Фёдор', middle_name: '', name_note: '' },
    { id: 'b', name: 'Тех-запись 2', last_name: '', first_name: 'Зоя', middle_name: 'Игоревна', name_note: '(урожд. Соколова)' },
    { id: 'c', name: 'Соколов Игорь Петрович', last_name: 'Соколов', first_name: 'Игорь', middle_name: 'Петрович', name_note: '' },
  ]
  assert.deepEqual(filterPeopleByQuery(byFields, 'смирнов').map((p) => p.id), ['a'])
  assert.deepEqual(filterPeopleByQuery(byFields, 'федор').map((p) => p.id), ['a']) // ё→е
  assert.deepEqual(filterPeopleByQuery(byFields, 'игор').map((p) => p.id), ['b', 'c'])
  assert.deepEqual(filterPeopleByQuery(byFields, 'урожд').map((p) => p.id), ['b']) // name_note
  assert.deepEqual(filterPeopleByQuery(byFields, 'ПЕТРОВИЧ').map((p) => p.id), ['c']) // регистр
  // Паритет: персона с заполненными полями и каноничным name (данные
  // после нормализации 20.12) — «Роман» находит «Иванов Роман».
  const live = [
    { id: 'l1', name: 'Иванов Роман', last_name: 'Иванов', first_name: 'Роман', middle_name: '', name_note: '' },
  ]
  assert.deepEqual(filterPeopleByQuery(live, 'роман').map((p) => p.id), ['l1'])
  assert.deepEqual(filterPeopleByQuery(live, 'иванов роман').map((p) => p.id), ['l1'])
  // Край через границу ФИО-полей (спека personFilter.ts): «ов Арт» склеен из
  // хвоста фамилии и начала имени — в отдельном поле такой подстроки нет,
  // матчится ТОЛЬКО через денормализованный name. Защита от рефакторинга,
  // заменяющего поиск по name независимыми полями.
  const cross = [
    { id: 'x1', name: 'Соколов Артём Игоревич', last_name: 'Соколов', first_name: 'Артём', middle_name: 'Игоревич', name_note: '' },
  ]
  assert.deepEqual(filterPeopleByQuery(cross, 'ов Арт').map((p) => p.id), ['x1'])
})

console.log(`search_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)