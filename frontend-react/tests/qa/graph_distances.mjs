// graph_distances.mjs — BFS-расстояния между персонами в графе FamilyTree.
// Воспроизводит построение графа из src/mermaidGraph.ts (узлы P<i> + U<i>,
// рёбра супруг→союз и parent_child→(союз→ребёнок | родитель→ребёнок) по
// правилу атрибуции). Нужен для подбора контрольных пар QA-тестов пути
// (склонение «ребро/ребра/рёбер») и проверки связности.
// Запуск: node tests/qa/graph_distances.mjs [tree_id]
import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'
const HERE = path.dirname(fileURLToPath(import.meta.url))

const BASE = process.env.FT_BASE || 'http://localhost:8770'
const treeId = process.argv[2] || 'c334e48395214bee94feebf098b8531f'
const tree = await (await fetch(`${BASE}/api/tree?tree_id=${treeId}`)).json()

const people = tree.people || []
const families = tree.families || []
const parentChild = tree.parent_child || []

// personNodeId: p.id → P<i>
const personNodeId = new Map()
people.forEach((p, i) => personNodeId.set(p.id, `P${i}`))
const nameOf = (id) => people.find((p) => p.id === id)?.name ?? id

// unions: U<i>, spouseIds [a, b]
const unions = []
families.forEach((f, i) => unions.push({ id: `U${i}`, familyId: f.id, spouseIds: [f.a, f.b] }))

// edges (dedup, directed как в mermaid, но BFS делаем неориентированным)
const edges = []
const edgeSeen = new Set()
const addEdge = (from, to) => {
  const key = `${from}>${to}`
  if (edgeSeen.has(key)) return
  edgeSeen.add(key)
  edges.push([from, to])
}
// супруг → союз
for (const u of unions) {
  for (const sid of u.spouseIds) {
    const nid = personNodeId.get(sid)
    if (nid) addEdge(nid, u.id)
  }
}
// parent_child → (союз→ребёнок | родитель→ребёнок)
const parentsOf = new Map()
for (const pc of parentChild) {
  const set = parentsOf.get(pc.child_id)
  if (set) set.add(pc.parent_id)
  else parentsOf.set(pc.child_id, new Set([pc.parent_id]))
}
for (const pc of parentChild) {
  const childNid = personNodeId.get(pc.child_id)
  const parentNid = personNodeId.get(pc.parent_id)
  if (!childNid || !parentNid) continue
  const parentSet = parentsOf.get(pc.child_id) ?? new Set()
  const unionIds = []
  for (const u of unions) {
    const [a, b] = u.spouseIds
    const isParentUnion = a === pc.parent_id || b === pc.parent_id
    if (isParentUnion && parentSet.has(a) && parentSet.has(b)) unionIds.push(u.id)
  }
  if (unionIds.length > 0) {
    for (const uid of unionIds) addEdge(uid, childNid)
  } else {
    addEdge(parentNid, childNid)
  }
}

// adjacency (неориентированная)
const adj = new Map()
for (const [a, b] of edges) {
  if (!adj.has(a)) adj.set(a, [])
  if (!adj.has(b)) adj.set(b, [])
  adj.get(a).push(b)
  adj.get(b).push(a)
}

// BFS от каждого person-узла
function bfs(start) {
  const dist = new Map([[start, 0]])
  const prev = new Map([[start, null]])
  const q = [start]
  while (q.length) {
    const cur = q.shift()
    for (const nb of adj.get(cur) || []) {
      if (!dist.has(nb)) { dist.set(nb, dist.get(cur) + 1); prev.set(nb, cur); q.push(nb) }
    }
  }
  return { dist, prev }
}
function pathTo(prev, target) {
  const parts = []
  let cur = target
  while (cur) { parts.unshift(cur); cur = prev.get(cur) }
  return parts
}

const personNids = people.map((p) => personNodeId.get(p.id))
const nidName = new Map()
for (const p of people) nidName.set(personNodeId.get(p.id), p.name)
const byDist = { 1: [], 2: [], 13: [] }
const reachable = new Map()
for (const src of personNids) {
  const { dist, prev } = bfs(src)
  for (const dst of personNids) {
    if (dst === src || !dist.has(dst)) continue
    const d = dist.get(dst)
    if (byDist[d] && byDist[d].length < 6) {
      byDist[d].push({ src: nidName.get(src), dst: nidName.get(dst), d, nodes: pathTo(prev, dst).length })
    }
  }
  // достижимость
  let allReach = true
  for (const dst of personNids) if (dst !== src && !dist.has(dst)) allReach = false
  reachable.set(nidName.get(src), allReach)
}

console.log('nodes:', adj.size, 'edges:', edges.length, 'persons:', people.length, 'unions:', unions.length)
const unreachable = [...reachable.entries()].filter(([, v]) => !v).map(([k]) => k)
console.log('graph connected (all persons reachable):', unreachable.length === 0, unreachable.length ? 'UNREACHABLE: ' + unreachable.join(', ') : '')
for (const d of [1, 2, 13]) {
  console.log(`\n=== distance ${d} (${byDist[d].length} sample pairs) ===`)
  for (const p of byDist[d]) console.log(`  ${p.src}  ↔  ${p.dst}  (nodes on path: ${p.nodes})`)
}