// g2e_fit_scroll_qa.mjs — регрессия G2e: fit/reset компенсруют скролл .mermaid-wrap.
//
// ДЕФЕКТ (репро qa 20.12, скриншот 14b): fitView считал pan от нуля вьюпорта,
// но .mermaid-wrap — overflow:auto с РЕАЛЬНЫМ скроллбаром (svg шире вьюпорта).
// После пользовательского скролла «Вписать» уводило контент на величину скролла
// (зазор L уходил в минус). ФИКС: fitView и resetView сбрасывают wrap.scrollLeft/
// scrollTop в 0 до расчёта pan. centerOnNode (прыжок поиска) работает от
// getBoundingClientRect — скролл в нём уже учтён (проверяется здесь же).
//
// Проверки:
//   ДЕСКТОП 1600×1000 (pad 32):
//     F1  scroll wrap (400,60) → «Вписать» → scrollLeft/Top==0, зазоры L/R ≥ 28, |L−R| ≤ 2
//     F2  scroll wrap (300,50) → «100%» (resetView) → scrollLeft/Top==0
//     F3  scroll wrap (400,60) → прыжок поиска (Enter) → узел центрирован (dx/dy ≤ 8)
//   МОБИЛЬНЫЙ 390×844 (pad 16):
//     F4  scroll wrap (200,40) → «Вписать» → scrollLeft/Top==0, зазор L/R ≥ 12, |L−R| ≤ 2
//   ОБЩЕЕ: pageerror=0; 0 мутаций same-origin (данные не трогаем).
//
// Запуск: node tests/qa/g2e_fit_scroll_qa.mjs   (приложение на :8770, dist собран)
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge).

import { chromium } from './node_modules/playwright/index.mjs'

const APP = process.env.FT_BASE || 'http://localhost:8770'
const NAME_JUMP = 'Марфа' // уникальная персона демо-сида для прыжка поиска (centerOnNode)

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// --- состояние отчёта ------------------------------------------------------
const results = []
let phase = 'bootstrap'
function rec(id, name, ok, detail) {
  results.push({ id, name, phase, pass: ok === true, detail })
  console.log(`[${ok === true ? 'PASS' : 'FAIL'}] ${id} ${name}${detail ? ' — ' + detail : ''}`)
}

// --- слушатели: мутации, pageerror ---------------------------------------
const mutations = []
const pageErrors = []
function classifyReq(req) {
  let origin = ''
  try { origin = new URL(req.url()).origin } catch { return }
  if (origin !== APP) return            // внешний шум не учитываем
  if (req.method() !== 'GET') mutations.push({ method: req.method(), url: req.url() })
}

// --- замер габарита контента графа и зазоров -----------------------------
async function graphContentRect(page) {
  return page.evaluate(() => {
    const svg = document.querySelector('.mermaid-wrap svg')
    if (!svg) return null
    const els = [...svg.querySelectorAll('[data-ft-person], [data-ft-union], .flowchart-link')]
    if (!els.length) return null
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

// Клик «Вписать» + замер зазоров контента до краёв .mermaid-wrap.
async function fitGaps(page) {
  await page.locator('.mermaid-toolbar button', { hasText: /^Вписать$/ }).first().click()
  await sleep(900)
  const wrap = await page.locator('.mermaid-wrap').boundingBox()
  const c = await graphContentRect(page)
  if (!wrap || !c) return null
  return {
    left: c.x1 - wrap.x, top: c.y1 - wrap.y,
    right: (wrap.x + wrap.width) - c.x2, bottom: (wrap.y + wrap.height) - c.y2,
    scrollLeft: await page.evaluate(() => document.querySelector('.mermaid-wrap').scrollLeft),
    scrollTop: await page.evaluate(() => document.querySelector('.mermaid-wrap').scrollTop),
  }
}

async function setWrapScroll(page, x, y) {
  await page.evaluate(([sx, sy]) => {
    const w = document.querySelector('.mermaid-wrap')
    if (w) { w.scrollLeft = sx; w.scrollTop = sy }
  }, [x, y])
  await sleep(120)
}

async function waitGraph(page) {
  // Дефолтный экран — «Данные» (App.tsx); переключаемся на «Граф».
  await page.waitForSelector('.topbar', { timeout: 30000 })
  await page.locator('.view-toggle-btn', { hasText: /^Граф$/ }).first().click()
  await page.waitForSelector('.mermaid-wrap svg', { timeout: 30000 })
  await page.waitForSelector('.mermaid-toolbar button', { timeout: 10000 })
  await sleep(600)
}

async function fitChecks(page, tag, pad) {
  const minGap = pad - 4
  // F1: скролл → «Вписать» → скролл сброшен, зазоры симметричны и ≥ pad−4
  await setWrapScroll(page, 400, 60)
  const g = await fitGaps(page)
  rec(`${tag}-F1`, `${tag}: «Вписать» после scroll(400,60) — скролл сброшен`,
    g !== null && g.scrollLeft === 0 && g.scrollTop === 0,
    g ? `scrollLeft=${g.scrollLeft} scrollTop=${g.scrollTop}` : 'bbox не измерен')
  rec(`${tag}-F1g`, `${tag}: зазоры симметричны (|L−R| ≤ 2, L/R ≥ ${minGap})`,
    g !== null && Math.abs(g.left - g.right) <= 2 && g.left >= minGap && g.right >= minGap,
    g ? `L=${Math.round(g.left)} R=${Math.round(g.right)} T=${Math.round(g.top)} B=${Math.round(g.bottom)}` : 'bbox не измерен')
}

// ---------------------------------------------------------------------------
async function main() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const page = await context.newPage()
  page.on('request', classifyReq)
  page.on('pageerror', (e) => pageErrors.push(String(e)))

  try {
    await page.goto(APP, { waitUntil: 'domcontentloaded' })
    await waitGraph(page)

    // === ДЕСКТОП 1600×1000 =================================================
    phase = 'desktop fit/reset/jump'
    await fitChecks(page, 'desktop', 32)

    // F2: resetView («100%») после скролла сбрасывает скролл
    await setWrapScroll(page, 300, 50)
    await page.locator('.mermaid-toolbar button', { hasText: /^100%$/ }).first().click()
    await sleep(500)
    const resetScroll = await page.evaluate(() => {
      const w = document.querySelector('.mermaid-wrap')
      return { x: w.scrollLeft, y: w.scrollTop }
    })
    rec('desktop-F2', 'desktop: «100%» (resetView) после scroll(300,50) — скролл сброшен',
      resetScroll.x === 0 && resetScroll.y === 0, `scrollLeft=${resetScroll.x} scrollTop=${resetScroll.y}`)

    // F3: прыжок поиска со скроллом — узел центрирован (centerOnNode учитывает скролл)
    await setWrapScroll(page, 400, 60)
    await page.click('.mermaid-search-input')
    await page.fill('.mermaid-search-input', NAME_JUMP)
    await sleep(300)
    await page.keyboard.press('ArrowDown')
    await page.keyboard.press('Enter')
    await sleep(700)
    const center = await page.evaluate(() => {
      const el = document.querySelector('.mermaid-wrap .node.ftCurrent')
      if (!el) return null
      const r = el.getBoundingClientRect()
      const w = document.querySelector('.mermaid-wrap').getBoundingClientRect()
      return {
        label: el.getAttribute('aria-label'),
        dx: Math.abs((r.left + r.width / 2) - (w.left + w.width / 2)),
        dy: Math.abs((r.top + r.height / 2) - (w.top + w.height / 2)),
      }
    })
    rec('desktop-F3', 'desktop: прыжок поиска со скроллом — узел центрирован (dx/dy ≤ 8)',
      !!center && center.dx <= 8 && center.dy <= 8,
      center ? `цель=${center.label}, Δx=${center.dx.toFixed(1)} Δy=${center.dy.toFixed(1)}` : 'нет ftCurrent')
    await page.keyboard.press('Escape') // сбросить прыжковую подсветку

    // === МОБИЛЬНЫЙ 390×844 =================================================
    phase = 'mobile fit'
    const mob = await context.newPage()
    mob.on('request', classifyReq)
    mob.on('pageerror', (e) => pageErrors.push(String(e)))
    await mob.setViewportSize({ width: 390, height: 844 })
    await mob.goto(APP, { waitUntil: 'domcontentloaded' })
    await waitGraph(mob)
    await fitChecks(mob, 'mobile', 16)
    await mob.close()

    // === ОБЩЕЕ =============================================================
    rec('common-pageerror', 'pageerror == 0', pageErrors.length === 0,
      pageErrors.length ? pageErrors.join(' | ') : 'чисто')
    rec('common-mutations', '0 мутаций same-origin (данные не тронуты)', mutations.length === 0,
      mutations.length ? mutations.map((m) => `${m.method} ${m.url}`).join(' | ') : 'чисто')
  } catch (e) {
    rec('fatal', 'исключение в пробе', false, String(e))
  } finally {
    await browser.close()
  }

  const pass = results.filter((r) => r.pass).length
  const fail = results.filter((r) => !r.pass).length
  console.log(`\n=== ИТОГ: ${pass}/${results.length} PASS, ${fail} FAIL → ${fail === 0 ? 'PASS' : 'FAIL'} ===`)
  for (const r of results.filter((x) => !x.pass)) console.log(' NOT PASS:', r.id, '::', r.name, '—', r.detail)
  process.exit(fail === 0 ? 0 : 1)
}

main().catch((e) => { console.error(e); process.exit(1) })