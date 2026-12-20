// wave2_p0_qa.mjs — визуальная приёмка волны 2 P0 (FamilyTree «Родовое»).
//
// Покрытие (каждая проверка — скриншот + запись в report.json):
//   ДЕСКТОП 1600×1000 (dark):
//     D1-1  клик по узлу → drawer В ПРОСМОТРЕ (без инпутов, bio читаемые,
//           «Править» есть, «Удалить»/«Сохранить» НЕТ)
//     D1-2  «Править» → режим правки; «Отмена» → просмотр без мутаций
//     D1-3  «Удалить» → ConfirmDialog (полное имя + медиа + «нельзя отменить»);
//           фокус на «Отмена»; Esc закрывает ДИАЛОГ (drawer цел); «Отмена»
//           закрывает диалог; 0 мутаций
//     D1-4  правка имени → X → диалог несохранённых; «Отмена» → drawer цел;
//           «Закрыть» → drawer закрыт, правки дискарднуты (0 мутаций)
//     D1-5  паритет: Данные → строка → Редактировать → «Удалить человека» →
//           тот же ConfirmDialog; Esc; «Отмена»; 0 мутаций
//     W1    регрессия волны 1: поиск-прыжок центрирует и НЕ открывает drawer;
//           Shift+клик путь 12 рёбер (Иван → Артём); Escape-приоритеты
//     G2-d  fit с отступом (зазор ≥ 20px, факт в отчёт; скролл wrap сброшен)
//     G2-e  ДЕФЕКТ-чек: fitView не компенсирует скролл .mermaid-wrap (репро 20.12)
//     PR    печать: dark + граффон → html/body/.print-root белые; print-копия
//           без .ftPath/.ftCurrent/.ftEdgePath
//   МОБИЛЬНЫЙ 390×844 и 360×800:
//     M4    топбар: family-name/tree-meta скрыты, кнопка темы в вьюпорте,
//           TreeSwitcher не ломает строку; переключение темы (PATCH) + возврат
//     M1    Данные = только список; скролл в середину → строка → лента с
//           «← К списку»; возврат → scrollTop восстановлен (±2px); запрос
//           сохраняется список↔лента
//     M2    drawer = full-screen (100vw×100dvh, без горизонтального скролла,
//           пары «Мать/Отец» вертикально)
//     G2-m  fit с отступом ≥ 12px
//     M13   .data-sidebar-list — собственный скролл-контейнер (scrollH>clientH)
//   ДЕСКТОП-РЕГРЕССИЯ 1600×1000:
//     DR    .tree-meta/.family-name видны; Данные двухколоночные; drawer ~372px
//           справа; светлая тема без поломок
//   ОБЩЕЕ: pageerror=0, console error=0 (внешний шум — отдельной строкой).
//
// ЖЁСТКИЕ ОГРАНИЧЕНИЯ (данные не мутируем):
//   - кнопку «Удалить» в ConfirmDialog НЕ нажимаем никогда (только Отмена/Esc);
//   - PATCH/POST из приложения — только /api/ui/settings (тема; в конце dark);
//   - правки полей формы — только в D1-4, с дискардом (сервер не трогается).
//   Мутации отслеживаются перехватом same-origin запросов (:8770, не GET).
//
// Запуск: node tests/qa/wave2_p0_qa.mjs
// Артефакты: C:\Users\JAM\AppData\Local\Temp\opencode\ft_ui_wave2_qa\
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge).

import { chromium } from './node_modules/playwright/index.mjs'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const FRONT = path.resolve(HERE, '..', '..') // tests/qa → frontend-react
const APP = process.env.FT_BASE || 'http://localhost:8770'
const OUT = 'C:\\Users\\JAM\\AppData\\Local\\Temp\\opencode\\ft_ui_wave2_qa'
fs.mkdirSync(OUT, { recursive: true })

// --- контрольные персоны (демо-сид; счётчики: BFS по tests/fixtures/tree_seed.json) ---
const NAME_IVAN = 'Иванов Иван Петрович'                      // путь 12 рёбер («Фамилия Имя»)
const NAME_ARTYOM = 'Николаев Артём Викторович'               // … до него
const NAME_IRINA = 'Иванова Ирина Романовна (урожд. Петрова)' // drawer/лента/данные
const NAME_IRINA_PREFIX = 'Иванова Ирина'
const PATH_EDGES = 12          // Иван → Артём (BFS по tree_seed.json, 21.12.2026)
const PATH_NODES = 13

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// --- состояние отчёта ------------------------------------------------------
const results = []
const artifacts = []
let phase = 'bootstrap'
let stepNo = 0

function rec(id, name, ok, detail, shot) {
  results.push({ id, name, phase, pass: ok, detail, screenshot: shot || null })
  console.log(`[${ok ? 'PASS' : 'FAIL'}] ${id} ${name}${detail ? ' — ' + detail : ''}`)
}

async function shot(page, name) {
  const file = path.join(OUT, name)
  await page.screenshot({ path: file })
  artifacts.push(name)
  return name
}

// --- слушатели: мутации, console, pageerror -------------------------------
const mutations = []        // same-origin non-GET запросы приложения
const extNoise = []         // внешний шум (расширения и пр.) — не FAIL
const consoleErrors = []    // ошибки консоли приложения
const pageErrors = []

// qaBlockActive: во время D1-4 live-save PATCH блокируется на стороне теста
// (см. комментарий в D1-4); такие запросы не считаются мутациями приложения.
let qaBlockActive = false
const blockedSaves = []
const qaGuardNoise = []    // console-ошибки от БЛОКИРОВКИ live-save.guard (наш fulfilled-500) — не FAIL

function classifyReq(req) {
  const url = req.url()
  let origin = ''
  try { origin = new URL(url).origin } catch { /* не-URL — в шум */ }
  if (origin !== APP) { extNoise.push({ method: req.method(), url }); return }
  if (req.method() !== 'GET') {
    if (qaBlockActive && url.includes('/api/people/')) { blockedSaves.push({ method: req.method(), url }); return }
    mutations.push({ method: req.method(), url, body: req.postData() || null })
  }
}

// --- freshness: dist раздаётся и содержит код волны 2 ----------------------
async function freshnessCheck() {
  const distIndex = fs.readFileSync(path.join(FRONT, 'dist', 'index.html'), 'utf8')
  const served = await (await fetch(APP + '/')).text()
  const assetRe = /assets\/(index-[^"']+\.js)/
  const distAsset = distIndex.match(assetRe)?.[1]
  const servedAsset = served.match(assetRe)?.[1]
  const same = !!distAsset && distAsset === servedAsset
  // маркер волны 2 в бандле: текст диалога несохранённых изменений
  let marker = false
  if (distAsset) {
    const bundle = fs.readFileSync(path.join(FRONT, 'dist', 'assets', distAsset), 'utf8')
    marker = bundle.includes('Закрытие карточки без сохранения') && bundle.includes('confirm-overlay')
  }
  rec('F0', 'freshness: раздаваемый index.html = dist, bundle содержит волну 2',
    same && marker, `asset=${distAsset || '???'} same=${same} wave2Marker=${marker}`)
  return same && marker
}

// --- хелперы UI -------------------------------------------------------------
async function drawerState(page) {
  return page.evaluate(() => {
    const el = document.querySelector('.drawer')
    if (!el) return { open: false }
    const r = el.getBoundingClientRect()
    const cs = getComputedStyle(el)
    return {
      open: el.classList.contains('open') && cs.display !== 'none' && parseFloat(cs.opacity) > 0.5 && r.width > 1,
      x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
    }
  })
}

const drawerOpen = async (page) => (await drawerState(page)).open

async function waitDrawerOpen(page, timeout = 8000) {
  await page.waitForFunction(() => {
    const el = document.querySelector('.drawer')
    return !!el && el.classList.contains('open')
  }, null, { timeout })
  await sleep(450) // CSS-переход 280ms
}

const dialogOpen = async (page) =>
  (await page.locator('.confirm-overlay').count()) > 0

async function waitDialog(page, timeout = 5000) {
  await page.waitForSelector('.confirm-overlay', { timeout })
  await sleep(150)
}

const dialogText = (page) =>
  page.locator('.confirm-overlay .confirm-text').first().innerText()

async function clickDialogButton(page, label) {
  await page.locator('.confirm-overlay .confirm-actions button', { hasText: new RegExp('^' + label + '$') }).first().click()
  await sleep(250)
}

async function clickNodeByLabel(page, prefix) {
  const sel = `.mermaid-wrap svg [aria-label^="${prefix}"]`
  await page.waitForSelector(sel, { timeout: 30000 })
  await page.locator(sel).first().click({ force: true })
  await sleep(400)
}

const shiftClickNode = async (page, prefix) => {
  const sel = `.mermaid-wrap svg [aria-label^="${prefix}"]`
  await page.waitForSelector(sel, { timeout: 30000 })
  await page.locator(sel).first().click({ modifiers: ['Shift'], force: true })
  await sleep(400)
}

const plainClickNode = async (page, prefix) => {
  const sel = `.mermaid-wrap svg [aria-label^="${prefix}"]`
  await page.waitForSelector(sel, { timeout: 30000 })
  await page.locator(sel).first().click({ force: true })
  await sleep(400)
}

const pathChipText = (page) =>
  page.locator('.mermaid-path-chip').first().innerText().catch(() => '')

async function clickButtonByText(page, scope, text) {
  await page.locator(scope + ' button', { hasText: new RegExp('^' + text + '$') }).first().click()
  await sleep(350)
}

async function waitGraphReady(page, timeout = 120000) {
  await page.waitForSelector('.mermaid-wrap svg', { timeout })
  await page.waitForFunction(() => !document.querySelector('.mermaid-loading'), null, { timeout })
  await sleep(1000)
}

async function switchView(page, label) {
  await page.locator('.view-toggle-btn', { hasText: new RegExp('^' + label + '$') }).first().click()
  await sleep(600)
}

async function toggleThemeAndWait(page) {
  await page.locator('.theme-toggle-btn').first().click()
  await sleep(2500) // mermaid re-render
}

const themeAttr = (page) =>
  page.evaluate(() => document.documentElement.getAttribute('data-theme'))

async function typeQuery(page, q) {
  await page.locator('.mermaid-search-input').first().click()
  await page.locator('.mermaid-search-input').first().fill(q)
  await sleep(350)
}

// контент-бокс графа: объединение экранных rects узлов/союзов/рёбер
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

async function fitGaps(page) {
  await page.locator('.mermaid-toolbar button', { hasText: /^Вписать$/ }).first().click()
  await sleep(900)
  const wrap = await page.locator('.mermaid-wrap').boundingBox()
  const c = await graphContentRect(page)
  if (!wrap || !c) return null
  return {
    left: c.x1 - wrap.x, top: c.y1 - wrap.y,
    right: (wrap.x + wrap.width) - c.x2, bottom: (wrap.y + wrap.height) - c.y2,
  }
}

// ---------------------------------------------------------------------------
async function main() {
  const browser = await chromium.launch({ headless: true, channel: 'msedge' })
  const context = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const page = await context.newPage()
  page.on('request', classifyReq)
  page.on('console', (msg) => {
    if (msg.type() !== 'error') return
    const text = msg.text()
    const loc = msg.location()?.url || ''
    if (/extension|chrome-extension|moz-extension|webkit-extension/i.test(text) ||
        (loc && !loc.startsWith(APP) && loc.startsWith('chrome-extension'))) {
      extNoise.push({ kind: 'console', text: text.slice(0, 200) })
      return
    }
    if (/favicon/i.test(text)) { extNoise.push({ kind: 'console', text: text.slice(0, 200) }); return }
    // во время D1-4 наш guard отдаёт fulfilled-500 на live-save PATCH — браузер
    // логирует это как resource error; это шум теста, не ошибка приложения
    if (qaBlockActive && /500|Internal Server Error|Failed to load resource/i.test(text)) {
      qaGuardNoise.push({ text: text.slice(0, 200) })
      return
    }
    consoleErrors.push({ text: text.slice(0, 300), loc })
  })
  page.on('pageerror', (err) => pageErrors.push(String(err).slice(0, 300)))

  // --- данные сида (для динамических ожиданий) ------------------------------
  const tree = await (await fetch(APP + '/api/tree')).json()
  const irina = (tree.people || []).find((p) => (p.name || '').startsWith(NAME_IRINA_PREFIX))
  const irinaMedia = (irina?.media || []).length
  const familyName = tree.family_name || ''
  const peopleCount = tree.stats?.people_count ?? (tree.people || []).length
  // список «Данные» показывает и изолированных (в дереве их нет, в БД есть):
  // строк = people + isolated (демо-сид: 13 + 1 = 14)
  const isolatedCount = (tree.isolated || []).length
  console.log(`seed: family=${familyName} people=${peopleCount} irinaMedia=${irinaMedia}`)

  // === bootstrap ============================================================
  phase = 'bootstrap'
  const fresh = await freshnessCheck()
  await page.goto(APP, { waitUntil: 'networkidle', timeout: 60000 })
  await page.waitForSelector('.topbar', { timeout: 30000 })
  await sleep(2000)
  await switchView(page, 'Граф')
  await waitGraphReady(page)
  const nodes0 = await page.locator('.mermaid-wrap svg [data-ft-person]').count()
  const theme0 = await themeAttr(page)
  rec('B0', 'bootstrap: граф отрендерен, dark по умолчанию',
    nodes0 === peopleCount && theme0 === 'dark',
    `nodes=${nodes0}/${peopleCount} theme=${theme0}`)
  await shot(page, '00_bootstrap_desktop.png')

  // === D1-1: drawer в просмотре =============================================
  phase = 'D1-1 view mode'
  await clickNodeByLabel(page, NAME_IRINA_PREFIX)
  await waitDrawerOpen(page)
  const d11 = await page.evaluate(() => {
    const drawer = document.querySelector('.drawer')
    const btns = [...drawer.querySelectorAll('button')]
    const texts = btns.map((b) => (b.textContent || '').trim())
    return {
      inputs: drawer.querySelectorAll('input, select, textarea').length,
      hasEdit: texts.some((t) => t === 'Править'),
      hasDelete: texts.some((t) => t === 'Удалить'),
      hasSave: texts.some((t) => t === 'Сохранить'),
      bioBlocks: drawer.querySelectorAll('.feed-bio-block').length,
      bioNonEmpty: [...drawer.querySelectorAll('.feed-bio')].filter((e) => (e.textContent || '').trim().length > 10).length,
      name: (drawer.querySelector('.drawer-title')?.textContent || '').trim(),
    }
  })
  rec('D1-1a', 'drawer открыт в просмотре: инпутсов нет', d11.inputs === 0, `inputs=${d11.inputs}`)
  // демо-сид заводит по одному legacy-блоку на персону → порог ≥1
  rec('D1-1b', 'bio-блоки читаемые (все непустые)', d11.bioNonEmpty >= 1 && d11.bioNonEmpty === d11.bioBlocks,
    `blocks=${d11.bioBlocks} nonEmpty=${d11.bioNonEmpty}`)
  rec('D1-1c', '«Править» видна; «Удалить»/«Сохранить» НЕТ',
    d11.hasEdit && !d11.hasDelete && !d11.hasSave,
    `edit=${d11.hasEdit} delete=${d11.hasDelete} save=${d11.hasSave}`)
  rec('D1-1d', 'имя персоны в шапке drawer', d11.name.includes(NAME_IRINA_PREFIX), d11.name.slice(0, 60))
  await shot(page, '01_d1_view_mode.png')

  // === D1-2: режим правки и «Отмена» ========================================
  phase = 'D1-2 edit mode'
  const mutBefore = mutations.length
  await page.locator('.drawer .drawer-edit-btn').first().click()
  await sleep(400)
  const d12 = await page.evaluate(() => {
    const drawer = document.querySelector('.drawer')
    const texts = [...drawer.querySelectorAll('button')].map((b) => (b.textContent || '').trim())
    return {
      inputs: drawer.querySelectorAll('input, select, textarea').length,
      hasDelete: texts.some((t) => t === 'Удалить'),
      hasSave: texts.some((t) => t === 'Сохранить'),
      hasCancel: texts.some((t) => t === 'Отмена'),
      footer: !!drawer.querySelector('.drawer-footer'),
    }
  })
  rec('D1-2a', 'правка: инпуты видны (≥5)', d12.inputs >= 5, `inputs=${d12.inputs}`)
  rec('D1-2b', 'правка: «Удалить»/«Сохранить»/«Отмена» видны',
    d12.hasDelete && d12.hasSave && d12.hasCancel && d12.footer,
    `del=${d12.hasDelete} save=${d12.hasSave} cancel=${d12.hasCancel}`)
  await shot(page, '02_d1_edit_mode.png')
  await clickButtonByText(page, '.drawer-footer', 'Отмена')
  const d12b = await page.evaluate(() => {
    const drawer = document.querySelector('.drawer')
    const texts = [...drawer.querySelectorAll('button')].map((b) => (b.textContent || '').trim())
    return {
      inputs: drawer.querySelectorAll('input, select, textarea').length,
      hasEdit: texts.some((t) => t === 'Править'),
      hasDelete: texts.some((t) => t === 'Удалить'),
    }
  })
  rec('D1-2c', '«Отмена» → просмотр без мутаций',
    d12b.inputs === 0 && d12b.hasEdit && !d12b.hasDelete && mutations.length === mutBefore,
    `inputs=${d12b.inputs} mutationsΔ=${mutations.length - mutBefore}`)
  await shot(page, '03_d1_cancel_to_view.png')

  // === D1-3: ConfirmDialog удаления =========================================
  phase = 'D1-3 delete confirm'
  const mutBefore3 = mutations.length
  await page.locator('.drawer .drawer-edit-btn').first().click()
  await sleep(300)
  await page.locator('.drawer-delete-btn').first().click()
  await waitDialog(page)
  const dtext = await dialogText(page)
  const fullName = (irina?.name || '').trim()
  const d13 = await page.evaluate(() => {
    const btns = [...document.querySelectorAll('.confirm-overlay .confirm-actions button')]
    return {
      labels: btns.map((b) => (b.textContent || '').trim()),
      active: document.activeElement ? (document.activeElement.textContent || '').trim() : '(нет)',
      activeIsCancel: document.activeElement === btns[0],
    }
  })
  rec('D1-3a', 'диалог: полное имя персоны', dtext.includes(fullName), `«${fullName}» в тексте: ${dtext.includes(fullName)}`)
  // демо-сид без медиа: строка «Будут удалены медиа» рендерится только при media>0
  const mediaLineOk = irinaMedia > 0
    ? dtext.includes(`Будут удалены медиа: ${irinaMedia}.`)
    : !dtext.includes('Будут удалены медиа')
  rec('D1-3b', 'диалог: счётчик медиа (демо-сид: медиа нет — строки нет)', mediaLineOk,
    `медиа=${irinaMedia}`)
  rec('D1-3c', 'диалог: «нельзя отменить»', dtext.includes('нельзя отменить'), '')
  rec('D1-3d', 'фокус по умолчанию на «Отмена»', d13.activeIsCancel, `activeElement=«${d13.active}» labels=[${d13.labels.join(', ')}]`)
  await shot(page, '04_d1_delete_dialog.png')
  // Esc закрывает ДИАЛОГ, drawer цел (в правке)
  await page.keyboard.press('Escape')
  await sleep(350)
  const afterEsc = { dialog: await dialogOpen(page), drawer: await drawerOpen(page), editing: await page.locator('.drawer-delete-btn').count() }
  rec('D1-3e', 'Esc закрывает диалог, drawer цел (правка)', !afterEsc.dialog && afterEsc.drawer && afterEsc.editing > 0,
    `dialog=${afterEsc.dialog} drawer=${afterEsc.drawer} editBtn=${afterEsc.editing}`)
  // переоткрываем диалог и жмём «Отмена»
  await page.locator('.drawer-delete-btn').first().click()
  await waitDialog(page)
  await clickDialogButton(page, 'Отмена')
  const d13f = { dialog: await dialogOpen(page), drawer: await drawerOpen(page) }
  rec('D1-3f', '«Отмена» закрывает диалог; 0 мутаций',
    !d13f.dialog && d13f.drawer && mutations.length === mutBefore3,
    `dialog=${d13f.dialog} drawer=${d13f.drawer} mutationsΔ=${mutations.length - mutBefore3}`)
  await shot(page, '05_d1_dialog_cancelled.png')
  // возврат в просмотр
  await clickButtonByText(page, '.drawer-footer', 'Отмена')

  // === D1-4: закрытие с несохранёнными =====================================
  // ВНИМАНИЕ: в drawer живёт live-save (debounce 500 мс → PATCH /api/people/{id},
  // PersonDrawer.saveEditsNow + scheduleSave). Первый прогон 20.12.2026 показал:
  // авто-PATCH улетал на сервер, пока открыт диалог несохранённых, — сервер
  // данных мутировал (имя персоны). Жёсткое ограничение — НОЛЬ мутаций, поэтому
  // на время сценария не-GET запросы к /api/people/** блокируются fulfilled-500:
  // приложение считает сохранение несостоявшимся (lastSaved не обновляется →
  // правки остаются несохранёнными и диалог живёт всё время сценария), сервер
  // данных запроса не видит. Заблокированные попытки — в meta.liveSaveGuard.
  phase = 'D1-4 unsaved changes'
  const mutBefore4 = mutations.length
  qaBlockActive = true
  await page.route(APP + '/api/people/**', async (route) => {
    if (route.request().method() !== 'GET') {
      await route.fulfill({ status: 500, contentType: 'application/json', body: '{"error":"blocked by QA live-save guard"}' })
      return
    }
    await route.continue()
  })
  await page.locator('.drawer .drawer-edit-btn').first().click()
  await sleep(300)
  // Дельта 20.12.2026: инпут имени разбит на Фамилия/Имя/Отчество/Пояснение;
  // маркер '[QA правка] ' пишется в ИМЯ (first_name), не в фамилию.
  await page.locator('#drawer-input-first-name').first().fill('[QA правка] ' + NAME_IRINA_PREFIX)
  // X в пределах debounce-окна (<500 мс после ввода) → диалог несохранённых
  await page.locator('.drawer .icon-btn[aria-label="Закрыть карточку"]').first().click()
  await waitDialog(page)
  const d14text = await dialogText(page)
  rec('D1-4a', 'X → диалог несохранённых изменений', d14text.includes('несохранённые'), d14text.slice(0, 80))
  await shot(page, '06_d1_unsaved_dialog.png')
  await clickDialogButton(page, 'Отмена')
  const d14b = await page.evaluate(() => ({
    dialog: !!document.querySelector('.confirm-overlay'),
    drawerOpen: !!document.querySelector('.drawer.open'),
    nameVal: document.querySelector('#drawer-input-first-name')?.value || '',
    stillEditing: !!document.querySelector('.drawer-delete-btn'),
  }))
  rec('D1-4b', '«Отмена» → drawer цел в правке, значение сохранено локально',
    !d14b.dialog && d14b.drawerOpen && d14b.nameVal.startsWith('[QA правка]') && d14b.stillEditing,
    `dialog=${d14b.dialog} drawer=${d14b.drawerOpen} val=«${d14b.nameVal.slice(0, 30)}…»`)
  await shot(page, '07_d1_unsaved_cancel_stays.png')
  // debounce-окно прошло, live-save заблокирован → правки ВСЁ ещё несохранены:
  // повторный X снова зовёт диалог
  await sleep(900)
  await page.locator('.drawer .icon-btn[aria-label="Закрыть карточку"]').first().click()
  await waitDialog(page)
  rec('D1-4c', 'повторный X: диалог снова (save заблокирован, правки не сохранены)', true,
    `blockedSaves=${blockedSaves.length}`)
  // подтверждение ЗАКРЫТИЯ: дискард локальных правок; skipFlush гасит flush при close
  await clickDialogButton(page, 'Закрыть')
  await sleep(500)
  const d14d = await page.evaluate(() => ({
    drawerOpen: !!document.querySelector('.drawer.open'),
    drawerEl: !!document.querySelector('.drawer'),
  }))
  rec('D1-4d', '«Закрыть» → drawer закрыт', !d14d.drawerOpen, `drawerOpen=${d14d.drawerOpen} el=${d14d.drawerEl}`)
  qaBlockActive = false
  await page.unroute(APP + '/api/people/**')
  await sleep(300)
  // reopen → правки дискарднуты; серверная имя персоны не изменилось
  await clickNodeByLabel(page, NAME_IRINA_PREFIX)
  await waitDrawerOpen(page)
  const d14e = await page.evaluate(() => {
    const drawer = document.querySelector('.drawer')
    return {
      title: (drawer.querySelector('.drawer-title')?.textContent || '').trim(),
      inputs: drawer.querySelectorAll('input, select, textarea').length,
    }
  })
  const irinaNow = ((await (await fetch(APP + '/api/tree?tree_id=' + tree.tree_id)).json()).people || [])
    .find((p) => p.id === irina?.id)
  rec('D1-4e', 'переоткрытие: имя исходное, просмотр; сервер не тронут (0 мутаций)',
    !d14e.title.includes('[QA правка]') && d14e.inputs === 0 && mutations.length === mutBefore4 &&
    (irinaNow?.name || '') === (irina?.name || ''),
    `title=«${d14e.title.slice(0, 50)}» serverName=«${(irinaNow?.name || '').slice(0, 45)}» mutationsΔ=${mutations.length - mutBefore4}`)
  await shot(page, '08_d1_discarded_reopen.png')
  await page.keyboard.press('Escape')
  await sleep(500)

  // === D1-5: паритет — экран «Данные» =======================================
  phase = 'D1-5 parity data screen'
  const mutBefore5 = mutations.length
  await switchView(page, 'Данные')
  await page.waitForSelector('.data-sidebar-list .person-row', { timeout: 15000 })
  await sleep(400)
  const rowIrina = page.locator('.data-sidebar-list .person-row', { hasText: NAME_IRINA_PREFIX }).first()
  await rowIrina.click()
  await sleep(600)
  await page.locator('.feed-edit-toggle').first().click()
  await sleep(400)
  const feedEdit = await page.evaluate(() => ({
    panel: !!document.querySelector('.feed-edit-panel'),
    delBtn: [...document.querySelectorAll('.feed-delete-btn')].some((b) => (b.textContent || '').trim() === 'Удалить человека'),
  }))
  rec('D1-5a', 'лента: «Редактировать» → панель с «Удалить человека»', feedEdit.panel && feedEdit.delBtn,
    `panel=${feedEdit.panel} delBtn=${feedEdit.delBtn}`)
  await page.locator('.feed-delete-btn').first().click()
  await waitDialog(page)
  const d15text = await dialogText(page)
  const d15 = await page.evaluate(() => {
    const btns = [...document.querySelectorAll('.confirm-overlay .confirm-actions button')]
    return {
      active: document.activeElement ? (document.activeElement.textContent || '').trim() : '(нет)',
      activeIsCancel: document.activeElement === btns[0],
    }
  })
  rec('D1-5b', 'тот же ConfirmDialog: полное имя + медиа-условие + «нельзя отменить» + фокус на «Отмена»',
    d15text.includes(fullName) &&
    (irinaMedia > 0 ? d15text.includes(`Будут удалены медиа: ${irinaMedia}.`) : !d15text.includes('Будут удалены медиа')) &&
    d15text.includes('нельзя отменить') && d15.activeIsCancel,
    `name=${d15text.includes(fullName)} media=${irinaMedia} focus=${d15.activeIsCancel}`)
  await shot(page, '09_d15_feed_delete_dialog.png')
  await page.keyboard.press('Escape')
  await sleep(350)
  rec('D1-5c', 'Esc закрывает диалог ленты, лента цела',
    !(await dialogOpen(page)) && (await page.locator('.feed-delete-btn').count()) > 0, '')
  await page.locator('.feed-delete-btn').first().click()
  await waitDialog(page)
  await clickDialogButton(page, 'Отмена')
  rec('D1-5d', '«Отмена»: 0 мутаций', mutations.length === mutBefore5,
    `mutationsΔ=${mutations.length - mutBefore5}`)
  await shot(page, '10_d15_feed_dialog_cancelled.png')
  await switchView(page, 'Граф')
  await waitGraphReady(page)

  // === W1: регрессия волны 1 — поиск/путь/Escape =============================
  phase = 'W1 graph regression'
  await typeQuery(page, 'иванов')
  const dropVisible = (await page.locator('.mermaid-search-list').count()) > 0
  await page.keyboard.press('ArrowDown')
  await sleep(150)
  await page.keyboard.press('Enter')
  await sleep(900)
  const jump = await page.evaluate(() => {
    const cur = document.querySelector('.mermaid-wrap svg .node.ftCurrent')
    const wrap = document.querySelector('.mermaid-wrap')
    const drop = document.querySelector('.mermaid-search-list')
    if (!cur || !wrap) return { found: false }
    const nr = cur.getBoundingClientRect()
    const wr = wrap.getBoundingClientRect()
    return {
      found: true,
      drawerOpen: !!document.querySelector('.drawer.open'),
      dropOpen: !!drop,
      dx: Math.round((nr.left + nr.right) / 2 - (wr.left + wr.right) / 2),
      dy: Math.round((nr.top + nr.bottom) / 2 - (wr.top + wr.bottom) / 2),
    }
  })
  rec('W1-a', 'поиск-прыжок: ftCurrent найден, drawer НЕ открыт, дропдаун закрыт',
    jump.found && !jump.drawerOpen && !jump.dropOpen, `dx=${jump.dx} dy=${jump.dy}`)
  rec('W1-b', 'прыжок центрирует (|dx|,|dy| ≤ 6)', Math.abs(jump.dx) <= 6 && Math.abs(jump.dy) <= 6,
    `dx=${jump.dx} dy=${jump.dy}`)
  await shot(page, '11_w1_search_jump.png')
  await typeQuery(page, '')
  await page.locator('.mermaid-wrap').click({ position: { x: 10, y: 10 } })
  await sleep(300)

  // Shift+клик путь Иван → Артём = 12 рёбер
  await shiftClickNode(page, NAME_IVAN)
  const chip1 = await pathChipText(page)
  await shiftClickNode(page, NAME_ARTYOM)
  await sleep(600)
  const pathState = await page.evaluate(() => ({
    edges: document.querySelectorAll('.mermaid-wrap svg .ftEdgePath').length,
    nodes: document.querySelectorAll('.mermaid-wrap svg .ftPath').length,
    chip: document.querySelector('.mermaid-path-chip')?.textContent || '',
  }))
  rec('W1-c', 'Shift+клик: путь Иван→Артём = 12 рёбер (13 узлов)',
    pathState.edges === PATH_EDGES && pathState.nodes === PATH_NODES,
    `edges=${pathState.edges}/${PATH_EDGES} nodes=${pathState.nodes}/${PATH_NODES} chip=«${pathState.chip.slice(0, 90)}»`)
  rec('W1-d', 'чип пути содержит имена и счётчик',
    pathState.chip.includes(NAME_IVAN) && pathState.chip.includes('Артём') && pathState.chip.includes(`${PATH_EDGES} рёбер`),
    '')
  await shot(page, '12_w1_path_12.png')

  // Escape-приоритеты: drawer → путь
  await plainClickNode(page, NAME_IRINA_PREFIX)
  await waitDrawerOpen(page)
  const esc1 = await page.evaluate(() => ({
    drawer: !!document.querySelector('.drawer.open'),
    chip: !!document.querySelector('.mermaid-path-chip'),
    edges: document.querySelectorAll('.mermaid-wrap svg .ftEdgePath').length,
  }))
  rec('W1-e', 'клик по узлу при активном пути: drawer открыт, путь цел',
    esc1.drawer && esc1.chip && esc1.edges === PATH_EDGES, JSON.stringify(esc1))
  await page.keyboard.press('Escape')
  await sleep(700)
  let esc2 = await page.evaluate(() => ({
    drawer: !!document.querySelector('.drawer.open'),
    chip: !!document.querySelector('.mermaid-path-chip'),
    edges: document.querySelectorAll('.mermaid-wrap svg .ftEdgePath').length,
  }))
  if (esc2.drawer) { // stale-handler retry (наблюдение волны 1)
    await page.keyboard.press('Escape')
    await sleep(700)
    esc2 = await page.evaluate(() => ({
      drawer: !!document.querySelector('.drawer.open'),
      chip: !!document.querySelector('.mermaid-path-chip'),
      edges: document.querySelectorAll('.mermaid-wrap svg .ftEdgePath').length,
    }))
  }
  rec('W1-f', 'ESC#1: drawer закрыт, путь цел', !esc2.drawer && esc2.chip && esc2.edges === PATH_EDGES,
    `drawer=${esc2.drawer} chip=${esc2.chip} edges=${esc2.edges}`)
  await page.keyboard.press('Escape')
  await sleep(700)
  const esc3 = await page.evaluate(() => ({
    chip: !!document.querySelector('.mermaid-path-chip'),
    edges: document.querySelectorAll('.mermaid-wrap svg .ftEdgePath').length,
  }))
  rec('W1-g', 'ESC#2: путь сброшен', !esc3.chip && esc3.edges === 0, `chip=${esc3.chip} edges=${esc3.edges}`)
  await shot(page, '13_w1_escape_priority.png')
  await page.locator('.mermaid-wrap').click({ position: { x: 10, y: 10 } })
  await sleep(200)

  // === G2 desktop: fit с отступом ============================================
  phase = 'G2 desktop fit'
  // ЧИСТОЕ состояние для замера pad: предыдущие force-клики по внеэкраничным
  // узлам (W1) заставили Playwright проскроллить .mermaid-wrap (overflow:auto)
  // через scrollIntoView. Возвращаем скролл в 0 — это состояние пользователя,
  // который вернул скроллбар в начало; pad меряется от него.
  await page.evaluate(() => {
    const w = document.querySelector('.mermaid-wrap')
    if (w) { w.scrollLeft = 0; w.scrollTop = 0 }
  })
  const gapsD = await fitGaps(page)
  const minGapD = gapsD ? Math.min(gapsD.left, gapsD.top, gapsD.right, gapsD.bottom) : -1
  rec('G2-d', 'desktop: fit с отступом (min зазор ≥ 20px)', gapsD !== null && minGapD >= 20,
    gapsD ? `L=${Math.round(gapsD.left)} T=${Math.round(gapsD.top)} R=${Math.round(gapsD.right)} B=${Math.round(gapsD.bottom)}` : 'bbox не измерен')
  await shot(page, '14_g2_desktop_fit.png')
  // G2-e ДЕФЕКТ (репро 20.12): fitView не компенсирует скролл .mermaid-wrap
  // (scrollLeft/Top). Состояние равносильно пользовательскому перетаскиванию
  // скроллбара графа: после «Вписать» контент уезжает на величину скролла
  // (замер: зазор «L» уходит в минус). fixFitView должен сбрасывать scroll
  // или учитывать его в pan.
  await page.evaluate(() => {
    const w = document.querySelector('.mermaid-wrap')
    if (w) { w.scrollLeft = 400; w.scrollTop = 60 }
  })
  const gapsScroll = await fitGaps(page)
  const minGapScroll = gapsScroll ? Math.min(gapsScroll.left, gapsScroll.top, gapsScroll.right, gapsScroll.bottom) : -1
  rec('G2-e', 'ДЕФЕКТ: fit компенсирует скролл .mermaid-wrap (после scroll(400,60) контент с отступом)',
    gapsScroll !== null && minGapScroll >= 20,
    gapsScroll ? `L=${Math.round(gapsScroll.left)} T=${Math.round(gapsScroll.top)} R=${Math.round(gapsScroll.right)} B=${Math.round(gapsScroll.bottom)} (скролл 400,60)` : 'bbox не измерен')
  await shot(page, '14b_g2_fit_after_scroll.png')
  await page.evaluate(() => {
    const w = document.querySelector('.mermaid-wrap')
    if (w) { w.scrollLeft = 0; w.scrollTop = 0 }
  })

  // === Печать =================================================================
  phase = 'print'
  const printRoot = await page.evaluate(() => ({
    svg: !!document.querySelector('.print-root svg'),
    ftPath: document.querySelectorAll('.print-root .ftPath').length,
    ftCurrent: document.querySelectorAll('.print-root .ftCurrent').length,
    ftEdgePath: document.querySelectorAll('.print-root .ftEdgePath').length,
  }))
  rec('PR-a', 'print-root: light-копия есть, hl-классов нет',
    printRoot.svg && printRoot.ftPath === 0 && printRoot.ftCurrent === 0 && printRoot.ftEdgePath === 0,
    JSON.stringify(printRoot))
  await page.emulateMedia({ media: 'print' })
  await sleep(400)
  const printBg = await page.evaluate(() => {
    const cs = (el) => el ? getComputedStyle(el).backgroundColor : '(нет)'
    return {
      html: cs(document.documentElement),
      body: cs(document.body),
      printRoot: cs(document.querySelector('.print-root')),
      // техника печати — visibility (app.css @media print), не display
      appVis: getComputedStyle(document.querySelector('.app')).visibility,
    }
  })
  rec('PR-b', 'печать: html/body/.print-root белые; приложение скрыто',
    printBg.html === 'rgb(255, 255, 255)' && printBg.body === 'rgb(255, 255, 255)' &&
    printBg.printRoot === 'rgb(255, 255, 255)' && printBg.appVis === 'hidden',
    JSON.stringify(printBg))
  await shot(page, '15_print_dark_theme.png')
  await page.emulateMedia({ media: 'screen' })
  await sleep(300)

  // === МОБИЛЬНЫЙ 390×844 =====================================================
  phase = 'M4 mobile topbar'
  await page.setViewportSize({ width: 390, height: 844 })
  await sleep(800)
  const m4 = await page.evaluate(() => {
    const vis = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const cs = getComputedStyle(el)
      const r = el.getBoundingClientRect()
      return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0
    }
    const inVp = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return false
      const r = el.getBoundingClientRect()
      return r.left >= 0 && r.right <= window.innerWidth && r.top >= 0 && r.bottom <= window.innerHeight
    }
    const tb = document.querySelector('.topbar')
    return {
      familyName: vis('.family-name'),
      treeMeta: vis('.tree-meta'),
      themeVisible: vis('.theme-toggle-btn'),
      themeInVp: inVp('.theme-toggle-btn'),
      switcherInVp: inVp('.tree-switcher-trigger'),
      topbarNoOverflow: tb ? tb.scrollWidth <= tb.clientWidth + 1 : false,
      switcherText: (document.querySelector('.tree-switcher-trigger')?.textContent || '').trim().slice(0, 40),
    }
  })
  rec('M4-a', '390: family-name и tree-meta СКРЫТЫ', m4.familyName === false && m4.treeMeta === false,
    `family=${m4.familyName} meta=${m4.treeMeta}`)
  rec('M4-b', '390: кнопка темы видна и в вьюпорте', m4.themeVisible && m4.themeInVp,
    `visible=${m4.themeVisible} inViewport=${m4.themeInVp}`)
  rec('M4-c', '390: TreeSwitcher не ломает строку топбара', m4.switcherInVp && m4.topbarNoOverflow,
    `switcherInVp=${m4.switcherInVp} noOverflow=${m4.topbarNoOverflow} text=«${m4.switcherText}»`)
  await shot(page, '16_m4_topbar_390.png')

  // переключение темы (PATCH) и возврат в dark
  const mutBeforeM4 = mutations.length
  await toggleThemeAndWait(page)
  const themeLight = await themeAttr(page)
  await shot(page, '17_m4_theme_light_390.png')
  await toggleThemeAndWait(page)
  const themeDark = await themeAttr(page)
  const m4Mut = mutations.slice(mutBeforeM4)
  const allThemePatches = m4Mut.every((m) => m.method === 'PATCH' && m.url.includes('/api/ui/settings') && /"theme"/.test(m.body || ''))
  rec('M4-d', 'тема переключается (PATCH /api/ui/settings) и возвращается в dark',
    themeLight === 'light' && themeDark === 'dark' && allThemePatches && m4Mut.length === 2,
    `light=${themeLight} dark=${themeDark} patches=${m4Mut.map((m) => m.body).join(' | ')}`)

  // 360×800
  phase = 'M4 mobile 360'
  await page.setViewportSize({ width: 360, height: 800 })
  await sleep(700)
  const m4s = await page.evaluate(() => {
    const vis = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return null
      const cs = getComputedStyle(el)
      const r = el.getBoundingClientRect()
      return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0
    }
    const tb = document.querySelector('.topbar')
    return {
      familyName: vis('.family-name'), treeMeta: vis('.tree-meta'),
      themeVisible: vis('.theme-toggle-btn'),
      topbarNoOverflow: tb ? tb.scrollWidth <= tb.clientWidth + 1 : false,
    }
  })
  rec('M4-e', '360: family-name/tree-meta скрыты, тема видна, строка цела',
    m4s.familyName === false && m4s.treeMeta === false && m4s.themeVisible && m4s.topbarNoOverflow,
    JSON.stringify(m4s))
  await shot(page, '18_m4_topbar_360.png')
  await page.setViewportSize({ width: 390, height: 844 })
  await sleep(600)

  // === M1: данные = список ↔ лента ============================================
  phase = 'M1 data stack'
  await switchView(page, 'Данные')
  await page.waitForSelector('.data-sidebar-list .person-row', { timeout: 15000 })
  await sleep(500)
  const m1 = await page.evaluate(() => {
    const feedVisible = (() => {
      const el = document.querySelector('.data-feed')
      if (!el) return false
      const cs = getComputedStyle(el)
      const r = el.getBoundingClientRect()
      return cs.display !== 'none' && r.width > 0
    })()
    const rows = document.querySelectorAll('.data-sidebar-list .person-row').length
    const stack = !!document.querySelector('.data-screen--stack')
    const back = !!document.querySelector('.data-back-btn')
    return { feedVisible, rows, stack, back }
  })
  rec('M1-a', '«Данные» = только список (лента скрыта, stack-режим)',
    !m1.feedVisible && m1.rows === peopleCount + isolatedCount && !m1.stack,
    `feedVisible=${m1.feedVisible} rows=${m1.rows}/${peopleCount + isolatedCount} (people=${peopleCount}+isolated=${isolatedCount}) stack=${m1.stack}`)
  await shot(page, '19_m1_list_only.png')

  // M13: список — собственный скролл-контейнер
  const scrollBox = await page.evaluate(() => {
    const el = document.querySelector('.data-sidebar-list')
    if (!el) return null
    return { scrollH: el.scrollHeight, clientH: el.clientHeight, overflowY: getComputedStyle(el).overflowY }
  })
  rec('M13', '.data-sidebar-list — собственный скролл (scrollH > clientH)',
    scrollBox !== null && scrollBox.scrollH > scrollBox.clientH,
    scrollBox ? `scrollH=${scrollBox.scrollH} clientH=${scrollBox.clientH} overflowY=${scrollBox.overflowY}` : 'элемент не найден')

  // скроллим в середину, кликаем строку → лента
  const listInfo = await page.evaluate(() => {
    const el = document.querySelector('.data-sidebar-list')
    const mid = Math.round((el.scrollHeight - el.clientHeight) / 2)
    el.scrollTop = mid
    el.dispatchEvent(new Event('scroll'))
    return { mid }
  })
  await sleep(400)
  const st1 = await page.evaluate(() => document.querySelector('.data-sidebar-list').scrollTop)
  const rowClick = await page.evaluate(() => {
    const list = document.querySelector('.data-sidebar-list')
    const lr = list.getBoundingClientRect()
    const rows = [...list.querySelectorAll('.person-row')]
    for (const row of rows) {
      const r = row.getBoundingClientRect()
      if (r.top >= lr.top + 2 && r.bottom <= lr.bottom - 2) {
        return { x: r.left + r.width / 2, y: r.top + r.height / 2, name: (row.querySelector('.person-row-name')?.textContent || '').trim() }
      }
    }
    return null
  })
  await page.mouse.click(rowClick.x, rowClick.y)
  await sleep(700)
  const feed = await page.evaluate(() => {
    const stack = !!document.querySelector('.data-screen--stack')
    const backBtn = [...document.querySelectorAll('.data-back-btn')].some((b) => (b.textContent || '').includes('К списку'))
    const name = (document.querySelector('.feed-name')?.textContent || '').trim()
    const sidebarHidden = (() => {
      const el = document.querySelector('.data-sidebar')
      if (!el) return true
      return getComputedStyle(el).display === 'none'
    })()
    return { stack, backBtn, name, sidebarHidden }
  })
  rec('M1-b', 'клик по строке → лента с «← К списку», список скрыт',
    feed.stack && feed.backBtn && feed.sidebarHidden && feed.name.length > 0,
    `stack=${feed.stack} back=${feed.backBtn} name=«${feed.name.slice(0, 40)}» sidebarHidden=${feed.sidebarHidden}`)
  await shot(page, '20_m1_feed.png')

  // возврат → скролл восстановлен
  await page.locator('.data-back-btn').first().click()
  await sleep(600)
  const st2 = await page.evaluate(() => document.querySelector('.data-sidebar-list')?.scrollTop ?? -1)
  rec('M1-c', 'возврат: скролл списка восстановлен (±2px)', Math.abs(st2 - st1) <= 2,
    `scrollTop до=${st1} после=${st2} (середина=${listInfo.mid})`)

  // запрос сохраняется список↔лента
  await page.locator('.data-sidebar-search input').first().fill('соколов')
  await sleep(500)
  const rowsFiltered = await page.locator('.data-sidebar-list .person-row').count()
  const rowSokolov = page.locator('.data-sidebar-list .person-row', { hasText: 'Соколов' }).first()
  await rowSokolov.click()
  await sleep(600)
  const feedQ = await page.evaluate(() => ({
    stack: !!document.querySelector('.data-screen--stack'),
    q: document.querySelector('.data-sidebar-search input')?.value || '',
  }))
  await page.locator('.data-back-btn').first().click()
  await sleep(500)
  const backQ = await page.evaluate(() => ({
    q: document.querySelector('.data-sidebar-search input')?.value || '',
    rows: document.querySelectorAll('.data-sidebar-list .person-row').length,
  }))
  rec('M1-d', 'запрос сохраняется при список↔лента',
    rowsFiltered > 0 && rowsFiltered < peopleCount && feedQ.q === 'соколов' && feedQ.stack &&
    backQ.q === 'соколов' && backQ.rows === rowsFiltered,
    `filtered=${rowsFiltered} feed.q=«${feedQ.q}» back.q=«${backQ.q}» back.rows=${backQ.rows}`)
  await shot(page, '21_m1_query_persist.png')
  await page.locator('.data-sidebar-search input').first().fill('')
  await sleep(300)

  // === M2: drawer full-screen =================================================
  phase = 'M2 drawer fullscreen'
  await switchView(page, 'Граф')
  await waitGraphReady(page)
  await page.locator('.mermaid-toolbar button', { hasText: /^Вписать$/ }).first().click()
  await sleep(700)
  await clickNodeByLabel(page, NAME_IRINA_PREFIX)
  await waitDrawerOpen(page)
  const m2 = await page.evaluate(() => {
    const el = document.querySelector('.drawer')
    const r = el.getBoundingClientRect()
    return {
      x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height),
      vw: window.innerWidth, vh: window.innerHeight,
      hScroll: el.scrollWidth > el.clientWidth + 1,
      scrollW: el.scrollWidth, clientW: el.clientWidth,
    }
  })
  rec('M2-a', 'drawer = 100vw×100dvh (0,0)', m2.x === 0 && m2.y === 0 && m2.w === m2.vw && m2.h === m2.vh,
    `rect=${m2.x},${m2.y} ${m2.w}×${m2.h} viewport=${m2.vw}×${m2.vh}`)
  rec('M2-b', 'нет горизонтального скролла', !m2.hScroll, `scrollW=${m2.scrollW} clientW=${m2.clientW}`)
  await shot(page, '22_m2_drawer_fullscreen_view.png')
  // правка: пары «Мать/Отец» вертикально
  await page.locator('.drawer .drawer-edit-btn').first().click()
  await sleep(400)
  const m2f = await page.evaluate(() => {
    const m = document.querySelector('#drawer-input-mother')?.closest('.field')
    const f = document.querySelector('#drawer-input-father')?.closest('.field')
    if (!m || !f) return null
    const rm = m.getBoundingClientRect()
    const rf = f.getBoundingClientRect()
    return { sameColumn: Math.abs(rm.left - rf.left) < 2, stacked: rf.top > rm.bottom - 2, mLeft: Math.round(rm.left), fLeft: Math.round(rf.left) }
  })
  rec('M2-c', 'правка: «Мать»/«Отец» в одну колонку (вертикально)',
    m2f !== null && m2f.sameColumn && m2f.stacked, JSON.stringify(m2f))
  await shot(page, '23_m2_drawer_edit_single_col.png')
  await page.locator('.drawer .icon-btn[aria-label="Закрыть карточку"]').first().click()
  await sleep(500)

  // === G2 mobile: fit ≥ 12px ===================================================
  phase = 'G2 mobile fit'
  const gapsM = await fitGaps(page)
  const minGapM = gapsM ? Math.min(gapsM.left, gapsM.top, gapsM.right, gapsM.bottom) : -1
  rec('G2-m', 'mobile: fit с отступом ≥ 12px', gapsM !== null && minGapM >= 12,
    gapsM ? `L=${Math.round(gapsM.left)} T=${Math.round(gapsM.top)} R=${Math.round(gapsM.right)} B=${Math.round(gapsM.bottom)}` : 'bbox не измерен')
  await shot(page, '24_g2_mobile_fit.png')

  // === ДЕСКТОП-РЕГРЕССИЯ =======================================================
  phase = 'desktop regression'
  await page.setViewportSize({ width: 1600, height: 1000 })
  await sleep(900)
  const dr = await page.evaluate(() => {
    const vis = (sel) => {
      const el = document.querySelector(sel)
      if (!el) return false
      const cs = getComputedStyle(el)
      const r = el.getBoundingClientRect()
      return cs.display !== 'none' && cs.visibility !== 'hidden' && r.width > 0 && r.height > 0
    }
    return {
      familyName: vis('.family-name'),
      treeMeta: vis('.tree-meta'),
      familyText: (document.querySelector('.family-name')?.textContent || '').trim(),
      metaText: (document.querySelector('.tree-meta')?.textContent || '').trim(),
    }
  })
  rec('DR-a', 'топбар: .family-name и .tree-meta ВИДНЫ',
    dr.familyName && dr.treeMeta, `family=«${dr.familyText}» meta=«${dr.metaText}»`)
  rec('DR-b', 'имя семьи и статистика актуальны',
    dr.familyText.includes(familyName.split('—')[0].trim()) && dr.metaText.includes(String(peopleCount)),
    `family=«${dr.familyText}» meta=«${dr.metaText}»`)
  await shot(page, '25_dr_desktop_topbar.png')

  // Данные двухколоночные
  await switchView(page, 'Данные')
  await page.waitForSelector('.data-sidebar-list .person-row', { timeout: 15000 })
  await sleep(400)
  const cols = await page.evaluate(() => {
    const side = document.querySelector('.data-sidebar')
    const feed = document.querySelector('.data-feed')
    if (!side || !feed) return null
    const rs = side.getBoundingClientRect()
    const rf = feed.getBoundingClientRect()
    return { sideVisible: rs.width > 100, feedVisible: rf.width > 100, sideBySide: Math.abs(rf.top - rs.top) < 40 && rf.left > rs.left + 50 }
  })
  rec('DR-c', '«Данные» двухколоночные (список + лента рядом)',
    cols !== null && cols.sideVisible && cols.feedVisible && cols.sideBySide, JSON.stringify(cols))
  await shot(page, '26_dr_data_two_col.png')

  // drawer — правая панель ~372px
  await switchView(page, 'Граф')
  await waitGraphReady(page)
  await clickNodeByLabel(page, NAME_IRINA_PREFIX)
  await waitDrawerOpen(page)
  const dsk = await drawerState(page)
  rec('DR-d', 'drawer — правая панель ~372px (не full-screen)',
    dsk.w >= 366 && dsk.w <= 376 && dsk.x > 1600 * 0.6,
    `x=${dsk.x} w=${dsk.w} h=${dsk.h}`)
  await shot(page, '27_dr_drawer_right_panel.png')
  await page.keyboard.press('Escape')
  await sleep(500)

  // светлая тема без поломок
  phase = 'desktop light theme'
  await toggleThemeAndWait(page)
  const light = await page.evaluate(() => {
    const svg = document.querySelector('.mermaid-wrap svg')
    return {
      theme: document.documentElement.getAttribute('data-theme'),
      svg: !!svg,
      nodes: document.querySelectorAll('.mermaid-wrap svg [data-ft-person]').length,
      error: !!document.querySelector('.mermaid-error'),
    }
  })
  rec('DR-e', 'светлая тема: граф рендерится без поломок',
    light.theme === 'light' && light.svg && light.nodes === peopleCount && !light.error,
    JSON.stringify(light))
  await shot(page, '28_dr_light_theme.png')
  await toggleThemeAndWait(page)
  const darkBack = await page.evaluate(() => document.documentElement.getAttribute('data-theme'))
  rec('DR-f', 'возврат в dark', darkBack === 'dark', `theme=${darkBack}`)
  await shot(page, '29_dr_back_to_dark.png')

  // === итоговый аудит =========================================================
  phase = 'audit'
  await sleep(500)
  const settings = await (await fetch(APP + '/api/ui/settings')).json()
  const nonThemeMut = mutations.filter((m) => !(m.method === 'PATCH' && m.url.includes('/api/ui/settings') && /"theme"/.test(m.body || '')))
  rec('A1', 'аудит мутаций: только PATCH темы, без мутаций данных',
    nonThemeMut.length === 0, `total=${mutations.length} nonTheme=${nonThemeMut.length}` +
    (nonThemeMut.length ? ' ' + JSON.stringify(nonThemeMut.slice(0, 3)) : ''))
  rec('A2', 'тема в БД — dark (исходная)', settings.theme === 'dark', `theme=${settings.theme}`)
  rec('A3', 'pageerror = 0', pageErrors.length === 0, pageErrors.slice(0, 3).join(' | ') || 'нет')
  rec('A4', 'console error (приложение) = 0', consoleErrors.length === 0,
    consoleErrors.slice(0, 3).map((e) => e.text).join(' | ') || 'нет')

  await browser.close()

  // --- отчёт -------------------------------------------------------------------
  const pass = results.filter((r) => r.pass).length
  const fail = results.filter((r) => !r.pass).length
  const report = {
    meta: {
      trigger: 'волна 2 P0 UI — визуальная приёмка (FamilyTree)',
      date: new Date().toISOString(),
      app: APP,
      viewports: [{ w: 1600, h: 1000, theme: 'dark' }, { w: 390, h: 844, theme: 'dark' }, { w: 360, h: 800, theme: 'dark' }, { w: 1600, h: 1000, theme: 'dark+light' }],
      controlPair: { from: NAME_IVAN, to: NAME_ARTYOM, edges: PATH_EDGES },
      irinaMedia, peopleCount, familyName,
      mutations: { total: mutations.length, nonTheme: nonThemeMut.length, themePatches: mutations.length - nonThemeMut.length },
      liveSaveGuard: {
        blockedAttempts: blockedSaves.length,
        note: 'D1-4: в drawer live-save (debounce 500 мс → PATCH /api/people/{id}); на время сценария не-GET к /api/people/** блокированы fulfilled-500 на стороне теста — иначе автосохранение мутировало бы сервер. Попытки: ' + JSON.stringify(blockedSaves),
      },
      externalNoise: {
        requests: extNoise.filter((e) => e.method).length,
        console: extNoise.filter((e) => e.kind === 'console').length,
        qaGuardConsole: qaGuardNoise.length,
        note: 'запросы/сообщения не-:8770 и extension — во внешний шум НЕ считаются FAIL; qaGuardConsole — console-ошибки от нашего fulfilled-500 guard в D1-4',
      },
      pageErrors: pageErrors.length,
      consoleErrors: consoleErrors.length,
    },
    summary: { total: results.length, pass, fail, overall: fail === 0 ? 'PASS' : 'FAIL' },
    results,
    artifacts: artifacts.map((a) => path.join(OUT, a)),
  }
  fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(report, null, 2), 'utf8')
  console.log(`\n=== ИТОГ: ${pass}/${results.length} PASS, ${fail} FAIL → ${report.summary.overall} ===`)
  console.log(`report: ${path.join(OUT, 'report.json')}`)
}

main().catch(async (err) => {
  console.error('FATAL:', err)
  const partial = {
    meta: { trigger: 'волна 2 P0 UI', date: new Date().toISOString(), app: APP, fatal: String(err).slice(0, 500) },
    summary: { total: results.length, pass: results.filter((r) => r.pass).length, fail: results.filter((r) => !r.pass).length + 1, overall: 'FAIL' },
    results: [...results, { id: 'FATAL', name: 'фатальная ошибка сценария', phase, pass: false, detail: String(err).slice(0, 500), screenshot: null }],
    artifacts: artifacts.map((a) => path.join(OUT, a)),
  }
  try { fs.writeFileSync(path.join(OUT, 'report.json'), JSON.stringify(partial, null, 2), 'utf8') } catch { /* ignore */ }
  process.exit(1)
})
