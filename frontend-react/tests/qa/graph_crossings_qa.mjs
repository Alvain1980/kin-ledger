// graph_crossings_qa.mjs — measurement-зонд числа пересечений рёбер в
// ОТРИСОВАННОМ графе «Родового» (эксперимент G1, фаза 0: baseline-зонд для
// свипа оптимизаций раскладки mermaid-графа).
//
// Что делает:
//   1. headless-браузер (Edge, как в остальных qa-зондах) на :8770; вид
//      «Граф» форсируется localStorage ft.view='graph' ДО загрузки страницы.
//   2. Ждёт mermaid-рендер (ленивый elk-чанк ~1.5 MB — таймауты щедрые).
//   3. Эмпирически фиксирует загрузку elk-чанка в network-логах
//      (поле elkChunkLoaded).
//   4. Сэмплирует пути рёбер (.edgePaths path — селектор проверен на живом
//      DOM 20.12.2026): getTotalLength() + getPointAtLength(), ~20–40 точек
//      на ребро → полигональная аппроксимация в user-space SVG.
//   5. Считает пересечения между рёбрами (чистая функция, self-test обязателен
//      ДО вывода baseline-чисел). Ловушка: рёбра, исходящие из одного узла,
//      сходятся в нём — точки пересечения ближе ~40 px к центру узла (или
//      внутри bbox узла + отступ) НЕ считаются пересечениями.
//   6. Печатает baseline-JSON: { elkChunkLoaded, crossCount, edgePairsCrossed,
//      edgeCount, nodeCount, fitScale, width, height, renderMs }.
//
// ВАЖНО: зонд СТРОГО read-only — никаких мутаций данных, только GET-навигация
// и замер DOM. Реальные данные владельца не трогаются; очистка не требуется.
//
// Запуск:
//   node tests/qa/graph_crossings_qa.mjs --selftest   # только валидация счётчика
//   node tests/qa/graph_crossings_qa.mjs              # baseline-замер на живом
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge),
// приложение на :8770 (FT_BASE — override).
//
// Скоупинг DOM: в документе ДВЕ копии графа — main (.mermaid-wrap
// .mermaid-viewport) и печатная light-копия (.print-root, та же геометрия).
// Все замеры — только по main-копии, .print-root исключается.

import { chromium } from './node_modules/playwright/index.mjs'

const APP = process.env.FT_BASE || 'http://127.0.0.1:8770'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// Параметры фильтра «пересечения в узле» (user-space SVG, px viewBox):
//   NODE_FILTER_R — радиус от центра узла (по ТЗ ~40 px);
//   NODE_BBOX_PAD — доп. отступ вокруг bbox узла: узлы широкие (hw может
//   быть ~90+), и рёбра сходятся к ГРАНИЦЕ узла, а не центру — чистого
//   радиуса от центра не хватает, чтобы отсечь конвергенцию у боковых рёбер.
const NODE_FILTER_R = 40
const NODE_BBOX_PAD = 8
// Сэмплирование ребра: число сегментов ≈ длина/8, зажим [20, 40] (ТЗ: 20–40 точек).
const SAMPLE_MIN = 20
const SAMPLE_MAX = 40

// --- Чистая логика пересечений (проверяется self-test'ом) -------------------

// Пересечение отрезков p→q и r→s (собственное пересечение внутри обоих
// отрезков). Точка или null; коллинеарные/параллельные — null.
function segIntersect(p, q, r, s) {
  const d1x = q.x - p.x
  const d1y = q.y - p.y
  const d2x = s.x - r.x
  const d2y = s.y - r.y
  const denom = d1x * d2y - d1y * d2x
  if (Math.abs(denom) < 1e-12) return null // параллельно/коллинеарно
  const t = ((r.x - p.x) * d2y - (r.y - p.y) * d2x) / denom
  const u = ((r.x - p.x) * d1y - (r.y - p.y) * d1x) / denom
  const EPS = 1e-9
  if (t < -EPS || t > 1 + EPS || u < -EPS || u > 1 + EPS) return null
  return { x: p.x + t * d1x, y: p.y + t * d1y }
}

// Точка «в узле»? Радиус от центра ИЛИ внутри bbox узла с отступом.
function nearNode(pt, nodes, r = NODE_FILTER_R, pad = NODE_BBOX_PAD) {
  const r2 = r * r
  for (const n of nodes) {
    const dx = pt.x - n.cx
    const dy = pt.y - n.cy
    if (dx * dx + dy * dy < r2) return true
    if (n.hw != null && Math.abs(dx) <= n.hw + pad && Math.abs(dy) <= n.hh + pad) return true
  }
  return false
}

// Число пересечений рёбер. Вход: edges — массив рёбер, каждое ребро — массив
// точек [{x,y}] (полигональная аппроксимация); nodes — центры/bbox узлов
// [{cx, cy, hw, hh}] для фильтра конвергенции. Выход:
//   crossCount        — число «честных» точек пересечения (не в узле);
//   edgePairsCrossed  — число пар рёбер с ≥1 честным пересечением;
//   nodeFiltered      — сколько точек отфильтровано как «в узле» (диагностика).
// Пересечения ребра с самим собой не считаются (только пары i<j).
function countCrossings(edges, nodes) {
  let crossCount = 0
  let edgePairsCrossed = 0
  let nodeFiltered = 0
  for (let i = 0; i < edges.length; i++) {
    const A = edges[i]
    if (!A || A.length < 2) continue
    for (let j = i + 1; j < edges.length; j++) {
      const B = edges[j]
      if (!B || B.length < 2) continue
      let pairHasHit = false
      for (let a = 0; a < A.length - 1; a++) {
        for (let b = 0; b < B.length - 1; b++) {
          const pt = segIntersect(A[a], A[a + 1], B[b], B[b + 1])
          if (!pt) continue
          if (nearNode(pt, nodes)) {
            nodeFiltered++
            continue
          }
          crossCount++
          pairHasHit = true
        }
      }
      if (pairHasHit) edgePairsCrossed++
    }
  }
  return { crossCount, edgePairsCrossed, nodeFiltered }
}
// --- Self-test: валидация счётчика до вывода baseline-чисел ------------------

const selfResults = []
function st(name, ok, detail) {
  selfResults.push({ name, pass: ok === true, detail })
  console.log(`[${ok === true ? 'PASS' : 'FAIL'}] selftest: ${name}${detail ? ' — ' + detail : ''}`)
}

function runSelfTest() {
  // 1. Две пересекающиеся прямые = 1 пара, 1 точка.
  const two = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 100, y: 0 }],
      [{ x: 50, y: -50 }, { x: 50, y: 50 }],
    ],
    [],
  )
  st('две пересекающиеся прямые = 1 точка / 1 пара', two.crossCount === 1 && two.edgePairsCrossed === 1, JSON.stringify(two))

  // 2. Две параллельные = 0.
  const par = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 100, y: 0 }],
      [{ x: 0, y: 10 }, { x: 100, y: 10 }],
    ],
    [],
  )
  st('две параллельные = 0', par.crossCount === 0 && par.edgePairsCrossed === 0, JSON.stringify(par))

  // 3. Три попарно пересекающиеся прямые в РАЗНЫХ точках:
  //    A: y=x, B: y=100-x (A×B в (50,50)); C: (10,130)→(90,-10) пересекает
  //    A в ≈(53.6,53.6) и B в ≈(63.3,36.7) — три разные точки = 3 пары.
  const three = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 100, y: 100 }], // A
      [{ x: 0, y: 100 }, { x: 100, y: 0 }], // B
      [{ x: 10, y: 130 }, { x: 90, y: -10 }], // C
    ],
    [],
  )
  st('три попарно пересекающиеся прямые = 3 точки / 3 пары', three.crossCount === 3 && three.edgePairsCrossed === 3, JSON.stringify(three))

  // 3b. Зигзаг пересекает горизонталь 3 раза (x=30, 50, 70) = 3 точки / 1 пара.
  const zigzag = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 100, y: 0 }],
      [{ x: 20, y: -30 }, { x: 40, y: 30 }, { x: 60, y: -30 }, { x: 80, y: 30 }],
    ],
    [],
  )
  st('зигзаг пересекает прямую 3 раза = 3 точки / 1 пара', zigzag.crossCount === 3 && zigzag.edgePairsCrossed === 1, JSON.stringify(zigzag))

  // 4. Фильтр «узла»: конвергенция рёбер в узле не считается.
  //    Два ребра сходятся в узел (50,50) — общая точка рядом с центром:
  const convNodes = [{ cx: 50, cy: 50, hw: 20, hh: 20 }]
  const conv = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 50, y: 50 }],
      [{ x: 100, y: 0 }, { x: 50, y: 50 }],
    ],
    convNodes,
  )
  st('пересечение в центре узла отфильтровано = 0', conv.crossCount === 0 && conv.edgePairsCrossed === 0, JSON.stringify(conv))

  // 4b. Тот же радиус, но точка пересечения ДАЛЕКО от узла — считается.
  const far = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 200, y: 100 }],
      [{ x: 0, y: 100 }, { x: 200, y: 0 }], // пересечение ≈ (100,50), узел в (0,0)
    ],
    [{ cx: 0, cy: 0, hw: 20, hh: 20 }],
  )
  st('пересечение вдали от узла = 1 (узел r=20 не мешает)', far.crossCount === 1 && far.edgePairsCrossed === 1, JSON.stringify(far))

  // 4c. Фильтр bbox (не радиуса!): точка пересечения ДАЛЕКО от центра узла
  //     (100 > r=40), но внутри bbox широкого узла + pad — отфильтровывается.
  const wideNodes = [{ cx: 0, cy: 0, hw: 150, hh: 30 }]
  const wide = countCrossings(
    [
      [{ x: -200, y: 0 }, { x: 200, y: 0 }],
      [{ x: 100, y: -100 }, { x: 100, y: 100 }], // пересечение (100,0)
    ],
    wideNodes,
  )
  st('точка в bbox широкого узла (далеко от центра) отфильтрована = 0', wide.crossCount === 0, JSON.stringify(wide))
  const wideRaw = countCrossings(
    [
      [{ x: -200, y: 0 }, { x: 200, y: 0 }],
      [{ x: 100, y: -100 }, { x: 100, y: 100 }],
    ],
    [],
  )
  st('та же точка без узла засчитана = 1', wideRaw.crossCount === 1, JSON.stringify(wideRaw))

  // 5. Ловушка конвергенции: рёбра из одного узла имеют ОБЩИЙ конец —
  //    математически точки в этом конце лежат на обоих отрезках (t=1/u=0),
  //    поэтому без фильтра они были бы посчитаны. С узлом в (50,50) — 0.
  const conv2 = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 50, y: 50 }],
      [{ x: 50, y: 50 }, { x: 100, y: 0 }],
    ],
    [{ cx: 50, cy: 50, hw: 15, hh: 15 }],
  )
  st('общий конец рёбер в узле отфильтрован = 0', conv2.crossCount === 0 && conv2.edgePairsCrossed === 0, JSON.stringify(conv2))

  // 5b. Контроль: тот же кейс БЕЗ узла в фильтре — общая точка конца
  //     засчитывается (доказывает, что фильтр действительно работает,
  //     а не геометрия молчит).
  const conv2raw = countCrossings(
    [
      [{ x: 0, y: 0 }, { x: 50, y: 50 }],
      [{ x: 50, y: 50 }, { x: 100, y: 0 }],
    ],
    [],
  )
  st('без узла общая точкаEnd засчитана (фильтр не «глохнет»)', conv2raw.crossCount === 1, JSON.stringify(conv2raw))

  // 6. diag: пустой вход.
  const empty = countCrossings([], [])
  st('пустой вход = 0', empty.crossCount === 0 && empty.edgePairsCrossed === 0, JSON.stringify(empty))
}
// --- Браузерный зонд: живой DOM графа «Родового» -----------------------------

// Сэмплирование пути ребра в user-space SVG (координаты `d` у mermaid
// flowchart-рёбер абсолютные в системе viewBox — проверено на живом DOM
// 20.12.2026; зонд ассертит отсутствие transform у предков пути).
// ВАЖНО: код сэмплирования живёт ВНУТРИ page.evaluate (браузерный контекст),
// замыкания на модульные функции там нет.

async function probe() {
  const pageErrors = []
  const mutations = []
  const elkRequests = []
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  try {
    const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
    const page = await ctx.newPage()
    page.on('pageerror', (e) => pageErrors.push(String(e)))
    page.on('request', (req) => {
      // read-only-контроль: зонд сам ничего не мутирует; любой same-origin
      // non-GET — подозрителен (ожидаем ноль).
      let origin = ''
      try { origin = new URL(req.url()).origin } catch { return }
      if (origin !== APP) return
      if (req.method() !== 'GET') mutations.push(`${req.method()} ${req.url()}`)
      if (/elk/i.test(req.url())) elkRequests.push(req.url())
    })

    // Вид «Граф» — до загрузки страницы (viewPrefs читает ft.view при mount).
    await page.addInitScript(() => {
      try { localStorage.setItem('ft.view', 'graph') } catch { /* приватный режим */ }
    })

    const t0 = Date.now()
    await page.goto(APP, { waitUntil: 'domcontentloaded' })
    // Ленивый elk-чанк ~1.5 MB: таймауты щедрые (90 с на каждый шаг).
    await page.waitForSelector('.mermaid-wrap .mermaid-viewport svg', { timeout: 90000 })
    await page.waitForFunction(
      () => {
        const svg = document.querySelector('.mermaid-wrap .mermaid-viewport svg')
        return !!svg && svg.querySelectorAll('.edgePaths path').length > 0
      },
      { timeout: 90000 },
    )
    const renderMs = Date.now() - t0
    // Печатная light-копия рендерится ПОСЛЕ main; даём запас на стабилизацию,
    // чтобы замер DOM не застал середину второго mermaid.render.
    await sleep(1500)

    const geom = await page.evaluate(
      ({ NODE_FILTER_R, NODE_BBOX_PAD, SAMPLE_MIN, SAMPLE_MAX }) => {
        // СТРОГО main-копия: .print-root (печатная light-копия) исключается —
        // иначе геометрия удвоится.
        const svg = document.querySelector('.mermaid-wrap .mermaid-viewport svg')
        if (!svg) return { error: 'main svg не найден' }
        const edgeEls = [...svg.querySelectorAll('.edgePaths path')]
        const nodeEls = [...svg.querySelectorAll('g.node')]
        // Ассерт: у предков пути нет transform (координаты `d` абсолютные).
        let ancestorTransform = false
        for (const p of edgeEls.slice(0, 3)) {
          let el = p.parentElement
          while (el && el !== svg) {
            if (el.getAttribute && el.getAttribute('transform')) ancestorTransform = true
            el = el.parentElement
          }
        }
        const nodes = nodeEls.map((el) => {
          const m = /translate\(\s*([-\d.eE]+)[ ,]+([-\d.eE]+)\s*\)/.exec(
            el.getAttribute('transform') || '',
          )
          const cx = m ? parseFloat(m[1]) : 0
          const cy = m ? parseFloat(m[2]) : 0
          // getBBox() у <g> — геометрия детей в локальной системе узла (без
          // его transform): полуоси относительно центра узла.
          let hw = null
          let hh = null
          try {
            const bb = el.getBBox()
            if (bb && bb.width > 0 && bb.height > 0) {
              hw = Math.max(Math.abs(bb.x), Math.abs(bb.x + bb.width))
              hh = Math.max(Math.abs(bb.y), Math.abs(bb.y + bb.height))
            }
          } catch { /* getBBox может кинуть на скрытых эл-тах */ }
          return { cx, cy, hw, hh }
        })
        const edges = []
        for (const p of edgeEls) {
          // Сэмплинг: ~20–40 точек на ребро (число сегментов ≈ len/8, зажим).
          const len = p.getTotalLength()
          if (!len || !isFinite(len)) continue
          const n = Math.min(SAMPLE_MAX, Math.max(SAMPLE_MIN, Math.round(len / 8)))
          const pts = []
          for (let i = 0; i <= n; i++) {
            const q = p.getPointAtLength((len * i) / n)
            pts.push({ x: q.x, y: q.y })
          }
          edges.push(pts)
        }
        // fit-масштаб: transform вьюпорта MermaidGraph (translate+scale).
        const vp = document.querySelector('.mermaid-viewport')
        const tm = /scale\(([-\d.eE]+)\)/.exec(vp ? vp.getAttribute('style') || '' : '')
        const fitScale = tm ? parseFloat(tm[1]) : null
        const vb = svg.viewBox && svg.viewBox.baseVal
        return {
          ancestorTransform,
          edgeCount: edgeEls.length,
          sampledEdges: edges.length,
          nodeCount: nodeEls.length,
          fitScale,
          width: vb ? Math.round(vb.width * 100) / 100 : null,
          height: vb ? Math.round(vb.height * 100) / 100 : null,
          edges,
          nodes,
        }
      },
      { SAMPLE_MIN, SAMPLE_MAX },
    )
    await ctx.close()
    return { renderMs, elkRequests, pageErrors, mutations, geom }
  } finally {
    await browser.close()
  }
}

// --- Основной прогон ---------------------------------------------------------

runSelfTest()
const stFail = selfResults.filter((r) => !r.pass)
if (stFail.length) {
  console.error(`SELFTEST FAILED: ${stFail.map((f) => f.name).join(', ')}`)
  process.exit(1)
}
console.log(`[PASS] selftest: ${selfResults.length}/${selfResults.length} — счётчик пересечений валидирован`)

if (process.argv.includes('--selftest')) process.exit(0)

const t0 = Date.now()
const { renderMs, elkRequests, pageErrors, mutations, geom } = await probe()
if (geom.error) {
  console.error(`FAIL: ${geom.error}`)
  process.exit(1)
}
if (geom.ancestorTransform) {
  console.error('FAIL: у предков путей рёбер есть transform — координаты не абсолютные, замер невалиден')
  process.exit(1)
}
const { crossCount, edgePairsCrossed, nodeFiltered } = countCrossings(geom.edges, geom.nodes)

const baseline = {
  elkChunkLoaded: elkRequests.length > 0,
  crossCount,
  edgePairsCrossed,
  edgeCount: geom.edgeCount,
  nodeCount: geom.nodeCount,
  fitScale: geom.fitScale,
  width: geom.width,
  height: geom.height,
  renderMs,
}

// Диагностика — в stderr, чтобы stdout остался чистым baseline-JSON.
console.error(
  `diag: elk-чанк=${elkRequests.join(', ') || 'НЕ ЗАГРУЖЕН'}; ` +
    `сэмплировано рёбер=${geom.sampledEdges}/${geom.edgeCount}; ` +
    `отфильтровано точек-в-узле=${nodeFiltered}; ` +
    `pageerror=${pageErrors.length}; same-origin non-GET=${mutations.length}; ` +
    `wall=${Date.now() - t0}ms`,
)
if (pageErrors.length) console.error('pageerrors: ' + pageErrors.join(' | '))
if (mutations.length) {
  console.error('ПОДОЗРИТЕЛЬНЫЕ МУТАЦИИ (зонд read-only!): ' + mutations.join(' | '))
  process.exit(1)
}
if (!baseline.elkChunkLoaded) {
  console.error('FAIL: elk-чанк не запрошен — раскладка не ELK, baseline недостоверен')
  process.exit(1)
}
if (mutations.length || pageErrors.length) process.exit(1)

console.log(JSON.stringify(baseline))

