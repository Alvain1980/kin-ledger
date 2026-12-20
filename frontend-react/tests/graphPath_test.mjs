// graphPath_test.mjs — ЮНИТ-ТЕСТЫ BFS-пути между персонами (graphPath.ts).
// Запуск: node tests/graphPath_test.mjs (Node ≥ 23.6 — type stripping для .ts).
//
// По образцу search_test.mjs: assert + счётчик, итог «graphPath_test: N/N PASS»,
// exit 1 при провалах.
//
// Фикстуры строят built-структуру в nid-пространстве (P<i>/U<i>) вручную —
// та же форма, что возвращает buildMermaidGraph (mermaidGraph.ts):
// personNodeId: Map<uuid, nid>, edges: [fromNid, toNid][].
//
// Покрытия:
//  T1 прямое ребро (родитель→ребёнок): путь из 1 ребра, 2 человека.
//  T2 путь через узел брака (супруг→U→ребёнок): 2 ребра, люди+union.
//  T3 длинный путь по цепочке поколений (минимальный по числу рёбер).
//  T4 равная длина — детерминированный выбор (порядок built.edges).
//  T5 один и тот же человек → null.
//  T6 неизвестный uuid → null.
//  T7 изолированный человек (нет рёбер) → null.
//  T8 разрозненные компоненты → null.
//  T9 порядок personUuids: от старта к концу; unionNids по порядку.

import assert from 'node:assert/strict'

import { shortestPathToNids } from '../src/components/graphPath.ts'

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

/** built-структура минимальной формы (personNodeId + edges). */
function built(personIds, edges) {
  const personNodeId = new Map(personIds.map((uuid, i) => [uuid, `P${i}`]))
  return { personNodeId, edges }
}

t('T1 прямое ребро родитель→ребёнок: путь из 1 ребра', () => {
  const b = built(['a', 'b'], [['P0', 'P1']])
  const path = shortestPathToNids(b, 'a', 'b')
  assert.ok(path)
  assert.deepEqual(path.personUuids, ['a', 'b'])
  assert.deepEqual(path.unionNids, [])
  assert.deepEqual(path.edges, [['P0', 'P1']])
  // симметрично: от ребёнка к родителю
  const rev = shortestPathToNids(b, 'b', 'a')
  assert.ok(rev)
  assert.deepEqual(rev.personUuids, ['b', 'a'])
  assert.deepEqual(rev.edges, [['P1', 'P0']])
})

t('T2 путь через узел брака: супруг → U → ребёнок', () => {
  // P0 (муж) → U0 (брак) → P1 (ребёнок); P2 — второй супруг того же брака.
  const b = built(['husband', 'child', 'wife'], [
    ['P0', 'U0'],
    ['U0', 'P1'],
    ['P2', 'U0'],
  ])
  const path = shortestPathToNids(b, 'husband', 'child')
  assert.ok(path)
  assert.deepEqual(path.personUuids, ['husband', 'child'])
  assert.deepEqual(path.unionNids, ['U0'])
  assert.deepEqual(path.edges, [['P0', 'U0'], ['U0', 'P1']])
  // обратный путь от второго супруга к ребёнку — через тот же брак.
  const rev = shortestPathToNids(b, 'wife', 'child')
  assert.ok(rev)
  assert.deepEqual(rev.personUuids, ['wife', 'child'])
  assert.deepEqual(rev.unionNids, ['U0'])
})

t('T3 цепочка поколений: минимальный путь через рёбра', () => {
  // P0—P1—P2—P3 (прямая цепочка), плюс «короткий» ложный обход P0—P3.
  const b = built(['g0', 'g1', 'g2', 'g3'], [
    ['P0', 'P1'],
    ['P1', 'P2'],
    ['P2', 'P3'],
    ['P0', 'P3'], // короткий обход: путь должен ВЫБРАТЬ его (1 ребро)
  ])
  const path = shortestPathToNids(b, 'g0', 'g3')
  assert.ok(path)
  assert.equal(path.edges.length, 1)
  assert.deepEqual(path.personUuids, ['g0', 'g3'])
})

t('T4 равная длина: путь детерминирован (порядок built.edges)', () => {
  // Два пути длины 2: P0—P1—P3 и P0—P2—P3. BFS первым снимает P1.
  const b = built(['a', 'b', 'c', 'd'], [
    ['P0', 'P1'],
    ['P1', 'P3'],
    ['P0', 'P2'],
    ['P2', 'P3'],
  ])
  const path = shortestPathToNids(b, 'a', 'd')
  assert.ok(path)
  assert.equal(path.edges.length, 2)
  assert.deepEqual(path.personUuids, ['a', 'b', 'd'])
  // повторный вызов — тот же результат (детерминизм)
  assert.deepEqual(shortestPathToNids(b, 'a', 'd'), path)
})

t('T5 один и тот же человек → null', () => {
  const b = built(['a', 'b'], [['P0', 'P1']])
  assert.equal(shortestPathToNids(b, 'a', 'a'), null)
})

t('T6 неизвестный uuid → null', () => {
  const b = built(['a', 'b'], [['P0', 'P1']])
  assert.equal(shortestPathToNids(b, 'a', 'zzz'), null)
  assert.equal(shortestPathToNids(b, 'zzz', 'b'), null)
})

t('T7 изолированный человек (нет рёбер) → null', () => {
  // 'solo' не участвует ни в одном ребре (в дереве такие — isolated, в graph
  // не попадают; функция обязана вернуть null, а не упасть).
  const b = built(['solo', 'other', 'third'], [['P1', 'P2']])
  assert.equal(shortestPathToNids(b, 'solo', 'other'), null)
  assert.equal(shortestPathToNids(b, 'other', 'solo'), null)
})

t('T8 разрозненные компоненты → null', () => {
  const b = built(['a', 'b', 'c', 'd'], [
    ['P0', 'P1'], // компонента {a, b}
    ['P2', 'P3'], // компонента {c, d}
  ])
  assert.equal(shortestPathToNids(b, 'a', 'c'), null)
})

t('T9 порядок personUuids: от старта к концу; union-узлы в порядке обхода', () => {
  // a — P0; брак U0 связывает P0 и P1(spouse); P1 — P2(child); P2 — P3(grand).
  // Путь a→grand: P0—U0—P1—P2—P3 (4 ребра, единственный).
  const b = built(['a', 'spouse', 'child', 'grand'], [
    ['P0', 'U0'],
    ['P1', 'U0'],
    ['P1', 'P2'],
    ['P2', 'P3'],
  ])
  const path = shortestPathToNids(b, 'a', 'grand')
  assert.ok(path)
  // на пути все четыре персоны: a, spouse(P1), child(P2), grand(P3)
  assert.deepEqual(path.personUuids, ['a', 'spouse', 'child', 'grand'])
  assert.deepEqual(path.unionNids, ['U0'])
  assert.deepEqual(path.edges, [['P0', 'U0'], ['U0', 'P1'], ['P1', 'P2'], ['P2', 'P3']])
  // путь в обратную сторону — рёбра перевёрнуты, люди тоже.
  const rev = shortestPathToNids(b, 'grand', 'a')
  assert.ok(rev)
  assert.deepEqual(rev.personUuids, ['grand', 'child', 'spouse', 'a'])
})

console.log(`graphPath_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)