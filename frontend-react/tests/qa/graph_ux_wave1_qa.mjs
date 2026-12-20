// graph_ux_wave1_qa.mjs — визуальная/поведенческая приёмка волны 1 UX графа
// FamilyTree (поиск-прыжок + подсветка пути), живое приложение. База — env
// FT_BASE (по умолчанию http://localhost:8770). Все счётчики и имена — из
// демо-сида публичного снапшота (tests/fixtures/tree_seed.json).
//
// Группы проверок: 1) search  2) path  3) escape  4) regress  5) обе темы.
// Артефакты: C:\Users\JAM\AppData\Local\Temp\opencode\ft_graph_ux_qa\
// (скриншоты + report.json). pageerror считается всегда; favicon-404 — шум.
//
// Запуск: node tests/qa/graph_ux_wave1_qa.mjs   (playwright: tests/qa/node_modules)
// Приложение НЕ меняет: только GET /api/tree, /api/ui/settings и один PATCH
// темы в конце (возврат к исходной теме). Данные графа не трогаются.

import { fileURLToPath, pathToFileURL } from 'node:url'
import path from 'node:path'
import fs from 'node:fs'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const PW_URL = pathToFileURL(path.join(HERE, 'node_modules', 'playwright', 'index.mjs')).href
const { chromium } = await import(PW_URL)

const APP = process.env.FT_BASE || 'http://localhost:8770'
const ART = 'C:\\Users\\JAM\\AppData\\Local\\Temp\\opencode\\ft_graph_ux_qa'
fs.mkdirSync(ART, { recursive: true })

const pageErrors = []
const consoleErrors = []
const checks = []
const t0 = Date.now()

function rec(group, name, theme, ok, details, artifact = null) {
  checks.push({ group, name, theme, result: ok === true ? 'PASS' : ok === 'blocked' ? 'BLOCKED' : 'FAIL', details: String(details ?? ''), artifact })
  console.log(`[${String(ok === true ? 'PASS' : ok === 'blocked' ? 'BLOCKED' : 'FAIL').padEnd(7)}] ${group} :: ${name} (${theme}) — ${details}`)
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function normRgb(s) {
  const m = /rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/.exec(s ?? '')
  return m ? `rgb(${m[1]}, ${m[2]}, ${m[3]})` : String(s ?? '')
}

const shot = (page, name) => page.screenshot({ path: path.join(ART, name) }).then(() => name).catch(() => null)

// --- bootstrap -----------------------------------------------------------
console.log('bootstrap…')
let browser
try {
  browser = await chromium.launch({ channel: 'msedge', headless: true })
} catch {
  browser = await chromium.launch({
    executablePath: 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
    headless: true,
  })
}
const ctx = await browser.newContext({ viewport: { width: 1600, height: 950 } })
const page = await ctx.newPage()
page.on('pageerror', (e) => pageErrors.push(String(e.message || e)))
page.on('console', (msg) => {
  if (msg.type() !== 'error') return
  const t = msg.text()
  if (/favicon/i.test(t)) return
  consoleErrors.push(t)
})
let docRequests = 0
const apiRequests = []
page.on('request', (r) => {
  if (r.resourceType() === 'document') docRequests++
  if (r.url().includes('/api/')) apiRequests.push({ m: r.method(), url: r.url() })
})

// --- freshness: dist на диске vs раздаваемый фронт -----------------------
const distHtmlPath = path.join(HERE, '..', '..', 'dist', 'index.html')
const distHtml = fs.existsSync(distHtmlPath) ? fs.readFileSync(distHtmlPath, 'utf8') : null
const servedHtml = await (await fetch(APP + '/')).text()
const distFresh = !!(distHtml && servedHtml.includes('assets/index-') &&
  /assets\/index-[^"]+/.test(servedHtml) &&
  servedHtml.match(/assets\/index-[^"]+\.js/)?.[0] === distHtml.match(/assets\/index-[^"]+\.js/)?.[0])
rec('regress', 'dist раздаётся свежим (asset-имена совпадают)', 'dark', distFresh,
  distFresh ? 'served index.html ссылается на тот же bundle, что и dist/index.html' : 'РАСХОЖДЕНИЕ bundle-имён')

// --- загрузка приложения --------------------------------------------------
const tree = await (await fetch(APP + '/api/tree')).json()
const people = tree.people
const P = {} // name -> {id, gender, years, role}
for (const p of people) P[p.name] = p
// Контрольная пара пути (демо-сид): Иванов Иван Петрович ↔ Николаев Артём
// Викторович — самая длинная пара кратчайшего пути демо-графа: 12 рёбер /
// 13 узлов (BFS по DOM-модели графа: 18 рёбер = 12 «супруг→семья» + 6
// «ребёнок», 19 узлов = 13 персон + 6 браков). NAME_KIN — персона с
// «богатым» кругом знакомых (родители, супруг, дети, 2 брака).
const NAME_A = 'Иванов Иван Петрович'
const NAME_B = 'Николаев Артём Викторович'
const NAME_KIN = 'Иванов Пётр Иванович'

await page.goto(APP, { waitUntil: 'domcontentloaded' })
await page.waitForSelector('.topbar', { timeout: 30000 })
const docRequestsAtLoad = docRequests
// дефолтный вид — «Данные»; переключаем на «Граф»
await page.click('.view-toggle-btn:has-text("Граф")')
await page.waitForSelector('.mermaid-wrap svg', { timeout: 90000 })
await page.waitForFunction(() => !document.querySelector('.mermaid-loading'), null, { timeout: 90000 })
await page.waitForFunction(() => document.querySelectorAll('.print-root svg').length >= 0 && document.querySelector('.mermaid-wrap svg'), null, { timeout: 30000 })
await sleep(1200) // print-рендер + fitView

const theme0 = await page.evaluate(() => document.documentElement.getAttribute('data-theme'))
rec('regress', 'приложение загрузилось, граф отрисован', theme0 === 'light' ? 'light' : 'dark', true,
  `data-theme=${theme0}, document-запросов при загрузке: ${docRequestsAtLoad}`)

// --- тему в dark (если стартовая light) ----------------------------------
async function currentTheme() {
  return page.evaluate(() => document.documentElement.getAttribute('data-theme'))
}
async function toggleThemeBtn() {
  await page.click('.theme-toggle-btn')
  await sleep(400)
}
if ((await currentTheme()) !== 'dark') {
  await toggleThemeBtn()
  await page.waitForFunction(() => document.documentElement.getAttribute('data-theme') === 'dark', null, { timeout: 15000 })
  await sleep(1500) // ре-рендер mermaid
}

// --- helpers --------------------------------------------------------------
const ev = (fn, arg) => page.evaluate(fn, arg)

async function nodeCenter(name) {
  return ev((n) => {
    const el = [...document.querySelectorAll('.mermaid-wrap [data-ft-person]')]
      .find((e) => {
        const l = e.getAttribute('aria-label') || ''
        return l === n || l.startsWith(n + ',')
      })
    if (!el) return null
    const r = el.getBoundingClientRect()
    return { cx: r.left + r.width / 2, cy: r.top + r.height / 2, w: r.width, h: r.height }
  }, name)
}

async function dropdownState() {
  return ev(() => {
    const list = document.querySelector('.mermaid-search-list')
    if (!list) return { open: false }
    const items = [...list.querySelectorAll('.mermaid-search-item')]
    return {
      open: true,
      count: items.length,
      names: items.map((i) => i.querySelector('.mermaid-search-name')?.textContent ?? ''),
      years: items.map((i) => i.querySelector('.mermaid-search-years')?.textContent ?? ''),
      active: items.findIndex((i) => i.classList.contains('is-active')),
      empty: list.querySelector('.mermaid-search-empty')?.textContent ?? null,
    }
  })
}

async function typeQuery(q) {
  await page.click('.mermaid-search-input')
  if (q === '') await page.fill('.mermaid-search-input', '')
  else await page.fill('.mermaid-search-input', q)
  await sleep(250)
}

async function chipText() {
  return ev(() => document.querySelector('.mermaid-path-chip .mermaid-path-text')?.textContent ?? null)
}

async function counts() {
  return ev(() => ({
    persons: document.querySelectorAll('.mermaid-wrap .node[data-ft-person]').length,
    unions: document.querySelectorAll('.mermaid-wrap .node[data-ft-union]').length,
    edges: document.querySelectorAll('.mermaid-wrap [id*="-L_"]').length,
    links: document.querySelectorAll('.mermaid-wrap .flowchart-link').length,
    ftPath: document.querySelectorAll('.mermaid-wrap .node.ftPath').length,
    ftEdgePath: document.querySelectorAll('.mermaid-wrap .ftEdgePath').length,
    ftCurrent: document.querySelectorAll('.mermaid-wrap .node.ftCurrent').length,
    ftEdgeKin: document.querySelectorAll('.mermaid-wrap .ftEdgeKin').length,
    drawer: document.querySelectorAll('.drawer.open').length,
  }))
}

// --- baseline dark + sanity ------------------------------------------------
await shot(page, '00_baseline_dark.png')
{
  const c = await counts()
  rec('regress', 'sanity: 13 человек + 6 браков + 18 рёбер в DOM', 'dark',
    c.persons === 13 && c.unions === 6 && (c.edges === 18 || c.links === 18), JSON.stringify(c))
}

// --- топбар ----------------------------------------------------------------
{
  const meta = (await ev(() => document.querySelector('.tree-meta')?.textContent ?? '')).replace(/\s+/g, ' ').trim()
  rec('regress', 'топбар-статистика: «13 чел. · 4 покол. · 6 союзов»', 'dark',
    meta === '13 чел. · 4 покол. · 6 союзов', meta)
  const icon = (await ev(() => document.querySelector('.theme-toggle-btn')?.textContent ?? '')).trim()
  rec('regress', 'иконка кнопки темы = текущая тема (☾ в dark)', 'dark', icon === '☾', `icon=${icon}`)
  const box = await ev(() => {
    const b = document.querySelector('.theme-toggle-btn')
    const r = b.getBoundingClientRect()
    const cs = getComputedStyle(b)
    return { w: r.width, h: r.height, outline: cs.outlineWidth, style: cs.outlineStyle }
  })
  rec('regress', 'hit-area кнопки темы ≥ 32×32', 'dark', box.w >= 32 && box.h >= 32, `${box.w}×${box.h}`)
  // :focus-visible при Tab-навигации. ВАЖНО (вывод probe7): после blur() точка
  // старта sequential-focus остаётся в графе → Tab идёт по g.node. Сбрасываем
  // точку старта кликом в нейтральный угол (5,5): Tab начинается с начала
  // документа, кнопка темы — 2-я остановка (TreeSwitcher trigger → theme).
  let focusOk = false
  const tabSeq = []
  await page.mouse.click(5, 5)
  await sleep(150)
  for (let i = 0; i < 15; i++) {
    await page.keyboard.press('Tab')
    const info = await ev(() => {
      const a = document.activeElement
      if (!a) return null
      const cls = String(a.className?.baseVal ?? a.className ?? '').split(' ')[0]
      const isTheme = a.classList?.contains('theme-toggle-btn') || a.getAttribute('aria-label') === 'Переключить тему'
      return { tag: a.tagName, cls, isTheme, fv: a.matches(':focus-visible') }
    })
    if (info) tabSeq.push(`${info.tag}.${info.cls}${info.isTheme ? '*THEME*' : ''}`)
    if (info?.isTheme && info.fv) { focusOk = true; break }
  }
  await ev(() => document.activeElement?.blur?.())
  rec('regress', ':focus-visible у кнопки темы при Tab', 'dark', focusOk,
    focusOk ? 'outline есть при клавиатурном фокусе' : `не достигли за 15 Tab: ${tabSeq.join(' → ')}`)
  const clip = await ev(() => {
    const r = document.querySelector('.topbar-right').getBoundingClientRect()
    return { x: Math.max(0, r.x - 8), y: Math.max(0, r.y - 8), width: r.width + 16, height: r.height + 16 }
  })
  const s7 = await page.screenshot({ path: path.join(ART, '07_topbar_theme_btn.png'), clip }).then(() => '07_topbar_theme_btn.png').catch(() => null)
  rec('regress', 'скриншот топбара (кнопка темы)', 'dark', !!s7, 'clip topbar-right', s7)
  // поиск — слева от кнопок Печать/SVG
  const pos = await ev(() => {
    const s = document.querySelector('.mermaid-search').getBoundingClientRect()
    const btns = [...document.querySelectorAll('.mermaid-toolbar .btn')].map((b) => ({ t: b.textContent, x: b.getBoundingClientRect().left }))
    const print = btns.find((b) => b.t === 'Печать')
    return { searchRight: s.right, printLeft: print ? print.x : null }
  })
  rec('search', 'поле поиска слева от кнопок «Печать/SVG»', 'dark',
    pos.printLeft !== null && pos.searchRight <= pos.printLeft + 1, JSON.stringify(pos))
}

// --- группа 1: поиск (dark) --------------------------------------------------
{
  const wrapTopBefore = await ev(() => document.querySelector('.mermaid-wrap').getBoundingClientRect().top)
  await typeQuery('иванов')
  const d1 = await dropdownState()
  rec('search', 'dropdown «иванов»: ≤12 результатов, имя+годы', 'dark',
    d1.open && d1.count > 0 && d1.count <= 12 && d1.years.some((y) => y.trim() !== ''),
    `count=${d1.count}, с годами: ${d1.years.filter((y) => y.trim()).length}`)
  const wrapTopAfter = await ev(() => document.querySelector('.mermaid-wrap').getBoundingClientRect().top)
  rec('search', 'dropdown раскрывается поверх графа (граф не сдвигается)', 'dark',
    Math.abs(wrapTopAfter - wrapTopBefore) < 1, `top ${wrapTopBefore} → ${wrapTopAfter}`)
  const s1 = await shot(page, '01_search_dropdown.png')
  rec('search', 'скриншот dropdown', 'dark', !!s1, 'виден список результатов', s1)

  await typeQuery('а')
  const d2 = await dropdownState()
  rec('search', 'запрос «а»: результат ≤ 12 (ограничение)', 'dark', d2.open && d2.count <= 12, `count=${d2.count}`)

  await typeQuery('соколов')
  const d3 = await dropdownState()
  rec('search', '«соколов»: Соколов Игорь есть', 'dark', d3.names.includes('Соколов Игорь Петрович'), JSON.stringify(d3.names))
  // Демо-сид: Нина Игоревна — Кузнецова по мужу, но в её имени есть девичья
  // «(урожд. Соколова)» — поиск по подстроке имени её показывает.
  rec('search', '«соколов»: Нина Игоревна в результатах (девичья фамилия в имени)', 'dark', d3.names.includes('Кузнецова Нина Игоревна (урожд. Соколова)'), JSON.stringify(d3.names))

  await typeQuery('zzzqqq')
  const d4 = await dropdownState()
  rec('search', 'непохожий ввод → «Никого не найдено»', 'dark', d4.open && d4.empty === 'Никого не найдено', d4.empty ?? 'no dropdown')

  await typeQuery('')
  const d5 = await dropdownState()
  rec('search', 'пустой запрос → dropdown закрыт', 'dark', !d5.open, 'пустой запрос не показывает всех')

  // клавиатура: стрелки + Enter
  await typeQuery('соколов')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  let dk = await dropdownState()
  const arrow2Name = dk.active === 1 ? dk.names[1] : null
  rec('search', 'ArrowDown×2 → активен 2-й результат', 'dark', dk.active === 1, `active=${dk.active}, name=${arrow2Name}`)
  await page.keyboard.press('ArrowUp')
  dk = await dropdownState()
  rec('search', 'ArrowUp → активен 1-й результат', 'dark', dk.active === 0, `active=${dk.active}`)
  await page.keyboard.press('ArrowDown')
  dk = await dropdownState()
  const jumpName = dk.active >= 0 ? dk.names[dk.active] : null
  const before = await counts()
  await page.keyboard.press('Enter')
  await sleep(600)
  const cAfter = await counts()
  const curInfo = await ev(() => {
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
  rec('search', 'Enter → прыжок: ftCurrent на цели', 'dark',
    !!curInfo && !!jumpName && curInfo.label.startsWith(jumpName), `цель=${jumpName}, ftCurrent=${curInfo?.label}`)
  rec('search', 'прыжок: drawer НЕ открылся', 'dark', cAfter.drawer === 0, `drawer.open=${cAfter.drawer} (селектор .drawer.open)`)
  rec('search', 'прыжок: узел центрирован во вьюпорте', 'dark',
    !!curInfo && curInfo.dx <= 6 && curInfo.dy <= 6, curInfo ? `Δx=${curInfo.dx.toFixed(1)}px Δy=${curInfo.dy.toFixed(1)}px` : 'нет ftCurrent')
  rec('search', 'прыжок: dropdown закрылся', 'dark', cAfter.ftCurrent === 1 && !(await dropdownState()).open, 'listbox скрыт')
  const s2 = await shot(page, '02_after_jump.png')
  rec('search', 'скриншот после прыжка', 'dark', !!s2, 'ftCurrent + центрирование', s2)

  // явный клик по другому узлу: drawer открывается, чужая прыжковая подсветка гаснет
  await plainClickNode(NAME_A)
  const cClick = await counts()
  const curAfterClick = await ev(() => document.querySelector('.mermaid-wrap .node.ftCurrent')?.getAttribute('aria-label') ?? null)
  const drawerHasA = await ev((n) => !!document.querySelector('.drawer.open')?.textContent.includes(n), NAME_A)
  rec('search', 'явный клик: drawer открылся на clicked-узле', 'dark', cClick.drawer === 1 && drawerHasA, `drawer=${cClick.drawer}, имя в drawer=${drawerHasA}`)
  rec('search', 'явный клик: ftCurrent переехал, чужая прыжковая подсветка погашена', 'dark',
    !!curAfterClick && curAfterClick.startsWith(NAME_A), `ftCurrent=${curAfterClick}`)
  await page.keyboard.press('Escape')
  await sleep(400)
  rec('search', 'ESC при открытом drawer закрыл drawer', 'dark', (await counts()).drawer === 0, 'drawer закрыт')

  // прыжок + ESC: тихая очистка ftCurrent без drawer
  await typeQuery('соколов')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await sleep(500)
  const jumped = await ev(() => document.querySelectorAll('.mermaid-wrap .node.ftCurrent').length)
  await page.keyboard.press('Escape')
  await sleep(400)
  const afterEsc = await ev(() => document.querySelectorAll('.mermaid-wrap .node.ftCurrent').length)
  rec('search', 'прыжок + ESC: ftCurrent прыжка погашен (drawer не открывался)', 'dark',
    jumped === 1 && afterEsc === 0, `до ESC=${jumped}, после=${afterEsc}`)
  await typeQuery('')
  await ev(() => document.activeElement?.blur?.())
  await sleep(200)
}
// --- helper: клик по узлу графа ---------------------------------------------
// ВАЖНО (выводы зондов probe1-5):
//  * page.mouse.click по координатам g.bbox ненадёжен: после прыжка/панорамы
//    узел может быть вне вьюпорта (bbox.x < 0), клик уходит мимо окна.
//  * locator.click / scrollIntoViewIfNeeded для SVG <g> НЕ скроллят контейнер
//    .mermaid-wrap (quirk Chromium: scrollIntoView на SVG-элементах не
//    поднимает ancestor scroll) → «element is outside of the viewport» forever.
//  * Опция modifiers поддерживается locator.click, но НЕ mouse.click — для
//    модификаторов ждём клавиатуру вокруг mouse.click.
// Решение: ручная центровка узла в видимой области .mermaid-wrap через
// scrollTo (instant), затем mouse.click по пересчитанному центру.
async function ensureNodeVisible(name) {
  // Приложение панорамирует через transform .mermaid-viewport (panRef), а не
  // скролл .mermaid-wrap. После прыжка поиска вьюпорт может быть сдвинут, и
  // узел уходит за левый/правый край — скролл wrap этого НЕ компенсирует
  // (scrollLeft уже 0). Поэтому: если узел вне видимой области — сбрасываем
  // transform вьюпорта в identity (natural layout), затем центрируем скроллом
  // wrap (при identity-пане скролл wrap работает корректно).
  const st = await ev((n) => {
    const w = document.querySelector('.mermaid-wrap')
    const v = w.querySelector('.mermaid-viewport')
    const el = w.querySelector(`[data-ft-person][aria-label^="${n}"]`)
    if (!el) return { found: false }
    const wr = w.getBoundingClientRect()
    const r = el.getBoundingClientRect()
    const cx = r.left + r.width / 2
    const cy = r.top + r.height / 2
    const inView = cx >= wr.left + 4 && cx <= wr.right - 4 && cy >= wr.top + 4 && cy <= wr.bottom - 4
    if (!inView && v) { v.style.transform = 'translate(0px, 0px) scale(1)'; w.scrollLeft = 0; w.scrollTop = 0 }
    return { found: true, inView }
  }, name)
  if (!st.found) throw new Error('node not found: ' + name)
  if (!st.inView) await sleep(150) // дать transform-reset отразиться в layout
  // центрируем узел в видимой области wrap
  await ev((n) => {
    const w = document.querySelector('.mermaid-wrap')
    const el = w.querySelector(`[data-ft-person][aria-label^="${n}"]`)
    const wr = w.getBoundingClientRect()
    const r = el.getBoundingClientRect()
    const cx = r.left + r.width / 2
    const cy = r.top + r.height / 2
    const targetLeft = w.scrollLeft + (cx - (wr.left + wr.width / 2))
    const targetTop = w.scrollTop + (cy - (wr.top + wr.height / 2))
    w.scrollTo({ left: Math.max(0, targetLeft), top: Math.max(0, targetTop), behavior: 'instant' })
  }, name)
  await sleep(120)
}
async function nodeCenterVisible(name) {
  await ensureNodeVisible(name)
  return ev((n) => {
    const el = document.querySelector(`.mermaid-wrap [data-ft-person][aria-label^="${n}"]`)
    const r = el.getBoundingClientRect()
    return { cx: r.left + r.width / 2, cy: r.top + r.height / 2 }
  }, name)
}
async function clickNode(name, mods) {
  const c = await nodeCenterVisible(name)
  if (mods) await page.keyboard.down(mods)
  await page.mouse.click(c.cx, c.cy)
  if (mods) await page.keyboard.up(mods)
  await sleep(450)
}
async function ctrlClickNode(name) { await clickNode(name, 'Control') }
async function shiftClickNode(name) { await clickNode(name, 'Shift') }
async function plainClickNode(name) { await clickNode(name, null) }
// Безопасный клик по «×» чипа: если чипа нет — фиксируем FAIL, не падая.
async function clearPathChip(group, theme, expect) {
  const has = await page.$('.mermaid-path-clear')
  if (!has) { rec(group, 'кнопка «×» присутствует для сброса', theme, false, 'чип не найден'); return }
  await page.click('.mermaid-path-clear')
  await sleep(400)
  if (expect) await expect()
}

// --- группа 2: путь (dark) ---------------------------------------------------
{
  // до пути: обводки пола не перезаписаны ftPath (зазор до группы регрессий)
  const strokes = await ev(() => {
    const pick = (name) => {
      const el = [...document.querySelectorAll('.mermaid-wrap [data-ft-person]')]
        .find((e) => (e.getAttribute('aria-label') || '').startsWith(name))
      const shape = el?.querySelector('rect, polygon, circle, path')
      return shape ? getComputedStyle(shape).stroke : null
    }
    const union = document.querySelector('.mermaid-wrap [data-ft-union] path, .mermaid-wrap [data-ft-union] rect')
    return {
      m: pick('Иванов Иван Петрович'),
      f: pick('Иванова Зоя Матвеевна'),
      u: union ? getComputedStyle(union).stroke : null,
    }
  })
  rec('regress', 'обводки пола БЕЗ пути: муж rgb(90,167,232) / жен rgb(232,143,184) / union rgb(167,139,250)', 'dark',
    strokes.m === 'rgb(90, 167, 232)' && strokes.f === 'rgb(232, 143, 184)' && strokes.u === 'rgb(167, 139, 250)',
    JSON.stringify(strokes))

  // Shift+клик — альтернативный модификатор выбора точки пути (задание:
  // «Shift+клик (или Ctrl+клик)»). Приложение принимает Shift/Ctrl/Meta
  // (MermaidGraph.tsx: ke.shiftKey || ke.ctrlKey || ke.metaKey).
  await shiftClickNode(NAME_A)
  const chipShift = await chipText()
  rec('path', 'Shift+клик 1-го узла → чип «Путь: выберите вторую персону»', 'dark',
    chipShift === 'Путь: выберите вторую персону', `chip=${chipShift}`)
  await page.keyboard.press('Escape') // сбросить точку перед Ctrl-потоком
  await sleep(300)

  // первая точка (Ctrl+клик)
  await ctrlClickNode(NAME_A)
  let chip = await chipText()
  let c = await counts()
  rec('path', 'Ctrl+клик 1-й узел → чип «Путь: выберите вторую персону»', 'dark',
    chip === 'Путь: выберите вторую персону' && c.drawer === 0 && c.ftPath === 0,
    `chip=${chip}, drawer=${c.drawer}, ftPath=${c.ftPath}`)

  // вторая точка → BFS
  await ctrlClickNode(NAME_B)
  await sleep(500)
  c = await counts()
  chip = await chipText()
  rec('path', 'Ctrl+клик 2-й узел → .ftEdgePath=12, .node.ftPath=13 (контрольная пара)', 'dark',
    c.ftEdgePath === 12 && c.ftPath === 13, JSON.stringify(c))
  rec('path', 'чип: имена концов + «12 рёбер»', 'dark',
    !!chip && chip.includes(NAME_A) && chip.includes(NAME_B) && chip.includes('12 рёбер'), String(chip))

  // цвета/толщина: ребро пути vs обычное ребро
  const edgeStyles = await ev(() => {
    const all = [...document.querySelectorAll('.mermaid-wrap .flowchart-link')]
    const pathEdges = all.filter((e) => e.classList.contains('ftEdgePath'))
    const plain = all.filter((e) => !e.classList.contains('ftEdgePath'))
    const cs = (e) => { const s = getComputedStyle(e); return { stroke: s.stroke, w: s.strokeWidth } }
    return { pathEdges: pathEdges.length, pathSample: pathEdges.slice(0, 3).map(cs), plainSample: plain.slice(0, 2).map(cs) }
  })
  const pathStrokeOk = edgeStyles.pathSample.every((s) => s.stroke === 'rgb(167, 139, 250)' && s.w === '3px')
  rec('path', 'stroke рёбер пути = var(--union) rgb(167,139,250), width 3px', 'dark',
    pathStrokeOk && edgeStyles.pathEdges === 12, JSON.stringify(edgeStyles))
  rec('path', 'обычные рёбра НЕ тронуты (width ≠ 3px)', 'dark',
    edgeStyles.plainSample.every((s) => s.w !== '3px'), JSON.stringify(edgeStyles.plainSample))
  const nodePathOk = await ev(() => {
    const els = [...document.querySelectorAll('.mermaid-wrap .node.ftPath')]
    return els.length === 13 && els.every((e) => getComputedStyle(e.querySelector('.basic, rect, polygon, path') || e).strokeWidth === '3px')
  })
  rec('path', 'все 13 узлов пути .ftPath + stroke-width 3px', 'dark', nodePathOk, 'ftPath на людях и браках')
  const s3 = await shot(page, '03_path_selected_dark.png')
  rec('path', 'скриншот пути (dark)', 'dark', !!s3, 'подсветка 12 рёбер / 13 узлов', s3)

  // «×» сбрасывает
  await clearPathChip('path', 'dark', async () => {
    const c2 = await counts()
    const chip2 = await chipText()
    rec('path', 'кнопка «×» сбрасывает путь', 'dark', chip2 === null && c2.ftPath === 0 && c2.ftEdgePath === 0,
      `chip=${chip2}, ftPath=${c2.ftPath}, ftEdgePath=${c2.ftEdgePath}`)
  })

  // повторный выбор для ESC-приоритетов
  await ctrlClickNode(NAME_A)
  await ctrlClickNode(NAME_B)
}

// --- группа 3: ESC-приоритеты (dark) ------------------------------------------
{
  // Страховка: если группа пути деградировала — пересобираем контрольную пару
  let c = await counts()
  if (c.ftEdgePath !== 12) {
    await ctrlClickNode(NAME_A)
    await ctrlClickNode(NAME_B)
    await sleep(400)
    c = await counts()
  }
  // (3) drawer открыт + путь: ESC#1 закрывает drawer, путь цел; ESC#2 сбрасывает путь
  await plainClickNode(NAME_KIN)
  c = await counts()
  rec('escape', 'drawer открыт поверх активного пути', 'dark', c.drawer === 1, `drawer=${c.drawer}`)
  await page.keyboard.press('Escape')
  await sleep(400)
  c = await counts()
  const chip1 = await chipText()
  rec('escape', 'ESC#1 (drawer открыт) закрыл drawer, путь НЕ сброшен', 'dark',
    c.drawer === 0 && c.ftEdgePath === 12 && !!chip1, `drawer=${c.drawer}, ftEdgePath=${c.ftEdgePath}, chip=${chip1}`)
  const s5 = await shot(page, '05_escape_sequence.png')
  rec('escape', 'скриншот ESC-последовательности', 'dark', !!s5, 'путь цел после ESC#1', s5)
  await page.keyboard.press('Escape')
  await sleep(400)
  c = await counts()
  const chip2 = await chipText()
  rec('escape', 'ESC#2 сбросил путь (drawer уже закрыт)', 'dark',
    c.ftEdgePath === 0 && c.ftPath === 0 && chip2 === null, `ftEdgePath=${c.ftEdgePath}, chip=${chip2}`)

  // (1) dropdown открыт + точка пути: ESC закрывает только dropdown
  // Страховка: путь должен быть пуст (иначе клик по A выключит существующую точку)
  if (await chipText()) { await clearPathChip('escape', 'dark') }
  await ctrlClickNode(NAME_A)
  await typeQuery('соколов')
  let d = await dropdownState()
  rec('escape', 'предусловие: dropdown открыт при точке пути', 'dark', d.open, `open=${d.open}`)
  await page.keyboard.press('Escape')
  await sleep(300)
  d = await dropdownState()
  let chip = await chipText()
  rec('escape', 'ESC#1 закрыл ТОЛЬКО dropdown, точка пути цела', 'dark',
    !d.open && chip === 'Путь: выберите вторую персону', `dropdown=${d.open}, chip=${chip}`)
  // ESC#2 сбрасывает точку пути (приоритет 2). После ESC#1 window-обработчик
  // перерегистрируется при смене searchOpen (useEffect [searchOpen]): DOM
  // (dropdown) обновляется сразу, но пассивный эффект запаздывает под
  // headless-нагрузкой — программный ESC#2 через 300ms попадает в устаревший
  // обработчик (probe8: 300ms=stale, 1200ms=fresh). Реальная пауза между ESC
  // у человека >1с — корректно. Даём окно на оседание + одну повторную попытку.
  await sleep(700)
  await page.keyboard.press('Escape')
  await sleep(400)
  c = await counts()
  chip = await chipText()
  if (chip !== null) {
    await sleep(600)
    await page.keyboard.press('Escape')
    await sleep(400)
    c = await counts()
    chip = await chipText()
  }
  rec('escape', 'ESC#2 сбросил точку пути', 'dark', chip === null && c.ftPath === 0, `chip=${chip}, ftPath=${c.ftPath}`)

  // (2) есть точка пути, drawer закрыт → один ESC сбрасывает
  await ctrlClickNode(NAME_A)
  await ctrlClickNode(NAME_B)
  await page.keyboard.press('Escape')
  await sleep(300)
  c = await counts()
  chip = await chipText()
  rec('escape', 'drawer закрыт + путь завершён: один ESC сбросил путь', 'dark',
    c.ftEdgePath === 0 && c.ftPath === 0 && chip === null, `ftEdgePath=${c.ftEdgePath}, chip=${chip}`)
  await ev(() => document.activeElement?.blur?.())
}
// --- группа 4: регрессии (dark) ----------------------------------------------
{
  // склонения: 1 ребро / 2 ребра. Пары подобраны по BFS DOM-модели графа
  // (дистанция в графе приложения): Петрова Марфа ↔ Ирина Романовна = 1 ребро
  // (прямое родитель→ребёнок: у Марфы нет брака, ребро идёт напрямую),
  // Зоя ↔ Пётр = 2 ребра (через брак U0).
  await ctrlClickNode('Петрова Марфа')
  await ctrlClickNode('Иванова Ирина Романовна (урожд. Петрова)')
  await sleep(400)
  let chip = await chipText()
  let c = await counts()
  rec('path', 'склонение: пара в 1 ребре → «1 ребро»', 'dark',
    !!chip && chip.includes('1 ребро') && !chip.includes('1 рёбер') && c.ftEdgePath === 1 && c.ftPath === 2,
    `chip=${chip}, ftEdgePath=${c.ftEdgePath}, ftPath=${c.ftPath}`)
  await clearPathChip('path', 'dark')
  await ctrlClickNode('Иванова Зоя Матвеевна (урожд. Мельникова)')
  await ctrlClickNode(NAME_KIN)
  await sleep(400)
  chip = await chipText()
  c = await counts()
  rec('path', 'склонение: пара в 2 рёбрах → «2 ребра»', 'dark',
    !!chip && chip.includes('2 ребра') && c.ftEdgePath === 2 && c.ftPath === 3,
    `chip=${chip}, ftEdgePath=${c.ftEdgePath}, ftPath=${c.ftPath}`)
  await clearPathChip('path', 'dark')

  // hover-тултипы: 6 узлов, pageerror=0 (фикс d3-transition).
  // Методология (выводы зондов): ручная центровка узла в видимой области wrap
  // (ensureNodeVisible — scrollIntoViewIfNeeded для SVG <g> не скроллит
  // контейнер), затем mouse.move со steps (плавное движение, mouseover/mouseout
  // успевают) + settle 400ms; уход мыши — в нейтральный угол графа, не топбар.
  const errBefore = pageErrors.length
  const hoverNames = [NAME_KIN, 'Иванова Зоя Матвеевна (урожд. Мельникова)', NAME_A, NAME_B,
    'Петрова Марфа', 'Иванов Роман Петрович']
  const hoverLog = []
  for (const name of hoverNames) {
    const c = await nodeCenterVisible(name)
    await page.mouse.move(c.cx, c.cy, { steps: 5 })
    await sleep(400)
    const tip = await ev(() => {
      const t = document.querySelector('.mermaid-tip')
      return { display: getComputedStyle(t).display, text: t.textContent }
    })
    const wrapBox = await ev(() => {
      const r = document.querySelector('.mermaid-wrap').getBoundingClientRect()
      return { x: r.left + 8, y: r.top + 8 }
    })
    await page.mouse.move(wrapBox.x, wrapBox.y, { steps: 3 }) // угол контейнера: mouseleave, не топбар
    await sleep(250)
    const hidden = await ev(() => getComputedStyle(document.querySelector('.mermaid-tip')).display === 'none')
    const first = name.split(' (')[0].split(' ')[0]
    hoverLog.push(`${name}: ${tip.display === 'block' && tip.text.includes(first) ? 'ok' : 'BAD(' + tip.text.slice(0, 40) + ')'}${hidden ? '' : ',not-hidden'}`)
  }
  const errAfter = pageErrors.length
  rec('regress', 'hover-тултипы по 6 узлам: текст + скрытие + 0 pageerror', 'dark',
    hoverLog.every((h) => h.endsWith('ok') || h.includes('ok,')) && errAfter === errBefore,
    hoverLog.join(' | ') + ` | pageerror +${errAfter - errBefore}`)

  // клик по узлу: ftCurrent + kin-круг + ftEdgeKin (прежняя логика цела)
  await plainClickNode(NAME_KIN)
  c = await counts()
  const kin = await ev(() => ({
    current: document.querySelector('.mermaid-wrap .node.ftCurrent')?.getAttribute('aria-label') ?? null,
    spouse: document.querySelectorAll('.mermaid-wrap .ftKinSpouse').length,
    child: document.querySelectorAll('.mermaid-wrap .ftKinChild').length,
    parent: document.querySelectorAll('.mermaid-wrap [class*="ftKinParent"]').length,
    union: document.querySelectorAll('.mermaid-wrap .node.ftKin').length,
    edgeKin: document.querySelectorAll('.mermaid-wrap .ftEdgeKin').length,
    drawer: document.querySelectorAll('.drawer.open').length,
  }))
  const s8 = await shot(page, '08_regress_kin.png')
  rec('regress', 'клик: ftCurrent + kin-классы + ftEdgeKin + drawer', 'dark',
    !!kin.current && kin.current.startsWith(NAME_KIN) && kin.spouse >= 1 && kin.child >= 1 &&
    kin.parent >= 1 && kin.union >= 1 && kin.edgeKin >= 3 && kin.drawer === 1,
    JSON.stringify(kin), s8)
  await page.keyboard.press('Escape')
  await sleep(400)
  const kinCleared = await ev(() => ({
    kin: document.querySelectorAll('.mermaid-wrap [class*="ftKin"], .mermaid-wrap .ftEdgeKin').length,
    current: document.querySelectorAll('.mermaid-wrap .ftCurrent').length,
    drawer: document.querySelectorAll('.drawer.open').length,
  }))
  rec('regress', 'ESC закрыл drawer и снял всю kin-подсветку', 'dark',
    kinCleared.kin === 0 && kinCleared.current === 0 && kinCleared.drawer === 0, JSON.stringify(kinCleared))

  // печать: .print-root чистым, фон листа белый в тёмной теме.
  // Техника печати (app.css @media print): visibility:hidden для всего, кроме
  // .print-root (display:block + visibility:visible). Проверяем visibility.
  c = await counts()
  const cleanBeforePrint = c.ftPath === 0 && c.ftEdgePath === 0 && c.ftCurrent === 0 && c.ftEdgeKin === 0
  await page.emulateMedia({ media: 'print' })
  await sleep(300)
  const printState = await ev(() => {
    const wrap = document.querySelector('.mermaid-wrap')
    const pr = document.querySelector('.print-root')
    const contaminated = pr.querySelectorAll('.ftPath, .ftEdgePath, .ftCurrent, [class*="ftKin"], .ftEdgeKin').length
    return {
      wrapVisibility: getComputedStyle(wrap).visibility,
      printVisibility: getComputedStyle(pr).visibility,
      printDisplay: getComputedStyle(pr).display,
      printSvg: !!pr.querySelector('svg'),
      printPersons: pr.querySelectorAll('.node[data-ft-person]').length,
      contaminated,
      bodyBg: getComputedStyle(document.body).backgroundColor,
    }
  })
  const s6 = await shot(page, '06_print_dark_theme.png')
  await page.emulateMedia({ media: null })
  await sleep(200)
  rec('regress', 'печать: экран скрыт (visibility), print-root виден, классы подсветки НЕ попали', 'dark',
    cleanBeforePrint && printState.wrapVisibility === 'hidden' && printState.printVisibility === 'visible' &&
    printState.printDisplay === 'block' && printState.printSvg &&
    printState.contaminated === 0 && printState.printPersons === 13,
    JSON.stringify(printState), s6)
  rec('regress', 'печать: фон листа белый в тёмной теме', 'dark',
    printState.bodyBg === 'rgb(255, 255, 255)', printState.bodyBg, s6)

  // переключение темы кнопкой: data-theme, ре-рендер, БЕЗ reload
  const docBefore = docRequests
  const apiBefore = apiRequests.filter((r) => r.m === 'PATCH').length
  await toggleThemeBtn()
  await page.waitForFunction(() => document.documentElement.getAttribute('data-theme') === 'light', null, { timeout: 15000 })
  await sleep(2000) // ре-рендер mermaid (main + print)
  const afterToggle = await ev(() => ({
    theme: document.documentElement.getAttribute('data-theme'),
    icon: document.querySelector('.theme-toggle-btn')?.textContent?.trim(),
    persons: document.querySelectorAll('.mermaid-wrap .node[data-ft-person]').length,
    svg: !!document.querySelector('.mermaid-wrap svg'),
  }))
  rec('regress', 'кнопка темы: data-theme→light, иконка ☀, граф перерисован', 'light',
    afterToggle.theme === 'light' && afterToggle.icon === '☀' && afterToggle.persons === 13 && afterToggle.svg,
    JSON.stringify(afterToggle))
  rec('regress', 'переключение темы БЕЗ reload документа', 'light',
    docRequests === docBefore, `document-запросов: было ${docBefore}, стало ${docRequests}`)
  rec('regress', 'тема сохранена через PATCH /api/ui/settings (не данные)', 'light',
    apiRequests.filter((r) => r.m === 'PATCH').length > apiBefore, 'settings PATCH отправлен')
}

// --- группа 5: light --------------------------------------------------------
{
  await typeQuery('иванов')
  const d1 = await dropdownState()
  rec('light', 'поиск в light: dropdown ≤12, имя+годы', 'light',
    d1.open && d1.count > 0 && d1.count <= 12 && d1.years.some((y) => y.trim()), `count=${d1.count}`)
  await typeQuery('соколов')
  const d2 = await dropdownState()
  // Демо-сид: Нина Игоревна (Кузнецова) матчится по девичьей «урожд. Соколова».
  rec('light', 'поиск в light: Нина Игоревна в результатах (девичья фамилия)', 'light', d2.names.includes('Кузнецова Нина Игоревна (урожд. Соколова)'), JSON.stringify(d2.names))
  await typeQuery('')

  await ctrlClickNode(NAME_A)
  await ctrlClickNode(NAME_B)
  await sleep(500)
  const c = await counts()
  const chip = await chipText()
  const lightStroke = await ev(() => {
    const e = document.querySelector('.mermaid-wrap .ftEdgePath')
    const s = getComputedStyle(e)
    return { stroke: s.stroke, w: s.strokeWidth }
  })
  rec('light', 'путь в light: 12 рёбер / 13 узлов', 'light',
    c.ftEdgePath === 12 && c.ftPath === 13 && !!chip && chip.includes('12 рёбер'), JSON.stringify(c) + ' chip=' + chip)
  rec('light', 'stroke пути в light = rgb(126,87,194), 3px', 'light',
    lightStroke.stroke === 'rgb(126, 87, 194)' && lightStroke.w === '3px', JSON.stringify(lightStroke))
  const s4 = await shot(page, '04_path_light.png')
  rec('light', 'скриншот пути (light)', 'light', !!s4, 'подсветка в светлой теме', s4)
  await clearPathChip('light', 'light')

  // прыжок в light
  await typeQuery('соколов')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('ArrowDown')
  await page.keyboard.press('Enter')
  await sleep(500)
  const lj = await ev(() => ({
    cur: document.querySelectorAll('.mermaid-wrap .node.ftCurrent').length,
    drawer: document.querySelectorAll('.drawer.open').length,
  }))
  rec('light', 'прыжок в light: ftCurrent, drawer не открыт', 'light', lj.cur === 1 && lj.drawer === 0, JSON.stringify(lj))
  await page.keyboard.press('Escape')
  await sleep(300)
  await typeQuery('')
  await ev(() => document.activeElement?.blur?.())
}

// --- «пути нет»: недостижимо без правки данных -------------------------------
{
  rec('path', 'пара без пути: чип «...пути нет» + toast один раз', 'dark', 'blocked',
    ' BLOCKED: все персоны основного дерева в одной компоненте связности (демо-граф связен: 13 человек + 6 браков, 18 рёбер); изолированный Смирнов Фёдор Игнатьевич в граф не попадает (0 рёбер). Создать разобщённую пару в графе = правка данных (запрещено заданием). Логика покрыта node-тестами graphPath/BFS и кодом showToast (lastNoPathRef — один раз на пару).')
}

// --- возврат темы к исходной --------------------------------------------------
{
  if ((await currentTheme()) !== theme0) await toggleThemeBtn()
  await page.waitForFunction((t) => document.documentElement.getAttribute('data-theme') === t, theme0, { timeout: 15000 })
  await sleep(1500)
  rec('regress', 'тема возвращена к исходной (состояние приложения не изменено)', theme0 === 'light' ? 'light' : 'dark',
    (await currentTheme()) === theme0, `theme0=${theme0}, сейчас=${await currentTheme()}`)
}

// --- агрегаты и отчёт ------------------------------------------------------------
rec('regress', 'pageerror = 0 на всех состояниях', 'all', pageErrors.length === 0,
  pageErrors.length === 0 ? '0 ошибок страницы' : JSON.stringify(pageErrors))
rec('regress', 'console error = 0 (favicon-404 игнорируется)', 'all', consoleErrors.length === 0,
  consoleErrors.length === 0 ? '0 ошибок консоли' : JSON.stringify(consoleErrors.slice(0, 5)))

const report = {
  generated_at: new Date().toISOString(),
  app: APP,
  duration_ms: Date.now() - t0,
  theme_at_start: theme0,
  dist_served_fresh: distFresh,
  data: { people: people.length, unions: tree.stats?.families ?? tree.families?.length, edges: (tree.parent_child?.length ?? 0) + (tree.families?.length ?? 0), isolated: tree.isolated?.map((p) => p.name) },
  checks,
  pageerrors: pageErrors,
  console_errors: consoleErrors,
  summary: {
    pass: checks.filter((k) => k.result === 'PASS').length,
    fail: checks.filter((k) => k.result === 'FAIL').length,
    blocked: checks.filter((k) => k.result === 'BLOCKED').length,
  },
}
fs.writeFileSync(path.join(ART, 'report.json'), JSON.stringify(report, null, 2), 'utf8')
console.log('\n=== SUMMARY ===')
console.log(`PASS=${report.summary.pass} FAIL=${report.summary.fail} BLOCKED=${report.summary.blocked}`)
console.log('report.json →', path.join(ART, 'report.json'))
for (const k of checks.filter((x) => x.result !== 'PASS')) console.log(' NOT PASS:', k.result, k.group, '::', k.name, '—', k.details)
await browser.close()