// d2_layout_qa.mjs — постоянная qa-регрессия D2 (волна 2): headless-замеры
// геометрии раскладки «граф + боковая колонка карточки». СКРИНШОТЫ НЕ ДЕЛАЕТ
// (скриншоты — отдельная зона приёмки) — только getBoundingClientRect/getComputedStyle +
// pageerror/mutations-слушатели.
//
// Сценарии:
//   ДЕСКТОП 1600×1000:
//     D0  структура: .graph-layout(flex) > .graph-main(tулбар+wrap) + .drawer
//         (колонковый режим: position relative, закрыт width 0, не сужает граф)
//     D2  клик по узлу → drawer открылся ПРАВОЙ КОЛОНКОЙ: width 370(+1 border),
//         прижат к правому краю, stretch по высоте; rect .mermaid-wrap и .drawer
//         НЕ пересекаются; тулбар не накрыт; граф сжат на ширину колонки
//     D3  pan/zoom (прыжок поиска + зум) сохранены при открытии/закрытии drawer;
//         svg не перерисовывался (маркер жив), loading не появлялся
//     D4  «Вписать» при открытом drawer вписывает граф в СУЖЕННУЮ колонку
//   МОБИЛЬНЫЙ 390×844:
//     M1  drawer = full-screen sheet (fixed, inset 0, 390×844); граф под ним на
//         всю ширину; колонковый режим НЕ включается
//   ОБЩЕЕ: pageerror=0; 0 same-origin мутаций (данные не трогаем).
//
// Запуск: node C:\Users\JAM\AppData\Local\Temp\opencode\d2_geometry_qa.mjs
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge),
// приложение на :8770 (dist собран).

import { chromium } from 'file:///D:/AI_PetProjects/FamilyTree/frontend-react/tests/qa/node_modules/playwright/index.mjs'

const APP = process.env.FT_BASE || 'http://localhost:8770'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

const results = []
const pageErrors = []
const mutations = []
let phase = 'bootstrap'

function rec(id, name, ok, detail) {
  results.push({ id, name, phase, pass: ok === true, detail })
  console.log(`[${ok === true ? 'PASS' : 'FAIL'}] ${id} ${name}${detail ? ' — ' + detail : ''}`)
}
const approx = (a, b, tol) => Math.abs(a - b) <= tol

async function makePage(browser, viewport) {
  const ctx = await browser.newContext({ viewport })
  const page = await ctx.newPage()
  page.on('pageerror', (e) => pageErrors.push(`${phase}: ${e}`))
  page.on('request', (req) => {
    let origin = ''
    try { origin = new URL(req.url()).origin } catch { return }
    if (origin !== APP) return
    if (req.method() !== 'GET') mutations.push(`${phase}: ${req.method()} ${req.url()}`)
  })
  return { ctx, page }
}

async function gotoGraph(page) {
  await page.goto(APP, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[role="tab"]', { timeout: 20000 })
  await page.locator('[role="tab"]', { hasText: 'Граф' }).first().click()
  await page.waitForSelector('.mermaid-wrap svg', { timeout: 30000 })
  await page.waitForSelector('.mermaid-loading', { state: 'detached', timeout: 30000 })
  await sleep(400) // fitView после рендера применил transform
}

const viewportTransform = (page) =>
  page.evaluate(() => getComputedStyle(document.querySelector('.mermaid-viewport')).transform)

const rects = (page, sels) =>
  page.evaluate((ss) => {
    const out = {}
    for (const s of ss) {
      const el = document.querySelector(s)
      if (!el) { out[s] = null; continue }
      const r = el.getBoundingClientRect()
      const cs = getComputedStyle(el)
      out[s] = { x: r.x, y: r.y, w: r.width, h: r.height, right: r.right, bottom: r.bottom, position: cs.position }
    }
    return out
  }, sels)

async function openDrawerByNode(page) {
  await page.evaluate(() => {
    const n = document.querySelector('.mermaid-wrap svg [data-ft-person]')
    if (!n) throw new Error('no person node')
    n.dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
  await sleep(550) // transition width 280ms + запас
}

async function closeDrawer(page) {
  await page.locator('.drawer .icon-btn[aria-label="Закрыть карточку"]').click()
  await sleep(550)
}

async function graphContentRect(page) {
  return page.evaluate(() => {
    const svg = document.querySelector('.mermaid-wrap svg')
    if (!svg) return null
    const els = [...svg.querySelectorAll('[data-ft-person], [data-ft-union], .flowchart-link')]
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity
    for (const el of els) {
      const r = el.getBoundingClientRect()
      if (r.width === 0 && r.height === 0) continue
      x1 = Math.min(x1, r.left); y1 = Math.min(y1, r.top)
      x2 = Math.max(x2, r.right); y2 = Math.max(y2, r.bottom)
    }
    return { x1, y1, x2, y2 }
  })
}

const browser = await chromium.launch({ headless: true, channel: 'msedge' })
try {
  // ---------- Десктоп 1600×1000 ----------
  phase = 'desktop'
  {
    const { ctx, page } = await makePage(browser, { width: 1600, height: 1000 })
    await gotoGraph(page)

    // D0: структура раскладки
    const struct = await page.evaluate(() => {
      const gl = document.querySelector('.app > .graph-layout')
      const gm = gl && gl.querySelector(':scope > .graph-main')
      const dr = gl && gl.querySelector(':scope > .drawer')
      return {
        hasLayout: !!gl,
        layoutDisplay: gl ? getComputedStyle(gl).display : '',
        mainChild0: gm && gm.children[0] ? gm.children[0].className.split(' ')[0] : '',
        mainChild1: gm && gm.children[1] ? gm.children[1].className.split(' ')[0] : '',
        mainDirect: !!(gl && gl.querySelector(':scope > .graph-main')),
        drawerCount: document.querySelectorAll('.drawer').length,
      }
    })
    rec('D0a', 'graph-layout существует и является flex', struct.hasLayout && struct.layoutDisplay === 'flex', `display=${struct.layoutDisplay}`)
    rec('D0b', '.graph-main: первыми детьми тулбар и wrap', struct.mainChild0 === 'mermaid-toolbar' && struct.mainChild1 === 'mermaid-wrap', `${struct.mainChild0}/${struct.mainChild1}`)
    // PersonDrawer до первого открытия не монтируется (shown = person ?? lastPerson,
    // if (!shown) return null) — существующее поведение, на layout не влияет.
    rec('D0c', 'PersonDrawer до первого открытия не смонтирован (существующее поведение)', struct.drawerCount === 0, `count=${struct.drawerCount}`)
    rec('D0d', '.graph-main — прямой ребёнок graph-layout', struct.mainDirect === true, `direct=${struct.mainDirect}`)

    const before = await rects(page, ['.mermaid-wrap', '.graph-layout'])
    rec('D0e', 'закрытый drawer не сужает граф (wrap = вся ширина layout)',
      approx(before['.mermaid-wrap'].w, before['.graph-layout'].w, 1),
      `wrap=${before['.mermaid-wrap'].w.toFixed(1)} layout=${before['.graph-layout'].w.toFixed(1)}`)

    // Произвольный pan/zoom: прыжок из поиска (centerOnNode) + зум «+»
    await page.fill('.mermaid-search-input', 'Марфа')
    await page.keyboard.press('Enter')
    await sleep(250)
    await page.locator('.mermaid-toolbar button[aria-label="Увеличить"]').click()
    await sleep(250)
    const T1 = await viewportTransform(page)
    // Маркер svg: ре-рендер (replaceChildren) стёр бы его
    await page.evaluate(() => { document.querySelector('.mermaid-wrap svg').setAttribute('data-d2-marker', '1') })

    // D2: клик по узлу → drawer открылся как правая колонка
    await openDrawerByNode(page)
    const drawerOpen = await page.locator('.drawer.open').count()
    rec('D2a', 'клик по узлу → drawer открылся', drawerOpen === 1, `count=${drawerOpen}`)
    const after = await rects(page, ['.mermaid-wrap', '.mermaid-toolbar', '.drawer', '.graph-layout'])
    const d = after['.drawer']
    const w = after['.mermaid-wrap']
    const tb = after['.mermaid-toolbar']
    const gl = after['.graph-layout']
    rec('D2b', 'drawer = колонка: position relative, width 370+1px border', d.position === 'relative' && approx(d.w, 371, 1), `pos=${d.position} w=${d.w.toFixed(1)}`)
    rec('D2c', 'колонка прижата к правому краю вьюпорта', approx(d.right, 1600, 1), `right=${d.right.toFixed(1)}`)
    rec('D2d', 'колонка stretch на всю высоту graph-layout', approx(d.h, gl.h, 2) && approx(d.y, gl.y, 2), `drawer.h=${d.h.toFixed(1)} layout.h=${gl.h.toFixed(1)}`)
    rec('D2e', 'rect .mermaid-wrap и .drawer НЕ пересекаются', w.right <= d.x + 0.5, `wrap.right=${w.right.toFixed(1)} drawer.left=${d.x.toFixed(1)}`)
    rec('D2f', 'тулбар графа не накрыт drawer', tb.right <= d.x + 0.5, `toolbar.right=${tb.right.toFixed(1)} drawer.left=${d.x.toFixed(1)}`)
    rec('D2g', 'граф сжат на ширину колонки (wrap = layout − 371)', approx(w.w, gl.w - 371, 2), `wrap=${w.w.toFixed(1)} layout-371=${(gl.w - 371).toFixed(1)}`)

    // D3: pan/zoom сохранены; граф не перерисовывался
    const T2 = await viewportTransform(page)
    const marker = await page.evaluate(() => !!document.querySelector('.mermaid-wrap svg[data-d2-marker="1"]'))
    const loading = await page.locator('.mermaid-loading').count()
    rec('D3a', 'transform .mermaid-viewport сохранён после открытия drawer', T2 === T1, T2 === T1 ? 'identical' : `${T1} → ${T2}`)
    rec('D3b', 'графа не перерисовывался (svg не чистился, маркер жив)', marker === true, `marker=${marker}`)
    rec('D3c', 'loading не появлялся', loading === 0, `count=${loading}`)

    await closeDrawer(page)
    const T3 = await viewportTransform(page)
    const afterClose = await rects(page, ['.mermaid-wrap', '.drawer'])
    rec('D3d', 'transform сохранён после закрытия drawer', T3 === T1, T3 === T1 ? 'identical' : `${T1} → ${T3}`)
    rec('D3e', 'после закрытия граф снова полной ширины', approx(afterClose['.mermaid-wrap'].w, before['.mermaid-wrap'].w, 1), `w=${afterClose['.mermaid-wrap'].w.toFixed(1)}`)
    rec('D3f', 'drawer снова закрыт: width 0, position relative (колонка)', approx(afterClose['.drawer'].w, 0, 0.5) && afterClose['.drawer'].position === 'relative', `w=${afterClose['.drawer'].w.toFixed(1)} pos=${afterClose['.drawer'].position}`)

    // D4: «Вписать» при открытом drawer — вписывает в суженную колонку
    await openDrawerByNode(page)
    await page.locator('.mermaid-toolbar button', { hasText: /^Вписать$/ }).first().click()
    await sleep(900)
    const c = await graphContentRect(page)
    const fitRects = await rects(page, ['.mermaid-wrap', '.drawer'])
    const fw = fitRects['.mermaid-wrap']
    const fd = fitRects['.drawer']
    const gapL = c.x1 - fw.x
    const gapR = fw.right - c.x2
    rec('D4a', '«Вписать» вписал граф в суженную колонку (зазоры ≥ 28px)', gapL >= 28 && gapR >= 28, `L=${gapL.toFixed(1)} R=${gapR.toFixed(1)}`)
    rec('D4b', 'фит симметричен (|L−R| ≤ 2.5)', approx(gapL, gapR, 2.5), `L=${gapL.toFixed(1)} R=${gapR.toFixed(1)}`)
    rec('D4c', 'фит-контент не выходит за пределы колонки', c.x2 <= fd.x + 0.5, `content.right=${c.x2.toFixed(1)} drawer.left=${fd.x.toFixed(1)}`)
    const pct = (await page.locator('.mermaid-zoom-pct').textContent()).trim()
    rec('D4d', 'масштаб после фита ≤ 150% (FIT_MAX)', parseInt(pct, 10) <= 150, `pct=${pct}`)
    await closeDrawer(page)
    await ctx.close()
  }

  // ---------- Мобильный 390×844 ----------
  phase = 'mobile'
  {
    const { ctx, page } = await makePage(browser, { width: 390, height: 844 })
    await gotoGraph(page)
    const beforeT = await viewportTransform(page)
    await openDrawerByNode(page)
    const m = await rects(page, ['.mermaid-wrap', '.drawer'])
    const d = m['.drawer']
    const w = m['.mermaid-wrap']
    rec('M1a', 'мобильный drawer = fixed (full-screen sheet, M2)', d.position === 'fixed', d.position)
    rec('M1b', 'sheet на весь экран (inset 0, 390×844)', approx(d.x, 0, 1) && approx(d.y, 0, 1) && approx(d.w, 390, 1) && approx(d.h, 844, 1), `x=${d.x} y=${d.y} w=${d.w} h=${d.h}`)
    rec('M1c', 'граф под sheet на всю ширину (колонковый режим НЕ включён)', approx(w.w, 390, 1), `wrap.w=${w.w.toFixed(1)}`)
    rec('M1d', 'sheet накрывает граф (drawer покрывает wrap)', d.x <= w.x && d.right >= w.right && d.y <= w.y && d.bottom >= w.bottom, '')
    const afterT = await viewportTransform(page)
    rec('M1e', 'pan/zoom сохранены и на мобильном', afterT === beforeT, afterT === beforeT ? 'identical' : 'changed')
    await ctx.close()
  }

  // ---------- Общее ----------
  phase = 'common'
  rec('C1', 'pageerror = 0 на всех сценариях', pageErrors.length === 0, pageErrors.join(' | ') || 'нет ошибок')
  rec('C2', 'нет same-origin мутаций (данные не тронуты)', mutations.length === 0, mutations.join(' | ') || 'нет')
} finally {
  await browser.close()
}

const fail = results.filter((r) => !r.pass)
console.log(`\n=== D2 geometry QA: ${results.length - fail.length}/${results.length} PASS ===`)
if (fail.length) {
  console.log('FAILED: ' + fail.map((f) => f.id).join(', '))
  process.exit(1)
}

