// mediaNav_test.mjs — ЮНИТ-ТЕСТЫ модуля просмотра медиа (src/mediaNav.ts):
// wrap-around навигация, инлайн-подсписок PDF и хранение «просмотренного».
// Запуск: node tests/mediaNav_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу search_test.mjs: assert + счётчик, итог «mediaNav_test: N/N PASS»,
// exit 1 при провалах.
//
// Покрытия:
//  T1 shiftIndex: wrap-around в обе стороны (с конца на начало и обратно).
//  T2 shiftIndex: length 0/1 → current без сдвига.
//  T3 ключ ft.viewed.<personId>; отметки разных персон не смешиваются.
//  T4 markViewed не дублирует id при повторной метке.
//  T5 битый JSON / не-массив / падающее хранилище → пустой Set без исключения.
//  T6 defaultStorage без sessionStorage (приватный режим / Node) не роняет UI.
//  T7 isInlineMedia: same-origin PDF — инлайн; внешний URL / не-PDF — нет.
//  T8 inlineNavList: подсписок инлайн-медиа в исходном порядке сетки.

import assert from 'node:assert/strict'

import {
  defaultStorage,
  inlineNavList,
  isInlineMedia,
  loadViewed,
  markViewed,
  shiftIndex,
  viewedKey,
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

/** In-memory паритет sessionStorage для тестов. */
function memStorage() {
  const map = new Map()
  return {
    map,
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
  }
}

const M = (id, url) => ({ id, url })

t('T1 shiftIndex заворачивает в обе стороны', () => {
  assert.equal(shiftIndex(0, -1, 5), 4)
  assert.equal(shiftIndex(4, 1, 5), 0)
  assert.equal(shiftIndex(2, 1, 5), 3)
  assert.equal(shiftIndex(2, -1, 5), 1)
})

t('T2 length 0/1 — без сдвига', () => {
  assert.equal(shiftIndex(0, 1, 0), 0)
  assert.equal(shiftIndex(0, -1, 1), 0)
  assert.equal(shiftIndex(0, 1, 1), 0)
})

t('T3 ключ ft.viewed.<personId>, персоны изолированы', () => {
  assert.equal(viewedKey('p1'), 'ft.viewed.p1')
  const s = memStorage()
  markViewed(s, 'p1', 'm1')
  assert.ok(s.map.has('ft.viewed.p1'))
  assert.deepEqual(loadViewed(s, 'p1'), new Set(['m1']))
  assert.equal(loadViewed(s, 'p2').size, 0)
})

t('T4 повторная метка не дублирует id', () => {
  const s = memStorage()
  markViewed(s, 'p', 'm1')
  const second = markViewed(s, 'p', 'm1')
  assert.equal(second.size, 1)
  assert.equal(s.map.get('ft.viewed.p'), '["m1"]')
  markViewed(s, 'p', 'm2')
  assert.equal(loadViewed(s, 'p').size, 2)
  assert.ok(loadViewed(s, 'p').has('m2'))
})

t('T5 битый JSON / не-массив / падающее хранилище → пустой Set', () => {
  const s = memStorage()
  s.map.set('ft.viewed.px', '{сломанный json')
  assert.equal(loadViewed(s, 'px').size, 0)
  s.map.set('ft.viewed.px', '{"a":1}')
  assert.equal(loadViewed(s, 'px').size, 0)
  s.map.set('ft.viewed.px', '["ok", 42, null]')
  assert.deepEqual(loadViewed(s, 'px'), new Set(['ok']))
  // хранилище, бросающее на каждом вызове, тоже не роняет load/mark
  const boom = {
    getItem: () => {
      throw new Error('denied')
    },
    setItem: () => {
      throw new Error('denied')
    },
  }
  assert.equal(loadViewed(boom, 'px').size, 0)
  assert.equal(markViewed(boom, 'px', 'm').size, 1)
})

t('T6 defaultStorage без sessionStorage не роняет UI', () => {
  // В Node нет window/sessionStorage — доступы внутри try/catch дефолта.
  assert.equal(defaultStorage.getItem('ft.viewed.any'), null)
  defaultStorage.setItem('ft.viewed.any', '[]')
})

t('T7 isInlineMedia: same-origin PDF — инлайн, остальное — нет', () => {
  assert.equal(isInlineMedia(M('a', '/media/p1/doc.pdf')), true)
  assert.equal(isInlineMedia(M('b', 'media/p1/doc.pdf')), true)
  assert.equal(isInlineMedia(M('c', 'https://ex.com/a.pdf')), false)
  assert.equal(isInlineMedia(M('d', 'http://ex.com/a.pdf')), false)
  assert.equal(isInlineMedia(M('e', '/media/p1/photo.jpg')), false)
  assert.equal(isInlineMedia(M('f', '/media/p1/doc.PDF')), true)
})

t('T8 inlineNavList — подсписок инлайн-медиа в исходном порядке', () => {
  const list = [
    M('1', '/media/p1/a.jpg'),
    M('2', '/media/p1/b.pdf'),
    M('3', 'https://ex.com/c.pdf'),
    M('4', '/media/p1/d.pdf'),
  ]
  assert.deepEqual(
    inlineNavList(list).map((m) => m.id),
    ['2', '4'],
  )
  assert.deepEqual(inlineNavList([]), [])
})

console.log(`mediaNav_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)
