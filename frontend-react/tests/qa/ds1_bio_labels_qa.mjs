// _ds1_probe.mjs — временная headless-проба DS1: подписи bio-типов в живом UI.
// Данные демо-сида: Зоя Матвеевна (legacy ×1), Нина Игоревна (legacy ×1). Дефолтный экран — «Данные».
import { chromium } from 'playwright'

const BASE = 'http://localhost:8770'
const RAW_KEYS = new Set(['summary', 'life', 'education', 'health', 'war', 'titles', 'stories', 'documents', 'questions', 'legacy'])
let fails = 0
const check = (name, ok, detail) => {
  console.log((ok ? '[PASS] ' : '[FAIL] ') + name + (detail ? ' — ' + detail : ''))
  if (!ok) fails++
}

const browser = await chromium.launch({ channel: 'msedge' })
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } })
let pageErrors = 0
page.on('pageerror', () => pageErrors++)
const mutations = []
await page.route('**/localhost:8770/**', (route) => {
  const req = route.request()
  if (req.method() !== 'GET') mutations.push(req.method() + ' ' + req.url())
  return route.continue()
})
await page.goto(BASE, { waitUntil: 'networkidle' })

const openFeed = async (namePart) => {
  await page.getByRole('button', { name: /К списку/ }).click().catch(() => {})
  const row = page.locator('.person-row', { hasText: namePart }).first()
  await row.scrollIntoViewIfNeeded()
  await row.click()
  await page.waitForSelector('.feed-bio-block', { timeout: 10000 })
  // лента помнит режим между персонами: если зашли в правке — выходим через «Отмена» (без мутаций)
  if ((await page.locator('.feed-bio-cat-select').count()) > 0) {
    await page.getByRole('button', { name: 'Отмена' }).first().click()
    await page.waitForSelector('.feed-bio-cat', { timeout: 10000 })
  }
}

// Зоя Матвеевна — блок legacy
await openFeed('Зоя Матвеевна')
let cats = await page.locator('.feed-bio-cat').allTextContents()
check('D1-1 бейдж legacy локализован', cats.includes('Перенесённое описание'), cats.join(' | '))
check('D1-2 ни одного сырого ключа среди бейджей', cats.every((c) => !RAW_KEYS.has(c.trim())), cats.join(' | '))
// режим правки (кнопка «Редактировать»): селект категории — все options локализованы
await page.getByRole('button', { name: 'Редактировать' }).first().click()
await page.waitForSelector('.feed-bio-cat-select', { timeout: 10000 })
const optTexts = await page.locator('.feed-bio-cat-select option').allTextContents()
check('D1-3 options селекта без сырых ключей', optTexts.every((t) => !RAW_KEYS.has(t.trim())), optTexts.join(' | '))
check('D1-4 в options есть «Титулы и звания» и «О здоровье»', optTexts.includes('Титулы и звания') && optTexts.includes('О здоровье'), optTexts.join(' | '))

// Нина Игоревна — блок legacy
await openFeed('Нина Игоревна')
cats = await page.locator('.feed-bio-cat').allTextContents()
check('D1-5 бейдж legacy локализован', cats.includes('Перенесённое описание'), cats.join(' | '))
check('D1-6 ни одного сырого ключа среди бейджей (Нина)', cats.every((c) => !RAW_KEYS.has(c.trim())), cats.join(' | '))

check('D1-7 pageerror == 0', pageErrors === 0, 'pageerrors=' + pageErrors)
check('D1-8 same-origin мутаций == 0', mutations.length === 0, mutations.join(', ') || 'нет')

await browser.close()
console.log(fails === 0 ? '=== ИТОГ: PASS ===' : '=== ИТОГ: ' + fails + ' FAIL ===')
process.exit(fails === 0 ? 0 : 1)