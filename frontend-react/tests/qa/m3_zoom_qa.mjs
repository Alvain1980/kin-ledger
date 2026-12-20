// m3_zoom_qa.mjs — регрессия M3: правило зума поиска-прыжка + баннер-подсказка
// масштаба (FamilyTree «Родовое»).
//
// Правила владельца 20.12 (M3):
//   - поиск-прыжок: масштаб < 75% → поднять до 75% и центрировать на человеке;
//     масштаб ≥ 75% — НЕ менять, только позиционирование (узел в зоне видимости);
//   - баннер «воспользуйтесь поиском»: показ при масштабе < 40%; при ≥ 40% —
//     скрыт; «×» скрывает до восстановления масштаба ≥ 40% (сброс dismissed);
//   - старт: fit как прежде (scale ≤ 150%, svg влезает в wrap) — старт не тронут.
//
// Сценарии (десктоп 1600×1000, тема по умолчанию dark):
//   T1  отдалить до < 75% → прыжок поиска: zoom-pct = 75% (±1), узел по центру
//       (Δ ≤ 10px), ftCurrent есть
//   T2  приблизить до ≥ 90% → прыжок: zoom-pct НЕ изменился, узел по центру (Δ ≤ 10px)
//   T3  баннер: < 40% — виден (текст содержит «поиск»), ниже графа (не оверлей);
//       ≥ 40% — скрыт; снова < 40% — снова виден; «×» — скрыт; после ≥ 40% —
//       снова виден (сброс dismissed)
//   T4  старт: fit как прежде (scale ≤ 150%, svg влезает в .mermaid-wrap)
//   C   pageerror == 0; same-origin мутаций == 0 (данные не трогаем)
//
// Запуск: node tests/qa/m3_zoom_qa.mjs   (приложение на :8770, dist собран)
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge).

import { chromium } from './node_modules/playwright/index.mjs'

const APP = process.env.FT_BASE || 'http://localhost:8770'
const NAME_JUMP = 'Марфа' // уникальная персона демо-сида для прыжка поиска (centerOnNode)

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// --- состояние отчёта ------------------------------------------------------
const results = []
let phase = 'bootstrap'
let stepNo = 0
function rec(id, name, ok, detail) {
  stepNo += 1
  const pass = ok === true
  results.push({ n: stepNo, id, name, phase, pass, detail: detail || '' })
  console.log(`[${pass ? 'PASS' : 'FAIL'}] ${stepNo}. ${id} ${name}${detail ? ' — ' + detail : ''}`)
}

// --- слушатели: мутации, pageerror -----------------------------------------
const mutations = []   // same-origin non-GET (данные не трогаем)
const pageErrors = []
function classifyReq(req) {
  let origin = ''
  try { origin = new URL(req.url()).origin } catch { return }
  if (origin !== APP) return            // внешний шум не учитываем
  if (req.method() !== 'GET') mutations.push({ method: req.method(), url: req.url() })
}

// --- хелперы ---------------------------------------------------------------
// Текущий масштаб графа из отображения тулбара (.mermaid-zoom-pct, %).
const readZoomPct = (page) =>
  page.evaluate(() => {
    const el = document.querySelector('.mermaid-zoom-pct')
    return el ? parseInt(el.textContent || '', 10) : -1
  })

async function clickZoomButton(page, ariaLabel) {
  await page.locator(`.mermaid-toolbar button[aria-label="${ariaLabel}"]`).first().click()
  await sleep(150)
}

// Отдаляем («−») пока масштаб не станет < pct (до 20 кликов; MIN_SCALE = 0.3).
async function zoomUntilBelow(page, pct) {
  for (let i = 0; i < 20; i++) {
    const cur = await readZoomPct(page)
    if (cur < pct) return cur
    await clickZoomButton(page, 'Уменьшить')
  }
  return readZoomPct(page)
}

// Приблизить («+») пока масштаб не станет ≥ pct (до 20 кликов; MAX_SCALE = 3).
async function zoomUntilAtLeast(page, pct) {
  for (let i = 0; i < 20; i++) {
    const cur = await readZoomPct(page)
    if (cur >= pct) return cur
    await clickZoomButton(page, 'Увеличить')
  }
  return readZoomPct(page)
}

// Прыжок поиска: фокус в поле → запрос → ArrowDown (первый результат) → Enter.
async function searchJump(page, name) {
  await page.locator('.mermaid-search-input').first().click()
  await page.locator('.mermaid-search-input').first().fill(name)
  await sleep(350)
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await sleep(800)
}

// Результат прыжка: центр узла .ftCurrent vs центр .mermaid-wrap (px).
const jumpCenter = (page) =>
  page.evaluate(() => {
    const el = document.querySelector('.mermaid-wrap svg .node.ftCurrent')
    const wrap = document.querySelector('.mermaid-wrap')
    if (!el || !wrap) return null
    const r = el.getBoundingClientRect()
    const w = wrap.getBoundingClientRect()
    return {
      label: el.getAttribute('aria-label') || '',
      dx: Math.abs((r.left + r.width / 2) - (w.left + w.width / 2)),
      dy: Math.abs((r.top + r.height / 2) - (w.top + w.height / 2)),
    }
  })

// Состояние баннера: присутствие + видимость + текст + позиция относительно графа.
const bannerState = (page) =>
  page.evaluate(() => {
    const el = document.querySelector('.graph-scale-hint')
    const wrap = document.querySelector('.mermaid-wrap')
    if (!el) return { present: false, visible: false, text: '', belowWrap: null }
    const r = el.getBoundingClientRect()
    const w = wrap ? wrap.getBoundingClientRect() : null
    return {
      present: true,
      visible: r.width > 0 && r.height > 0 && getComputedStyle(el).display !== 'none',
      text: (el.textContent || '').trim(),
      belowWrap: w ? r.top >= w.bottom - 2 : null,
    }
  })

async function waitGraph(page) {
  // Дефолтный экран — «Данные» (App.tsx); переключаемся на «Граф».
  await page.waitForSelector('.topbar', { timeout: 30000 })
  await page.locator('.view-toggle-btn', { hasText: /^Граф$/ }).first().click()
  await page.waitForSelector('.mermaid-wrap svg', { timeout: 120000 })
  await page.waitForFunction(() => !document.querySelector('.mermaid-loading'), null, { timeout: 120000 })
  await sleep(800)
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

    // === T4: старт — fit как прежде ==========================================
    phase = 'T4 start fit'
    const pct0 = await readZoomPct(page)
    const fit = await page.evaluate(() => {
      const svg = document.querySelector('.mermaid-wrap svg')
      const wrap = document.querySelector('.mermaid-wrap')
      if (!svg || !wrap) return null
      const s = svg.getBoundingClientRect()
      const w = wrap.getBoundingClientRect()
      return {
        fits: s.left >= w.left - 2 && s.right <= w.right + 2 && s.top >= w.top - 2 && s.bottom <= w.bottom + 2,
        svg: `${Math.round(s.width)}×${Math.round(s.height)}`,
        wrap: `${Math.round(w.width)}×${Math.round(w.height)}`,
      }
    })
    rec('T4-a', 'старт: fit-масштаб ≤ 150%', pct0 >= 0 && pct0 <= 150, `zoom-pct=${pct0}%`)
    rec('T4-b', 'старт: svg влезает в .mermaid-wrap', !!fit && fit.fits,
      fit ? `svg=${fit.svg} wrap=${fit.wrap}` : 'bbox не измерен')

    // === T1: прыжок при малом зуме ===========================================
    phase = 'T1 jump at low zoom'
    const pctBefore = await zoomUntilBelow(page, 75)
    await searchJump(page, NAME_JUMP)
    const pct1 = await readZoomPct(page)
    rec('T1-a', `прыжок при < 75% (было ${pctBefore}%): zoom-pct поднят до 75% (±1)`,
      pctBefore < 75 && Math.abs(pct1 - 75) <= 1, `было=${pctBefore}% стало=${pct1}%`)
    const c1 = await jumpCenter(page)
    rec('T1-b', 'T1: узел по центру (Δx/Δy ≤ 10px)', !!c1 && c1.dx <= 10 && c1.dy <= 10,
      c1 ? `Δx=${c1.dx.toFixed(1)} Δy=${c1.dy.toFixed(1)}` : 'нет ftCurrent')
    rec('T1-c', 'T1: подсветка ftCurrent есть', !!c1, c1 ? `цель=${c1.label}` : 'нет ftCurrent')

    // === T2: прыжок при крупном зуме =========================================
    phase = 'T2 jump at high zoom'
    await zoomUntilAtLeast(page, 90)
    const pct2Before = await readZoomPct(page)
    await searchJump(page, NAME_JUMP)
    const pct2After = await readZoomPct(page)
    rec('T2-a', `прыжок при ≥ 75% (${pct2Before}%): zoom-pct НЕ изменился`,
      pct2Before >= 75 && pct2After === pct2Before, `было=${pct2Before}% стало=${pct2After}%`)
    const c2 = await jumpCenter(page)
    rec('T2-b', 'T2: узел по центру (Δx/Δy ≤ 10px)', !!c2 && c2.dx <= 10 && c2.dy <= 10,
      c2 ? `Δx=${c2.dx.toFixed(1)} Δy=${c2.dy.toFixed(1)}` : 'нет ftCurrent')

    // === T3: баннер-подсказка =================================================
    phase = 'T3 banner'
    await zoomUntilBelow(page, 40)
    let b = await bannerState(page)
    rec('T3-a', '< 40%: баннер виден, текст содержит «поиск»',
      b.present && b.visible && /поиск/i.test(b.text), `«${b.text}»`)
    rec('T3-a2', 'T3: баннер под графом, не накрывает его (не absolute-оверлей)',
      b.belowWrap === true, `belowWrap=${b.belowWrap}`)
    await zoomUntilAtLeast(page, 40)
    b = await bannerState(page)
    rec('T3-b', '≥ 40%: баннер скрыт', !b.present || !b.visible, `present=${b.present} visible=${b.visible}`)
    await zoomUntilBelow(page, 40)
    b = await bannerState(page)
    rec('T3-c', 'снова < 40%: баннер снова виден (автовозврат)', b.present && b.visible,
      `present=${b.present} visible=${b.visible}`)
    await page.locator('.graph-scale-hint-close').first().click()
    await sleep(300)
    b = await bannerState(page)
    rec('T3-d', 'клик «×»: баннер скрыт', !b.present, `present=${b.present}`)
    await zoomUntilAtLeast(page, 40)
    await zoomUntilBelow(page, 40)
    b = await bannerState(page)
    rec('T3-e', 'после ≥ 40% и снова < 40%: баннер снова виден (сброс dismissed)',
      b.present && b.visible, `present=${b.present} visible=${b.visible}`)

    // === C: общее =============================================================
    phase = 'common'
    rec('C-a', 'pageerror == 0', pageErrors.length === 0,
      pageErrors.length ? pageErrors.join(' | ') : 'чисто')
    rec('C-b', 'same-origin мутаций == 0 (данные не тронуты)', mutations.length === 0,
      mutations.length ? mutations.map((m) => `${m.method} ${m.url}`).join(' | ') : 'чисто')
  } catch (e) {
    rec('fatal', 'исключение в пробе', false, String(e))
  } finally {
    await browser.close()
  }

  const pass = results.filter((r) => r.pass).length
  const fail = results.length - pass
  console.log(`\n=== ИТОГ: ${pass}/${results.length} PASS, ${fail} FAIL → ${fail === 0 ? 'PASS' : 'FAIL'} ===`)
  for (const r of results.filter((x) => !x.pass)) console.log(' NOT PASS:', r.id, '::', r.name, '—', r.detail)
  process.exit(fail === 0 ? 0 : 1)
}

main().catch((e) => { console.error(e); process.exit(1) })
