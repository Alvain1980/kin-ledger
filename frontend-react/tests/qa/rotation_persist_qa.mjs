// rotation_persist_qa.mjs — qa-зонд персиста ручного поворота фото (дельта
// 20.12.2026): поворот в просмотрщике ленты («Данные») сохраняется в БД и
// восстанавливается после перезагрузки; поворот per-media (другое медиа — своё).
//
// Сценарий (десктоп 1600×1000):
//   R0  подготовка (REST): два тестовых PNG загружены на первого человека
//       (в ответе upload rotation == 0 — дефолт новой записи); cleanup в finally.
//   R1  открыть ленту → просмотрщик A → поворот CW → transform rotate(90deg),
//       PATCH /api/media/{A} → 200, в ответе media.rotation == 90.
//   R2  перезагрузка страницы → тот же путь → просмотрщик A → rotate(90deg)
//       (поворот восстановлен из БД).
//   R3  ещё поворот A → 180deg; закрыть/открыть просмотрщик → 180deg (сессия).
//   R4  открыть просмотрщик B → rotate(0deg) (персист per-media: B не тронут).
//   C   pageerror == 0; same-origin мутаций вне белого списка зонда == 0.
//
// ВАЖНО: зонд работает на РЕАЛЬНОЙ БД владельца :8770. Загруженные тестовые
// медиа удаляются в finally (DELETE /api/media/{id}) — живые данные не трогаем.
//
// Запуск: node tests/qa/rotation_persist_qa.mjs
// Зависимости: Playwright из tests/qa/node_modules, headless Edge (msedge),
// приложение на :8770 (dist собран, новый Python-код перезапущен).

import { chromium } from './node_modules/playwright/index.mjs'

const APP = process.env.FT_BASE || 'http://localhost:8770'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

// Минимальный валидный PNG 1×1 (содержимое не важно — проверяется transform).
const PNG_BYTES = Uint8Array.from(
  atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='),
  (c) => c.charCodeAt(0),
)

const results = []
const pageErrors = []
const mutations = []
let phase = 'bootstrap'

function rec(id, name, ok, detail) {
  results.push({ id, name, phase, pass: ok === true, detail })
  console.log(`[${ok === true ? 'PASS' : 'FAIL'}] ${id} ${name}${detail ? ' — ' + detail : ''}`)
}

// Белый список мутаций зонда: upload/patch/delete тестовых медиа — намеренные
// операции сценария; всё остальное same-origin non-GET — подозрительно.
function isProbeMutation(method, url) {
  if (method === 'POST' && /\/api\/people\/[^/]+\/media$/.test(url)) return true // upload
  if (method === 'PATCH' && /\/api\/media\/[^/?]+$/.test(url)) return true // rotation
  if (method === 'DELETE' && /\/api\/media\/[^/?]+$/.test(url)) return true // cleanup
  return false
}

async function makePage(browser) {
  const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } })
  const page = await ctx.newPage()
  page.on('pageerror', (e) => pageErrors.push(`${phase}: ${e}`))
  page.on('request', (req) => {
    let origin = ''
    try { origin = new URL(req.url()).origin } catch { return }
    if (origin !== APP) return
    const m = req.method()
    if (m === 'GET') return
    if (!isProbeMutation(m, req.url())) mutations.push(`${phase}: ${m} ${req.url()}`)
  })
  return { ctx, page }
}

// --- REST-хелперы зонда (подготовка/очистка) -------------------------------
async function uploadMedia(personId, title) {
  const fd = new FormData()
  fd.append('file', new Blob([PNG_BYTES], { type: 'image/png' }), 'qa_rotation.png')
  fd.append('title', title)
  fd.append('kind', 'photo')
  const r = await fetch(`${APP}/api/people/${personId}/media`, { method: 'POST', body: fd })
  if (!r.ok) throw new Error(`upload failed ${r.status}: ${await r.text()}`)
  return r.json()
}

async function deleteMedia(mediaId) {
  const r = await fetch(`${APP}/api/media/${mediaId}`, { method: 'DELETE' })
  if (!r.ok) throw new Error(`delete failed ${r.status}: ${await r.text()}`)
  return r.json()
}

// --- UI-хелперы -------------------------------------------------------------
async function openFeed(page, personName) {
  await page.goto(APP, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('[role="tab"]', { timeout: 20000 })
  await page.locator('[role="tab"]', { hasText: 'Данные' }).first().click()
  await page.waitForSelector('.people-list .person-row', { timeout: 20000 })
  await page
    .locator('.person-row')
    .filter({ has: page.locator(`.person-row-name:text-is("${personName}")`) })
    .first()
    .click()
  await page.waitForSelector('.media-grid.feed-media-grid', { timeout: 20000 })
  await sleep(300)
}

async function openTile(page, title) {
  await page
    .locator('.media-tile')
    .filter({ has: page.locator(`img[alt="${title}"]`) })
    .first()
    .click()
  await page.waitForSelector('.modal-overlay .modal-image', { timeout: 15000 })
  await sleep(350) // эффект восстановления поворота применился
}

async function closeViewer(page) {
  await page.locator('.modal-overlay .icon-btn[aria-label="Закрыть"]').click()
  await page.waitForSelector('.modal-overlay', { state: 'detached', timeout: 10000 })
  await sleep(200)
}

const stageRotation = (page) =>
  page.evaluate(() => {
    const img = document.querySelector('.modal-overlay .modal-image')
    if (!img) return null
    const m = (img.style.transform || '').match(/rotate\(([-\d.]+)deg\)/)
    return m ? parseFloat(m[1]) : null
  })

// --- Основной прогон ---------------------------------------------------------
const stamp = Date.now()
const titleA = `QA поворот A ${stamp}`
const titleB = `QA поворот B ${stamp}`
let mediaA = null
let mediaB = null
let personName = ''

const browser = await chromium.launch({ headless: true, channel: 'msedge' })
try {
  // ---------- R0: подготовка на реальной БД ----------
  const tree = await (await fetch(`${APP}/api/tree`)).json()
  const person = tree.people && tree.people[0]
  if (!person) throw new Error('в дереве нет людей — зонду некому загрузить тестовые медиа')
  personName = person.name || 'Без имени'
  mediaA = await uploadMedia(person.id, titleA)
  mediaB = await uploadMedia(person.id, titleB)
  rec('R0a', 'upload: новое медиа получает rotation == 0 (дефолт)',
    mediaA.rotation === 0 && mediaB.rotation === 0,
    `A.rotation=${mediaA.rotation} B.rotation=${mediaB.rotation}`)

  const { ctx, page } = await makePage(browser)

  // ---------- R1: поворот → 90° + PATCH ----------
  phase = 'R1'
  await openFeed(page, personName)
  await openTile(page, titleA)
  // Слушатель PATCH-ответа — ДО клика (иначе гонка: ответ может прийти раньше).
  const patchPromise = page
    .waitForEvent('response', {
      predicate: (r) => r.request().method() === 'PATCH' && r.url().includes(`/api/media/${mediaA.id}`),
      timeout: 10000,
    })
    .catch(() => null)
  await page.locator('.modal-overlay .icon-btn[aria-label="Повернуть по часовой"]').click()
  await sleep(300)
  const rot1 = await stageRotation(page)
  rec('R1a', 'поворот CW → transform rotate(90deg)', rot1 === 90, `rotate=${rot1}deg`)
  // PATCH ушёл и вернул rotation == 90.
  const patchResp = await patchPromise
  let patchOk = false
  let patchBody = null
  if (patchResp) {
    try { patchBody = await patchResp.json() } catch { patchBody = null }
    patchOk = patchResp.status() === 200 && patchBody && patchBody.rotation === 90
  }
  rec('R1b', 'PATCH /api/media/{A} → 200, media.rotation == 90', patchOk,
    patchResp ? `${patchResp.status()} rotation=${patchBody?.rotation}` : 'PATCH не пойман')

  // ---------- R2: перезагрузка → восстановление из БД ----------
  phase = 'R2'
  await page.reload({ waitUntil: 'domcontentloaded' })
  await openFeed(page, personName)
  await openTile(page, titleA)
  const rot2 = await stageRotation(page)
  rec('R2a', 'после перезагрузки поворот восстановлен (rotate(90deg))', rot2 === 90,
    `rotate=${rot2}deg`)

  // ---------- R3: ещё поворот → 180°; закрыть/открыть → 180° ----------
  phase = 'R3'
  await page.locator('.modal-overlay .icon-btn[aria-label="Повернуть по часовой"]').click()
  await sleep(300)
  const rot3 = await stageRotation(page)
  rec('R3a', 'второй поворот → rotate(180deg)', rot3 === 180, `rotate=${rot3}deg`)
  await closeViewer(page)
  await openTile(page, titleA)
  const rot3b = await stageRotation(page)
  rec('R3b', 'закрыть/открыть просмотрщик → 180° сохранён', rot3b === 180,
    `rotate=${rot3b}deg`)
  await closeViewer(page)

  // ---------- R4: медиа B не тронуто (per-media) ----------
  phase = 'R4'
  await openTile(page, titleB)
  const rot4 = await stageRotation(page)
  rec('R4a', 'другое медиа B: свой поворот 0° (per-media)', rot4 === 0,
    `rotate=${rot4}deg`)
  await closeViewer(page)

  // ---------- Общее ----------
  phase = 'common'
  rec('C1', 'pageerror = 0 на всех сценариях', pageErrors.length === 0,
    pageErrors.join(' | ') || 'нет ошибок')
  rec('C2', 'нет same-origin мутаций вне белого списка зонда', mutations.length === 0,
    mutations.join(' | ') || 'нет')
  await ctx.close()
} finally {
  // Очистка тестовых медиа — обязательно, живые данные не портим.
  if (mediaA) { try { await deleteMedia(mediaA.id) } catch (e) { console.error('cleanup A:', e.message) } }
  if (mediaB) { try { await deleteMedia(mediaB.id) } catch (e) { console.error('cleanup B:', e.message) } }
  await browser.close()
}

const fail = results.filter((r) => !r.pass)
console.log(`\n=== rotation persist QA: ${results.length - fail.length}/${results.length} PASS ===`)
if (fail.length) {
  console.log('FAILED: ' + fail.map((f) => f.id).join(', '))
  process.exit(1)
}