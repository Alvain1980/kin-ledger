// tooltip_fade_qa.mjs — регрессия волны 2 полировка: hover-тултип графа
// (.mermaid-tip) показывается мгновенно и ЗАТУХАЕТ ~1s при уходе мышки с
// прямоугольника-узла персоны (правило владельца 20.12). Плюс фикс бага:
// раньше тултип висел до mouseleave КОНТЕЙНЕРА — движение от узла по
// пустому месту внутри графа не гасило подсказку; теперь mousemove по
// пустому месту снимает is-visible сразу (затухание началось).
//
// Механика (CSS в app.css, JS в MermaidGraph.tsx): база .mermaid-tip —
// opacity:0 + visibility:hidden + transition opacity 1s ease / visibility
// 0s linear 1s; класс .is-visible — opacity:1 + visibility:visible +
// transition 0s (показ мгновенный, повторный hover прерывает затухание).
//
// Сценарии (десктоп 1600×1000, экран «Граф», тема по умолчанию dark):
//   T1  hover на узел: is-visible, computed opacity=1, display не none,
//       текст содержит имя персоны (сверка с GET /api/tree — только GET)
//   T2  движение мышки из узла в пустое место ВНУТРИ контейнера графа:
//       is-visible снят сразу (затухание началось; opacity ещё высокая)
//   T3  после ~1.1s: opacity ≈ 0 и visibility=hidden (затухание завершилось)
//   T4  повторный hover на узел: is-visible восстановлен, opacity=1
//       (затухание прервано)
//   T5  mouseleave контейнера (мышь на топбар): is-visible снят
//   C   pageerror == 0; same-origin мутаций == 0 (данные не трогаем)
//
// Timing: getComputedStyle (opacity/visibility) + waitForTimeout; точную
// mid-fade opacity НЕ ассертим — детерминированы «класс снят» и «opacity~0 /
// visibility hidden после таймаута».
//
// Запуск: node tests/qa/tooltip_fade_qa.mjs   (приложение на :8770, dist собран)
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge).

import { chromium } from './node_modules/playwright/index.mjs'

const APP = process.env.FT_BASE || 'http://localhost:8770'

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
// Состояние тултипа: класс is-visible + computed opacity/visibility + текст.
const tipState = (page) =>
  page.evaluate(() => {
    const tip = document.querySelector('.mermaid-tip')
    if (!tip) return null
    const cs = getComputedStyle(tip)
    return {
      visible: tip.classList.contains('is-visible'),
      opacity: parseFloat(cs.opacity),
      visibility: cs.visibility,
      display: cs.display,
      text: (tip.textContent || '').trim(),
    }
  })

// Пикаем узел персоны для hover: первый .node[data-ft-person] достаточно
// крупный и целиком видимый в .mermaid-wrap. Возвращаем центр + uuid.
const pickNode = (page) =>
  page.evaluate(() => {
    const wrap = document.querySelector('.mermaid-wrap')
    if (!wrap) return null
    const wr = wrap.getBoundingClientRect()
    for (const el of wrap.querySelectorAll('svg .node[data-ft-person]')) {
      const r = el.getBoundingClientRect()
      if (r.width < 30 || r.height < 16) continue
      const cx = r.left + r.width / 2
      const cy = r.top + r.height / 2
      if (cx < wr.left + 5 || cx > wr.right - 5 || cy < wr.top + 5 || cy > wr.bottom - 5) continue
      return { id: el.getAttribute('data-ft-person'), cx, cy }
    }
    return null
  })

// Пустое место для T2 — ВНУТРИ контейнера mermaid (div в .mermaid-viewport,
// куда делегированы mouseover/mousemove), чтобы срабатывал фикс mousemove,
// а не mouseleave контейнера. Сетка-скан по rect контейнера; точка годится,
// если elementFromPoint не над [data-ft-person] и внутри контейнера.
const pickEmptySpot = (page) =>
  page.evaluate(() => {
    const cont = document.querySelector('.mermaid-viewport > div')
    if (!cont) return null
    const cr = cont.getBoundingClientRect()
    for (let y = cr.top + 12; y <= cr.bottom - 12; y += 24) {
      for (let x = cr.left + 12; x <= cr.right - 12; x += 24) {
        const el = document.elementFromPoint(x, y)
        if (!el || !cont.contains(el)) continue
        if (el.closest('[data-ft-person]')) continue
        return { x, y }
      }
    }
    return null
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
    phase = 'tooltip fade'

    const node = await pickNode(page)
    if (!node) {
      rec('bootstrap', 'пикаем узел персоны для hover', false, 'нет видимого .node[data-ft-person]')
    } else {
      // === T1: hover на узел — мгновенный показ ===============================
      await page.mouse.move(node.cx, node.cy)
      await sleep(250)
      const t1 = await tipState(page)
      rec('T1-a', 'T1: hover на узел — is-visible, opacity=1, display≠none',
        !!t1 && t1.visible && t1.opacity === 1 && t1.display !== 'none',
        t1 ? `visible=${t1.visible} opacity=${t1.opacity} display=${t1.display}` : 'нет .mermaid-tip')
      // Имя персоны — из GET /api/tree (только чтение, мутацией не считается).
      const person = await page.evaluate(async ([app, id]) => {
        const r = await fetch(app + '/api/tree')
        if (!r.ok) return null
        const data = await r.json()
        return (data.people || []).find((p) => p.id === id) ?? null
      }, [APP, node.id]).catch(() => null)
      rec('T1-b', 'T1: текст тултипа содержит имя персоны',
        !!t1 && !!person && t1.text.includes(person.name),
        t1 ? `«${t1.text}» vs имя=${person ? person.name : 'н/д'}` : 'нет тултипа')

      // === T2: уход в пустое место внутри графа — затухание началось ==========
      const spot = await pickEmptySpot(page)
      if (!spot) {
        rec('T2', 'T2: пустое место внутри контейнера не найдено', false, 'сетка-скан не дал точку')
      } else {
        await page.mouse.move(spot.x, spot.y)
        await sleep(80)
        const t2 = await tipState(page)
        rec('T2', 'T2: уход мышки с узла — is-visible снят сразу (затухание началось)',
          !!t2 && !t2.visible && t2.opacity > 0.3,
          t2 ? `visible=${t2.visible} opacity(mid-fade)=${t2.opacity.toFixed(2)}` : 'нет тултипа')

        // === T3: ~1.1s спустя — затухание завершилось =========================
        await page.waitForTimeout(1100)
        const t3 = await tipState(page)
        rec('T3', 'T3: после ~1.1s — opacity≈0 и visibility=hidden',
          !!t3 && t3.opacity <= 0.05 && t3.visibility === 'hidden',
          t3 ? `opacity=${t3.opacity} visibility=${t3.visibility}` : 'нет тултипа')

        // === T4: повторный hover — затухание прервано =========================
        await page.mouse.move(node.cx, node.cy)
        await sleep(150)
        const t4 = await tipState(page)
        rec('T4', 'T4: повторный hover — is-visible восстановлен, opacity=1',
          !!t4 && t4.visible && t4.opacity === 1,
          t4 ? `visible=${t4.visible} opacity=${t4.opacity}` : 'нет тултипа')
      }

      // === T5: mouseleave контейнера (мышь на топбар) =========================
      await page.mouse.move(5, 5)
      await sleep(150)
      const t5 = await tipState(page)
      rec('T5', 'T5: mouseleave контейнера — is-visible снят',
        !!t5 && !t5.visible, t5 ? `visible=${t5.visible}` : 'нет тултипа')
    }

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
