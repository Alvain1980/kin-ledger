// Поколенческие ряды (требование: отрисовка дерева по поколениям — родители
// корневого union и родители супруга должны быть на одном уровне).
//
// ПРОБЛЕМА ПРЕДЫДУЩЕГО АЛГОРИТМА (эффективные ряды, брачные компоненты):
// ряды якорятся на ВЕРХНЕГО предка (row 0 у самых верхних), а распространение
// row(child) >= row(parent)+1 даёт рядам ЗНАЧЕНИЕ ДЛИНЫ ЦЕПОЧКИ СВЕРХУ.
// Разные по длине цепочки над родителями корневго union рвали их по разным
// рядам: родители с 3-звеньевой цепочкой получали ряд 2, а родители с
// 2-звеньевой — ряд 1, хотя оба — родители участников корневого union и по
// поколению равны.
//
// НОВЫЙ АЛГОРИТМ — ряды = ПОКОЛЕНИЯ, якорь = КОРНЕВОЙ UNION:
// 1. Корневой union = пара из семей (tree.families, дельта 18.12.2026;
//    GenPair структурно совместим с Family: {a, b}) с максимальным span =
//    |ancSet(a) ∪ ancSet(b)| + |descSet(a) ∪ descSet(b)| (предки + потомки
//    супругов); tie → первая пара в порядке семей. В сиде демо-семьи это
//    корневой union. Нет валидных пар → якорь = персона с
//    максимальным (anc+desc), tie → первая в порядке people.
// 2. gen членов корневого union = 0. BFS в обе стороны от якоря (очередь
//    детерминирована: инициализация в порядке people, FIFO):
//      ребёнок u при gen(u)=g  → предлагает g+1;
//      родитель u при gen(u)=g → предлагает g-1;
//      супруг u при gen(u)=g   → предлагает g (равенство поколений брака);
//    непосещённой присваиваем предложение; уже присвоенной с ДРУГИМ значением
//    — конфликт: предупреждение 'generation_conflict', держим первое значение
//    (порядок BFS детерминирован).
// 3. Неодносвязные компоненты (нет ребра к якорю): своя BFS со своим якорем
//    (та же формула span внутри компоненты), gen якоря компоненты = 0 —
//    семья встаёт на ряд корневого поколения.
// 4. Изолированные персоны (ноль рёбер) — верхний ряд (minGen всей
//    раскладки), а не gen 0 корня (запрос 12.12: изолированные — верхний
//    ряд, правый край; сторона остаётся OUT_R).
// 5. Возврат: rows: Map id → gen (знаковое: отрицательные — предки корневго
//    поколения, положительные — потомки; изолированные — minGen), warnings.
//
// МОДУЛЬ БЕЗ ИМПОРТОВ и erasable-only (enum/namespace запрещены): его
// импортируют layout.js и node strip-types тесты (tests/generations_test.mjs)
// по образцу src/layout/sides.ts. Чистая функция: неизменный вход →
// идентичный результат; детерминизм от порядка people и семей во входе.

export interface GenPerson {
  id: string
}

export interface GenLink {
  parent_id: string
  child_id: string
}

export interface GenPair {
  a: string
  b: string
}

export interface GenWarning {
  type: string
  pairs?: string[][]
  message: string
}

export interface GenResult {
  rows: Map<string, number>
  warnings: GenWarning[]
}

function buildAdj(people: GenPerson[], parentChild: GenLink[] | undefined, families: GenPair[] | undefined) {
  const ids = new Set(people.map((p) => p.id))
  const parentsOf = new Map<string, string[]>()
  const childrenOf = new Map<string, string[]>()
  const partnersOf = new Map<string, string[]>()
  for (const link of parentChild || []) {
    if (!link || !ids.has(link.parent_id) || !ids.has(link.child_id)) continue
    if (link.parent_id === link.child_id) continue
    if (!parentsOf.has(link.child_id)) parentsOf.set(link.child_id, [])
    parentsOf.get(link.child_id)!.push(link.parent_id)
    if (!childrenOf.has(link.parent_id)) childrenOf.set(link.parent_id, [])
    childrenOf.get(link.parent_id)!.push(link.child_id)
  }
  for (const pair of families || []) {
    if (!pair || !ids.has(pair.a) || !ids.has(pair.b) || pair.a === pair.b) continue
    if (!partnersOf.has(pair.a)) partnersOf.set(pair.a, [])
    if (!partnersOf.has(pair.b)) partnersOf.set(pair.b, [])
    partnersOf.get(pair.a)!.push(pair.b)
    partnersOf.get(pair.b)!.push(pair.a)
  }
  return { ids, parentsOf, childrenOf, partnersOf }
}

// Множества предков и потомков (защита от циклов: visiting-обрыв).
function makeSets(ids: Set<string>, parentsOf: Map<string, string[]>, childrenOf: Map<string, string[]>) {
  const ancCache = new Map<string, Set<string>>()
  const descCache = new Map<string, Set<string>>()
  const ancVisiting = new Set<string>()
  const descVisiting = new Set<string>()

  function ancSetOf(id: string): Set<string> {
    const hit = ancCache.get(id)
    if (hit) return hit
    if (ancVisiting.has(id)) return new Set()
    ancVisiting.add(id)
    const acc = new Set<string>()
    for (const pid of parentsOf.get(id) || []) {
      if (pid === id || !ids.has(pid)) continue
      acc.add(pid)
      for (const g of ancSetOf(pid)) acc.add(g)
    }
    ancVisiting.delete(id)
    ancCache.set(id, acc)
    return acc
  }
  function descSetOf(id: string): Set<string> {
    const hit = descCache.get(id)
    if (hit) return hit
    if (descVisiting.has(id)) return new Set()
    descVisiting.add(id)
    const acc = new Set<string>()
    for (const cid of childrenOf.get(id) || []) {
      if (cid === id || !ids.has(cid)) continue
      acc.add(cid)
      for (const g of descSetOf(cid)) acc.add(g)
    }
    descVisiting.delete(id)
    descCache.set(id, acc)
    return acc
  }
  function spanOf(id: string): number {
    const acc = new Set<string>(ancSetOf(id))
    for (const g of descSetOf(id)) acc.add(g)
    return acc.size
  }
  return { ancSetOf, descSetOf, spanOf }
}

// Якорь поколения: пара с максимальным span; tie → первая в порядке входа.
// Нет пар → персона с максимальным span; tie → первая в порядке people.
function findAnchor(
  people: GenPerson[],
  families: GenPair[] | undefined,
  ids: Set<string>,
  spanOf: (id: string) => number,
): string[] {
  let best: string[] | null = null
  let bestSpan = -1
  for (const pair of families || []) {
    if (!pair || !ids.has(pair.a) || !ids.has(pair.b) || pair.a === pair.b) continue
    const s = spanOf(pair.a) + spanOf(pair.b)
    if (s > bestSpan) {
      bestSpan = s
      best = [pair.a, pair.b]
    }
  }
  if (best) return best
  for (const p of people) {
    const s = spanOf(p.id)
    if (s > bestSpan) {
      bestSpan = s
      best = [p.id]
    }
  }
  return best ?? []
}

// BFS от якоря: child → +1, parent → -1, spouse → 0. Конфликт значения —
// предупреждение, держим первое (BFS-порядок детерминирован).
function bfsFrom(
  anchor: string[],
  rows: Map<string, number>,
  parentsOf: Map<string, string[]>,
  childrenOf: Map<string, string[]>,
  partnersOf: Map<string, string[]>,
  conflicts: string[][],
) {
  const queue: string[] = []
  for (const id of anchor) {
    if (!rows.has(id)) {
      rows.set(id, 0)
      queue.push(id)
    }
  }
  while (queue.length > 0) {
    const u = queue.shift()!
    const g = rows.get(u)!
    const propose = (v: string, ng: number) => {
      const cur = rows.get(v)
      if (cur === undefined) {
        rows.set(v, ng)
        queue.push(v)
      } else if (cur !== ng) {
        conflicts.push([u, v])
      }
    }
    for (const c of childrenOf.get(u) || []) propose(c, g + 1)
    for (const p of parentsOf.get(u) || []) propose(p, g - 1)
    for (const s of partnersOf.get(u) || []) propose(s, g)
  }
}

export function computeGenerationRows(
  people: GenPerson[],
  parentChild: GenLink[] | undefined,
  families: GenPair[] | undefined,
): GenResult {
  const warnings: GenWarning[] = []
  const { ids, parentsOf, childrenOf, partnersOf } = buildAdj(people, parentChild, families)
  const { spanOf } = makeSets(ids, parentsOf, childrenOf)

  const rows = new Map<string, number>()
  const conflicts: string[][] = []

  // Главный якорь (корневой union) и его BFS.
  const anchor = findAnchor(people, families, ids, spanOf)
  bfsFrom(anchor, rows, parentsOf, childrenOf, partnersOf, conflicts)

  // Неодносвязные компоненты: своя BFS со своим якорем (gen 0).
  // Компоненты обходим в порядке первого вхождения людей в people.
  const seen = new Set<string>(rows.keys())
  for (const p of people) {
    if (seen.has(p.id)) continue
    // Соберём компоненту: недостижимые из уже посещённого граф-ребром.
    const comp: string[] = []
    const stack = [p.id]
    const inComp = new Set<string>()
    while (stack.length > 0) {
      const u = stack.pop()!
      if (inComp.has(u) || seen.has(u)) continue
      inComp.add(u)
      comp.push(u)
      for (const v of [
        ...(parentsOf.get(u) || []),
        ...(childrenOf.get(u) || []),
        ...(partnersOf.get(u) || []),
      ]) {
        if (!inComp.has(v) && !seen.has(v)) stack.push(v)
      }
    }
    if (comp.length === 0) continue
    // Якорь компоненты: пара с максимальным span внутри; tie — первая;
    // нет пар — персона с максимальным span; tie — первая в comp.
    let compAnchor: string[] = []
    let bestSpan = -1
    for (const pair of families || []) {
      if (!inComp.has(pair.a) || !inComp.has(pair.b) || pair.a === pair.b) continue
      const s = spanOf(pair.a) + spanOf(pair.b)
      if (s > bestSpan) {
        bestSpan = s
        compAnchor = [pair.a, pair.b]
      }
    }
    if (compAnchor.length === 0) {
      for (const id of comp) {
        const s = spanOf(id)
        if (s > bestSpan) {
          bestSpan = s
          compAnchor = [id]
        }
      }
    }
    bfsFrom(compAnchor, rows, parentsOf, childrenOf, partnersOf, conflicts)
    for (const id of comp) seen.add(id)
  }

  // Персоны без рёбер и без якорной компоненты (edge-кейс пустого входа):
  // gen 0 — ряд корневого поколения.
  for (const p of people) {
    if (!rows.has(p.id)) rows.set(p.id, 0)
  }

  // (5) Изолированные персоны (ноль рёбер: нет родителей, детей и супруга) —
  // ВЕРХНИЙ ряд (minGen), а не gen 0 корня (запрос 12.12: изолированные —
  // верхний ряд, правый край; сторона при этом остаётся OUT_R). Главный BFS
  // (корневой union) выполнен раньше, так что minGen всей раскладки известен.
  if (rows.size > 0) {
    let minGen = Infinity
    for (const g of rows.values()) if (g < minGen) minGen = g
    for (const p of people) {
      const isolated =
        (parentsOf.get(p.id)?.length ?? 0) === 0 &&
        (childrenOf.get(p.id)?.length ?? 0) === 0 &&
        (partnersOf.get(p.id)?.length ?? 0) === 0
      if (isolated) rows.set(p.id, minGen)
    }
  }

  if (conflicts.length > 0) {
    warnings.push({
      type: 'generation_conflict',
      pairs: conflicts.map((c) => [c[0], c[1]]).sort((a, b) =>
        a[0] + a[1] < b[0] + b[1] ? -1 : 1),
      message: 'конфликт поколенческих предложений (цикл или разная длина ' +
        'цепочек): держим первое значение BFS, ряды детерминированы',
    })
  }

  return { rows, warnings }
}