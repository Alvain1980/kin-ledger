// view_persist_qa.mjs — постоянная qa-регрессия персиста вида (F5):
// дефолт «Данные», сохранение «Граф»/«Данные» между перезагрузками, битое
// значение, неизвестное значение, недоступное хранилище (приватный режим).
// Данные: живое дерево на :8770. Дефолтный экран — «Данные» (решение 13.12).
import { chromium } from 'playwright'

const BASE = 'http://localhost:8770'
let fails = 0
const check = (name, ok, detail) => {
  console.log((ok ? '[PASS] ' : '[FAIL] ') + name + (detail ? ' — ' + detail : ''))
  if (!ok) fails++
}

const browser = await chromium.launch({ channel: 'msedge' })

// ---------- общий трекер мутаций (same-origin non-GET) ----------
const mutations = []
const trackMutations = (page) => {
  page.on('request', (req) => {
    if (req.method() !== 'GET' && req.url().includes('localhost:8770')) {
      mutations.push(req.method() + ' ' + req.url())
    }
  })
}
const pageErrorsOf = (page) => {
  let n = 0
  page.on('pageerror', () => n++)
  return () => n
}

const activeTabText = (page) =>
  page.locator('button[role="tab"][aria-selected="true"]').textContent()

const goto = async (ctx, initScript) => {
  const page = await ctx.newPage()
  trackMutations(page)
  const errors = pageErrorsOf(page)
  if (initScript) await page.addInitScript(initScript)
  await page.goto(BASE, { waitUntil: 'networkidle' })
  await page.waitForSelector('.topbar', { timeout: 10000 })
  return { page, errors }
}

// ---------- S1: первый визит → дефолт «Данные» ----------
{
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const { page, errors } = await goto(ctx)
  check('S1-1 первый визит → активна вкладка «Данные»', (await activeTabText(page))?.trim() === 'Данные', await activeTabText(page))
  check('S1-2 граф не отрисован на дефолте', (await page.locator('.mermaid-wrap svg').count()) === 0)
  check('S1-3 pageerror == 0', errors() === 0, 'pageerrors=' + errors())
  await ctx.close()
}

// ---------- S2/S3: «Граф» переживает F5; возврат на «Данные» тоже ----------
{
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const { page, errors } = await goto(ctx)
  await page.getByRole('tab', { name: 'Граф' }).click()
  await page.waitForSelector('.mermaid-wrap svg', { timeout: 15000 })
  await page.reload({ waitUntil: 'networkidle' })
  check('S2-1 после F5 активна вкладка «Граф»', (await activeTabText(page))?.trim() === 'Граф', await activeTabText(page))
  await page.waitForSelector('.mermaid-wrap svg', { timeout: 15000 })
  check('S2-2 граф отрисован после F5', (await page.locator('.mermaid-wrap svg').count()) > 0)
  check('S2-3 ft.view в localStorage == graph', await page.evaluate(() => localStorage.getItem('ft.view')) === 'graph', await page.evaluate(() => localStorage.getItem('ft.view')))
  await page.getByRole('tab', { name: 'Данные' }).click()
  await page.waitForSelector('.person-row', { timeout: 10000 })
  await page.reload({ waitUntil: 'networkidle' })
  check('S3-1 после F5 активна вкладка «Данные»', (await activeTabText(page))?.trim() === 'Данные', await activeTabText(page))
  check('S3-2 лента «Данные» видна после F5', (await page.locator('.person-row').count()) > 0)
  check('S3-3 pageerror == 0', errors() === 0, 'pageerrors=' + errors())
  await ctx.close()
}

// ---------- S4: битое значение → fallback «Данные», без падения ----------
{
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const { page, errors } = await goto(ctx, () => {
    try { localStorage.setItem('ft.view', '{сломанный json') } catch {}
  })
  check('S4-1 битое значение → «Данные»', (await activeTabText(page))?.trim() === 'Данные', await activeTabText(page))
  check('S4-2 pageerror == 0', errors() === 0, 'pageerrors=' + errors())
  await ctx.close()
}

// ---------- S5: неизвестное значение 'video' → fallback «Данные» ----------
{
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const { page, errors } = await goto(ctx, () => {
    try { localStorage.setItem('ft.view', 'video') } catch {}
  })
  check('S5-1 неизвестное значение → «Данные»', (await activeTabText(page))?.trim() === 'Данные', await activeTabText(page))
  check('S5-2 pageerror == 0', errors() === 0, 'pageerrors=' + errors())
  await ctx.close()
}

// ---------- S6: недоступное хранилище (приватный режим) — UI живой ----------
{
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const { page, errors } = await goto(ctx, () => {
    Object.defineProperty(window, 'localStorage', {
      configurable: true,
      get() { throw new Error('denied') },
    })
  })
  check('S6-1 приложение отрисовано без localStorage', (await page.locator('.topbar').count()) > 0)
  check('S6-2 дефолт «Данные»', (await activeTabText(page))?.trim() === 'Данные', await activeTabText(page))
  await page.getByRole('tab', { name: 'Граф' }).click()
  await page.waitForSelector('.mermaid-wrap svg', { timeout: 15000 })
  check('S6-3 переключение на «Граф» работает, граф отрисован', (await page.locator('.mermaid-wrap svg').count()) > 0)
  await page.reload({ waitUntil: 'networkidle' })
  check('S6-4 после F5 без localStorage — снова «Данные», без падения', (await activeTabText(page))?.trim() === 'Данные', await activeTabText(page))
  check('S6-5 pageerror == 0', errors() === 0, 'pageerrors=' + errors())
  await ctx.close()
}

// ---------- мутационный guard ----------
check('G1 same-origin мутаций == 0 (персист только клиентский)', mutations.length === 0, mutations.join(' | ') || 'нет')

await browser.close()
console.log(`=== ИТОГ: ${fails === 0 ? 'PASS' : 'FAIL (' + fails + ')'} ===`)
process.exit(fails === 0 ? 0 : 1)
