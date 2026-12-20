// toolbar_align_qa.mjs — фрейм-приёмка волны «align»: вертикальное центрирование
// элементов граф-тулбара и топбара (правка frontend-react/src/styles/app.css:
// .mermaid-toolbar получил align-items: center; padding: 0 10px;, .topbar-left —
// align-items: center вместо baseline). Требование пользователя 20.12: элементы
// тулбара графа вертикально по центру полосы, отступ справа 10px от края экрана;
// поиск и кнопки «Печать»/«SVG» — то же; топбар — элементы по вертикальному центру.
//
// Проверки (каждая = запись в report.json + скриншот в %TEMP%\opencode\ft_align_qa\):
//   ДЕСКТОП 1600×1000:
//     A1  геометрия .mermaid-toolbar: все дети (.mermaid-search, кнопки,
//         .mermaid-zoom-pct) имеют один вертикальный центр (разброс cy ≤ 1px);
//         высота кнопки ≤ высоты полосы
//     A2  правый край: max(x+w) среди детей == innerWidth − 10 (±1px)
//     A3  левый край: .mermaid-search x == 10 (±1px)
//     A4  топбар: cy .topbar-left и cy .topbar-right == cy .topbar (±2px)
//   МОБИЛЬНЫЙ 390×844:
//     M1  те же A1–A3 внутри каждой строки flex-wrap (тулбар переносится на
//         строки — центрирование внутри строки обязательно; правый край
//         последней позиции каждой строки == innerWidth − 10 ±1; строки 2+
//         прибиты вправо — justify-content: flex-end)
//     M2  топбар мобильный: cy групп == cy топбара ±2px
//   РЕГРЕССИИ:
//     R1  .mermaid-wrap svg существует; «Вписать» не ломает layout: нижний край
//         тулбара ≤ y верхнего края .mermaid-wrap (до и после клика)
//     R2  экран «Данные» (дефолт) и карточка: клик по строке в ленте → лента
//         видна; TreeSwitcher (topbar-left) открывается/закрывается; свитчер
//         views работает; клик по узлу графа → .drawer.open виден
//     R3  pageerror == 0; мутаций same-origin (:8770 не-GET) == 0 (внешняя
//         телеметрия — не our origin — не считается)
//
// Запуск: node tests/qa/toolbar_align_qa.mjs   (приложение на :8770, dist собран)
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge).

import { chromium } from './node_modules/playwright/index.mjs'
import fs from 'node:fs'
import path from 'node:path'

const APP = process.env.FT_BASE || 'http://localhost:8770'
const OUT = 'C:\\Users\\JAM\\AppData\\Local\\Temp\\opencode\\ft_align_qa'
fs.mkdirSync(OUT, { recursive: true })

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// --- состояние отчёта ------------------------------------------------------
const results = []
const artifacts = []
let phase = 'bootstrap'

function rec(id, name, ok, detail, shot) {
  results.push({ id, name, phase, pass: ok === true, detail: detail || '', screenshot: shot || null })
  console.log(`[${ok === true ? 'PASS' : 'FAIL'}] ${id} ${name}${detail ? ' — ' + detail : ''}`)
}

async function shot(page, name, clip) {
  const file = path.join(OUT, name)
  try {
    await page.screenshot({ path: file, ...(clip ? { clip } : {}) })
  } catch { /* скриншот — не причина FAIL */ }
  artifacts.push(name)
  return name
}

// --- слушатели: мутации same-origin, pageerror ------------------------------
const mutations = []   // same-origin non-GET (данные не трогаем)
const extNoise = []    // внешние запросы (расширения/телеметрия) — не FAIL
const pageErrors = []

function classifyReq(req) {
  let origin = ''
  try { origin = new URL(req.url()).origin } catch { return }
  if (origin !== APP) { extNoise.push(req.url()); return }
  if (req.method() !== 'GET') mutations.push({ method: req.method(), url: req.url() })
}

// --- замер геометрии тулбара ------------------------------------------------
// kids: все element-дети .mermaid-toolbar (включая spacer — layout-элемент).
const toolbarGeom = (page) => page.evaluate(() => {
  const tb = document.querySelector('.mermaid-toolbar')
  if (!tb) return null
  const t = tb.getBoundingClientRect()
  const wrap = document.querySelector('.mermaid-wrap')?.getBoundingClientRect()
  const kids = [...tb.children].map((el) => {
    const r = el.getBoundingClientRect()
    return {
      cls: (el.className && el.className.toString().trim()) || el.tagName.toLowerCase(),
      txt: (el.textContent || '').trim().slice(0, 24),
      x: +r.x.toFixed(2), y: +r.y.toFixed(2),
      w: +r.width.toFixed(2), h: +r.height.toFixed(2),
      right: +(r.x + r.width).toFixed(2),
      cy: +(r.y + r.height / 2).toFixed(2),
    }
  })
  return {
    innerWidth: window.innerWidth,
    toolbar: { x: +t.x.toFixed(2), y: +t.y.toFixed(2), w: +t.width.toFixed(2), h: +t.height.toFixed(2), bottom: +(t.y + t.height).toFixed(2) },
    wrapTop: wrap ? +wrap.y.toFixed(2) : null,
    kids,
  }
})

// Группировка детей тулбара в строки flex-wrap по вертикальному перекрытию.
function rowsOf(kids) {
  const sorted = [...kids].sort((a, b) => a.y - b.y || a.x - b.x)
  const rows = []
  let cur = null
  for (const k of sorted) {
    if (!cur || k.y >= cur.bottom - 0.5) {
      cur = { top: k.y, bottom: k.y + k.h, kids: [] }
      rows.push(cur)
    }
    cur.bottom = Math.max(cur.bottom, k.y + k.h)
    cur.kids.push(k)
  }
  // Порядок детей внутри строки — по cy, затем x (иначе низкоразмерные элементы
  // с другим y, напр. .mermaid-zoom-pct, выпадают из визуального порядка в отчёте).
  for (const row of rows) row.kids.sort((a, b) => a.cy - b.cy || a.x - b.x)
  return rows
}

const topbarGeom = (page) => page.evaluate(() => {
  const g = (sel) => {
    const el = document.querySelector(sel)
    if (!el) return null
    const r = el.getBoundingClientRect()
    return { y: +r.y.toFixed(2), h: +r.height.toFixed(2), cy: +(r.y + r.height / 2).toFixed(2) }
  }
  return { topbar: g('.topbar'), left: g('.topbar-left'), right: g('.topbar-right') }
})

const f1 = (n) => (typeof n === 'number' ? n.toFixed(1) : String(n))

// A1-аналог для набора детей (строки): разброс cy ≤ 1px + высота ≤ высота полосы.
function rowCentering(row, toolbarH) {
  const cys = row.kids.map((k) => k.cy)
  const spread = Math.max(...cys) - Math.min(...cys)
  const maxH = Math.max(...row.kids.filter((k) => k.h > 0).map((k) => k.h), 0)
  return { spread, maxH, ok: spread <= 1 && maxH <= toolbarH + 0.5 }
}

async function waitGraph(page) {
  // Дефолтный экран — «Данные» (App.tsx); переключаемся на «Граф».
  await page.waitForSelector('.topbar', { timeout: 30000 })
  await page.locator('.view-toggle-btn', { hasText: /^Граф$/ }).first().click()
  await page.waitForSelector('.mermaid-toolbar', { timeout: 30000 })
  await page.waitForSelector('.mermaid-wrap svg', { timeout: 30000 })
  await sleep(600)
}

// --- A1–A4: десктоп ----------------------------------------------------------
async function desktopAlignChecks(page) {
  const g = await toolbarGeom(page)
  if (!g) { rec('A1', 'A1: тулбар измерен', false, '.mermaid-toolbar не найден'); return }
  const rows = rowsOf(g.kids)
  const want = g.innerWidth - 10

  // A1: один ряд (десктоп не переносится), cy совпадают, высота кнопки ≤ полосы
  const r1 = rows.length === 1 ? rowCentering(rows[0], g.toolbar.h) : null
  rec('A1', 'A1: десктоп — cy всех детей тулбара совпадают (≤1px), высота кнопки ≤ высоты полосы',
    r1 !== null && r1.ok,
    `строк=${rows.length} (ожидалась 1), разброс cy=${r1 ? f1(r1.spread) + 'px' : '—'}, maxH=${r1 ? f1(r1.maxH) : '—'} ≤ toolbarH=${f1(g.toolbar.h)}`,
    await shot(page, 'A1_desktop_toolbar.png', { x: 0, y: Math.max(0, Math.round(g.toolbar.y) - 2), width: g.innerWidth, height: Math.round(g.toolbar.h) + 4 }))

  // A2: правый край (max x+w среди детей) == innerWidth − 10
  const maxRight = Math.max(...g.kids.map((k) => k.right))
  const lastKid = g.kids.reduce((a, b) => (b.right > a.right ? b : a), g.kids[0])
  rec('A2', 'A2: десктоп — правый край тулбара == innerWidth − 10 (±1px)',
    Math.abs(maxRight - want) <= 1,
    `right=${f1(maxRight)} (последний: «${lastKid.txt || lastKid.cls}»), ожидалось ${want} (innerWidth=${g.innerWidth})`,
    await shot(page, 'A2_desktop_right_edge.png', { x: Math.max(0, g.innerWidth - 340), y: Math.max(0, Math.round(g.toolbar.y) - 2), width: 340, height: Math.round(g.toolbar.h) + 4 }))

  // A3: левый край .mermaid-search == 10
  const search = g.kids.find((k) => k.cls === 'mermaid-search')
  rec('A3', 'A3: десктоп — .mermaid-search x == 10 (±1px)',
    !!search && Math.abs(search.x - 10) <= 1,
    search ? `search.x=${f1(search.x)}` : 'search не найден среди детей',
    await shot(page, 'A3_desktop_left_edge.png', { x: 0, y: Math.max(0, Math.round(g.toolbar.y) - 2), width: 340, height: Math.round(g.toolbar.h) + 4 }))

  // A4: топбар — cy групп == cy топбара (±2px)
  const tb = await topbarGeom(page)
  const dL = tb && tb.topbar && tb.left ? Math.abs(tb.left.cy - tb.topbar.cy) : NaN
  const dR = tb && tb.topbar && tb.right ? Math.abs(tb.right.cy - tb.topbar.cy) : NaN
  rec('A4', 'A4: десктоп — cy .topbar-left/.topbar-right == cy .topbar (±2px)',
    Number.isFinite(dL) && Number.isFinite(dR) && dL <= 2 && dR <= 2,
    tb ? `topbar cy=${f1(tb.topbar.cy)}, left cy=${f1(tb.left.cy)} (Δ=${f1(dL)}), right cy=${f1(tb.right.cy)} (Δ=${f1(dR)})` : 'топбар не найден',
    await shot(page, 'A4_desktop_topbar.png', { x: 0, y: 0, width: g.innerWidth, height: Math.round(tb?.topbar?.h ?? 52) + 2 }))
}

// --- M1–M2: мобильный --------------------------------------------------------
async function mobileAlignChecks(page) {
  const g = await toolbarGeom(page)
  if (!g) { rec('M1', 'M1: тулбар измерен', false, '.mermaid-toolbar не найден'); return }
  const rows = rowsOf(g.kids)
  const want = g.innerWidth - 10

  // M1a: центрирование внутри каждой строки (cy ≤ 1px) + высота ≤ полосы
  const perRow = rows.map((row, i) => {
    const c = rowCentering(row, g.toolbar.h)
    const names = row.kids.map((k) => k.txt || k.cls.split(' ')[0]).join(', ')
    return `строка${i + 1}: cy-разброс=${f1(c.spread)}px [${names}]`
  })
  rec('M1a', 'M1: мобильный — cy совпадают внутри каждой строки flex-wrap (≤1px), высота ≤ полосы',
    rows.every((row) => rowCentering(row, g.toolbar.h).ok),
    `строк=${rows.length}, toolbarH=${f1(g.toolbar.h)}; ` + perRow.join('; '),
    await shot(page, 'M1_mobile_full.png'))

  // M1b: правый край каждой строки == innerWidth − 10 (±1px)
  const edges = rows.map((row, i) => {
    const maxRight = Math.max(...row.kids.map((k) => k.right))
    return { i, maxRight, ok: Math.abs(maxRight - want) <= 1 }
  })
  rec('M1b', 'M1: мобильный — правый край каждой строки == innerWidth − 10 (±1px)',
    edges.every((e) => e.ok),
    `ожидалось ${want} (innerWidth=${g.innerWidth}); ` + edges.map((e) => `строка${e.i + 1}: ${f1(e.maxRight)}`).join('; '),
    await shot(page, 'M1_mobile_row_edges.png', { x: 0, y: Math.max(0, Math.round(rows[0].top) - 4), width: g.innerWidth, height: Math.round(rows[rows.length - 1].bottom - rows[0].top) + 8 }))

  // M1c: строки 2+ прибиты вправо (justify-content: flex-end): при неполной
  // строке её левый край НЕ при 10 (содержимое сдвинуто вправо)
  const packed = rows.slice(1).map((row, idx) => {
    const first = row.kids.reduce((a, b) => (b.x < a.x ? b : a), row.kids[0])
    const last = row.kids.reduce((a, b) => (b.right > a.right ? b : a), row.kids[0])
    const rowW = last.right - first.x
    const contentW = g.innerWidth - 20 // padding 0 10px
    // flex-end: first.x == (innerWidth − 10) − rowW; если строка во всю ширину —
    // левый/правый край совпадают, проверка вырождается в M1b.
    const rightAligned = Math.abs(first.x - (want - rowW)) <= 1
    return { idx: idx + 2, firstX: first.x, rowW, rightAligned, notFull: rowW < contentW - 0.5 }
  })
  rec('M1c', 'M1: мобильный — строки 2+ justify-content: flex-end (правая упаковка)',
    packed.every((p) => p.rightAligned && (!p.notFull || p.firstX > 10.5)),
    packed.map((p) => `строка${p.idx}: firstX=${f1(p.firstX)}, ширина=${f1(p.rowW)}, rightAligned=${p.rightAligned}`).join('; ') || 'нет строк 2+',
    null)

  // M1d: левый край .mermaid-search == 10 (как A3)
  const search = g.kids.find((k) => k.cls === 'mermaid-search')
  rec('M1d', 'M1: мобильный — .mermaid-search x == 10 (±1px)',
    !!search && Math.abs(search.x - 10) <= 1,
    search ? `search.x=${f1(search.x)}` : 'search не найден',
    null)

  // M2: топбар мобильный — cy групп == cy топбара (±2px)
  const tb = await topbarGeom(page)
  const dL = tb && tb.topbar && tb.left ? Math.abs(tb.left.cy - tb.topbar.cy) : NaN
  const dR = tb && tb.topbar && tb.right ? Math.abs(tb.right.cy - tb.topbar.cy) : NaN
  rec('M2', 'M2: мобильный — cy .topbar-left/.topbar-right == cy .topbar (±2px)',
    Number.isFinite(dL) && Number.isFinite(dR) && dL <= 2 && dR <= 2,
    tb ? `topbar cy=${f1(tb.topbar.cy)}, left cy=${f1(tb.left.cy)} (Δ=${f1(dL)}), right cy=${f1(tb.right.cy)} (Δ=${f1(dR)})` : 'топбар не найден',
    await shot(page, 'M2_mobile_topbar.png', { x: 0, y: 0, width: g.innerWidth, height: Math.round(tb?.topbar?.h ?? 49) + 2 }))
}

// --- R1: тулбар не перекрывает граф; «Вписать» не ломает layout --------------
async function fitLayoutCheck(page, tag, shotName) {
  const before = await toolbarGeom(page)
  const svgOk0 = await page.locator('.mermaid-wrap svg').count()
  const gapOk0 = before && before.wrapTop !== null ? before.toolbar.bottom <= before.wrapTop + 0.5 : false
  await page.locator('.mermaid-toolbar button', { hasText: /^Вписать$/ }).first().click()
  await sleep(900)
  const after = await toolbarGeom(page)
  const svgOk1 = await page.locator('.mermaid-wrap svg').count()
  const gapOk1 = after && after.wrapTop !== null ? after.toolbar.bottom <= after.wrapTop + 0.5 : false
  rec(`${tag}-R1`, `${tag}: svg рендерится; тулбар не перекрывает граф; «Вписать» не ломает layout`,
    svgOk0 > 0 && gapOk0 && svgOk1 > 0 && gapOk1,
    `svg до/после=${svgOk0}/${svgOk1}; toolbar.bottom=${before ? f1(before.toolbar.bottom) : '—'} ≤ wrap.top=${before ? f1(before.wrapTop) : '—'} до; после: ${after ? f1(after.toolbar.bottom) : '—'} ≤ ${after ? f1(after.wrapTop) : '—'}`,
    await shot(page, shotName))
}

// --- R2: «Данные» + лента + TreeSwitcher + drawer ----------------------------
async function dataAndDrawerCheck(page) {
  // 1) Дефолтный экран «Данные» — переключаемся обратно и проверяем ленту.
  await page.locator('.view-toggle-btn', { hasText: /^Данные$/ }).first().click()
  await page.waitForSelector('.data-screen', { timeout: 15000 })
  const rowCount = await page.locator('.person-row').count()
  rec('R2-data', 'R2: экран «Данные» открывается (дефолт), строки списка видны',
    rowCount > 0, `person-row=${rowCount}`, null)

  // 2) Клик по строке в ленте → карточка персоны видна.
  if (rowCount > 0) {
    await page.locator('.person-row').first().click()
    await sleep(500)
    const feed = await page.evaluate(() => {
      const vis = (el) => !!el && el.getBoundingClientRect().width > 0
      return {
        feedVisible: vis(document.querySelector('.data-feed')),
        feedHeader: vis(document.querySelector('.feed-header')),
        feedName: document.querySelector('.feed-name')?.textContent?.trim() || null,
        rowActive: !!document.querySelector('.person-row--active'),
      }
    })
    rec('R2-feed', 'R2: клик по строке в ленте → карточка видна (feed-header, строка активна)',
      feed.feedVisible && feed.feedHeader && feed.rowActive && !!feed.feedName,
      `feed=${feed.feedVisible}, header=${feed.feedHeader}, active=${feed.rowActive}, имя=${feed.feedName || '—'}`,
      await shot(page, 'R2_desktop_data_feed.png'))
  } else {
    rec('R2-feed', 'R2: клик по строке в ленте → карточка видна', false, 'нет строк в списке', null)
  }

  // 3) TreeSwitcher в topbar-left: открывается по клику, закрывается по Escape
  //    (проверка, что align-items: center не сломал свитчер).
  await page.locator('.tree-switcher-trigger').first().click()
  await sleep(300)
  const menuOpen = await page.evaluate(() => {
    const m = document.querySelector('.tree-switcher-menu')
    return !!m && m.getBoundingClientRect().width > 0
  })
  await page.keyboard.press('Escape')
  await sleep(300)
  const menuClosed = await page.evaluate(() => !document.querySelector('.tree-switcher-menu'))
  rec('R2-switcher', 'R2: TreeSwitcher (topbar-left) открывается/закрывается — свитчер не сломан',
    menuOpen && menuClosed, `открылся=${menuOpen}, закрылся по Escape=${menuClosed}`, null)

  // 4) Свитчер views работает; клик по узлу графа → drawer виден.
  await waitGraph(page)
  const nodeClicked = await page.evaluate(() => {
    const n = document.querySelector('.mermaid-wrap svg .node')
    if (!n) return false
    n.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    return true
  })
  await sleep(700)
  const drawer = await page.evaluate(() => {
    const d = document.querySelector('.drawer.open')
    return { open: !!d, visible: !!d && d.getBoundingClientRect().width > 0, title: document.querySelector('.drawer-title')?.textContent?.trim() || null }
  })
  rec('R2-drawer', 'R2: клик по узлу графа → drawer виден (.drawer.open)',
    nodeClicked && drawer.open && drawer.visible,
    `узел найден=${nodeClicked}, open=${drawer.open}, visible=${drawer.visible}, заголовок=${drawer.title || '—'}`,
    await shot(page, 'R2_desktop_drawer.png'))
  await page.keyboard.press('Escape')
  await sleep(400)
  const drawerClosed = await page.evaluate(() => !document.querySelector('.drawer.open'))
  rec('R2-drawer-close', 'R2: Escape закрывает drawer', drawerClosed, `закрылся=${drawerClosed}`, null)
}

// ---------------------------------------------------------------------------
async function main() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })

  // === ДЕСКТОП 1600×1000 =====================================================
  phase = 'desktop align (A1–A4)'
  const ctxD = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const d = await ctxD.newPage()
  d.on('request', classifyReq)
  d.on('pageerror', (e) => pageErrors.push(String(e)))
  await d.goto(APP, { waitUntil: 'domcontentloaded' })
  // дефолтный экран — «Данные»: переключаемся на «Граф» для проверок тулбара
  await waitGraph(d)
  await desktopAlignChecks(d)

  phase = 'desktop regressions (R1–R2)'
  await fitLayoutCheck(d, 'desktop', 'R1_desktop_fit.png')
  await dataAndDrawerCheck(d)
  await ctxD.close()

  // === МОБИЛЬНЫЙ 390×844 =====================================================
  phase = 'mobile align (M1–M2)'
  const ctxM = await browser.newContext({ viewport: { width: 390, height: 844 } })
  const m = await ctxM.newPage()
  m.on('request', classifyReq)
  m.on('pageerror', (e) => pageErrors.push(String(e)))
  await m.goto(APP, { waitUntil: 'domcontentloaded' })
  await waitGraph(m)
  await mobileAlignChecks(m)

  phase = 'mobile regressions (R1)'
  await fitLayoutCheck(m, 'mobile', 'R1_mobile_fit.png')
  await shot(m, 'R3_final_state.png')
  await ctxM.close()

  // === R3: общее =============================================================
  phase = 'common (R3)'
  rec('R3-pageerror', 'R3: pageerror == 0', pageErrors.length === 0,
    pageErrors.length ? pageErrors.join(' | ') : 'чисто', null)
  rec('R3-mutations', 'R3: мутаций same-origin (:8770 не-GET) == 0', mutations.length === 0,
    mutations.length ? mutations.map((x) => `${x.method} ${x.url}`).join(' | ') : `чисто (внешних запросов: ${extNoise.length} — не учитываются)`, null)

  await browser.close()

  // --- отчёт -------------------------------------------------------------------
  const pass = results.filter((r) => r.pass).length
  const fail = results.filter((r) => !r.pass).length
  const report = {
    meta: {
      trigger: 'волна «align» — приёмка выравнивания тулбара графа и топбара (FamilyTree)',
      fix: 'app.css: .mermaid-toolbar { align-items: center; padding: 0 10px; }, .topbar-left { align-items: center } (вместо baseline)',
      date: new Date().toISOString(),
      app: APP,
      viewports: [{ w: 1600, h: 1000 }, { w: 390, h: 844 }],
      mutations: mutations.length,
      externalNoise: extNoise.length,
      pageErrors: pageErrors.length,
    },
    summary: { total: results.length, pass, fail, overall: fail === 0 ? 'PASS' : 'FAIL' },
    results,
    artifacts: artifacts.map((a) => path.join(OUT, a)),
  }
  fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(report, null, 2), 'utf8')
  console.log(`\n=== ИТОГ: ${pass}/${results.length} PASS, ${fail} FAIL → ${report.summary.overall} ===`)
  for (const r of results.filter((x) => !x.pass)) console.log(' NOT PASS:', r.id, '::', r.name, '—', r.detail)
  console.log(`report: ${path.join(OUT, 'report.json')}`)
  process.exit(fail === 0 ? 0 : 1)
}

main().catch((err) => {
  console.error('FATAL:', err)
  const partial = {
    meta: { trigger: 'волна «align» — приёмка выравнивания', date: new Date().toISOString(), app: APP, fatal: String(err).slice(0, 500) },
    summary: { total: results.length, pass: results.filter((r) => r.pass).length, fail: results.filter((r) => !r.pass).length + 1, overall: 'FAIL' },
    results: [...results, { id: 'FATAL', name: 'фатальная ошибка сценария', phase, pass: false, detail: String(err).slice(0, 500), screenshot: null }],
    artifacts: artifacts.map((a) => path.join(OUT, a)),
  }
  try { fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(partial, null, 2), 'utf8') } catch { /* ignore */ }
  process.exit(1)
})