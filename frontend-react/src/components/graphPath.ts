// graphPath.ts — кратчайший путь (BFS) между двумя персонами в графе связей
// (волна 1, 20.12). Граф НЕОРЕНТИРОВАННЫЙ; вершины — люди (uuid) и узлы
// браков (union-узлы U<i>); рёбра — ровно рёбра mermaid-графа (built.edges
// в nid-пространстве): супруг→узел брака, узел брака→ребёнок (правило
// атрибуции 18.12) либо прямое ребро родитель→ребёнок.
//
// Путь подсвечивается в графе классами ftPath (узлы) / ftEdgePath (рёбра) —
// см. applyHighlight в MermaidGraph.tsx и правила в styles/app.css.
// Тестируется вне React: tests/graphPath_test.mjs.

import type { MermaidGraph } from '../mermaidGraph.ts'

/** Найденный путь в nid-пространстве графа. */
export interface ShortestPath {
  /** uuid людей по порядку пути (от старта к концу). */
  personUuids: string[]
  /** id union-узлов (U<i>) по порядку пути (пусто, если путь не через браки). */
  unionNids: string[]
  /** Рёбра по порядку пути: [fromNid, toNid] — пара из built.edges. */
  edges: [string, string][]
}

/**
 * Кратчайший путь от startUuid до endUuid в неориентированном графе рёбер
 * built.edges. Семантика:
 * - оба конца должны быть людьми графа (personNodeId); один и тот же человек
 *   или неизвестный uuid → null;
 * - изолированный человек (нет рёбер) → null;
 * - разрозненные компоненты → null;
 * - кратчайший по числу рёбер; при равной длине побеждает путь, обнаруженный
 *   раньше в BFS — порядок обхода детерминирован (соседи в порядке строк
 *   built.edges, очередь — FIFO), результат воспроизводим.
 * Возвращает цепочку вершин, разложенную на людей/браки и рёбра.
 */
export function shortestPathToNids(
  built: MermaidGraph,
  startUuid: string,
  endUuid: string,
): ShortestPath | null {
  const start = built.personNodeId.get(startUuid)
  const end = built.personNodeId.get(endUuid)
  if (!start || !end || start === end) return null

  // Обратный мап nid → uuid (люди); union-узлы (U<i>) в него не входят.
  const uuidOfNid = new Map<string, string>()
  for (const [uuid, nid] of built.personNodeId) uuidOfNid.set(nid, uuid)

  // Список смежности в обе стороны; порядок — порядок рёбер built.edges.
  const adj = new Map<string, string[]>()
  const link = (a: string, b: string) => {
    let list = adj.get(a)
    if (!list) {
      list = []
      adj.set(a, list)
    }
    list.push(b)
  }
  for (const [a, b] of built.edges) {
    link(a, b)
    link(b, a)
  }
  if (!adj.has(start) || !adj.has(end)) return null

  // BFS с указателем родителя; конец достигнут — разворачиваем цепочку.
  const prev = new Map<string, string>()
  const seen = new Set<string>([start])
  const queue: string[] = [start]
  let found = false
  for (let head = 0; head < queue.length && !found; head++) {
    const cur = queue[head]
    for (const next of adj.get(cur) ?? []) {
      if (seen.has(next)) continue
      seen.add(next)
      prev.set(next, cur)
      if (next === end) {
        found = true
        break
      }
      queue.push(next)
    }
  }
  if (!found) return null

  const chain: string[] = [end]
  let cur = end
  while (cur !== start) {
    cur = prev.get(cur) as string
    chain.push(cur)
  }
  chain.reverse()

  const personUuids: string[] = []
  const unionNids: string[] = []
  const edges: [string, string][] = []
  for (let i = 0; i < chain.length; i++) {
    const nid = chain[i]
    const uuid = uuidOfNid.get(nid)
    if (uuid !== undefined) personUuids.push(uuid)
    else unionNids.push(nid)
    if (i > 0) edges.push([chain[i - 1], nid])
  }
  return { personUuids, unionNids, edges }
}