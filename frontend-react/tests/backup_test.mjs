// backup_test.mjs — ЮНИТ-ТЕСТЫ фронтенд-обвязки бэкапа (волна
// feat/data-backup, пункт C, 24.12.2026): чистые хелперы backupClient.ts,
// desktop-детект backup-методов (desktop.ts), i18n-ключ секции «Данные»
// и wiring'и SettingsDrawer.tsx.
// Запуск: node tests/backup_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу desktopAuth_test.mjs / drawer_test.mjs: assert + счётчик,
// итог «backup_test: N/N PASS», exit 1 при провалах.
//
// Покрытия:
//  T1 parseDownloadFilename — filename="…", RFC 5987 filename*=UTF-8''…
//     (percent-decode), битый percent-encoding → fallback, нет имени → null.
//  T2 treeCounts — люди = people + isolated (эндпоинта /api/people нет),
//     семьи = families; null/undefined/пусто безопасны.
//  T3 getDesktopBackupApi — без window / без pywebview / api без
//     backup_export → null; с backup_export → api (W10-паттерн детекта).
//     ADDITIVE-разделение (feat/import-as-new-tree): детект требует
//     backup_export + backup_pick_* + backup_import_* (выбор пути и импорт
//     разделены — подтверждение в ConfirmDialog делает UI).
//  T4 triggerBlobDownload — вне браузера (Node) no-op, не бросает.
//  T5 i18n — все ключи settings.data* есть в ru.json и en.json, значения
//     непустые, наборы плейсхолдеров {…} совпадают между локалями.
//  T6 SettingsDrawer — секция «Данные» wired: t('settings.data'), оба
//     транспорта (js_api backup_* + HTTP /api/backup/*), детект, desktop-
//     подтверждение (pick → ConfirmDialog → import по пути).
//  T7 backupClient — HTTP-слой ходит через authFetch (bearer-токен),
//     а не через голый fetch.
//  T8 backupClient — browserExport/browserInspect/browserImport через
//     fetch-мок: все поля тел запросов ({mode, path}/{path}) и ответов
//     (manifest/zip_ok/archive; ADDITIVE: trees/people/families/media/
//     needs_restart=false), дефолтное имя при отсутствии заголовка,
//     тексты ошибок бэкенда.

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import {
  browserExport,
  browserImport,
  browserInspect,
  parseDownloadFilename,
  treeCounts,
  triggerBlobDownload,
} from '../src/backupClient.ts'
import { getDesktopBackupApi } from '../src/desktop.ts'

let passed = 0
let failed = 0
function t(name, fn) {
  try {
    fn()
    passed += 1
    console.log(`  ok ${name}`)
  } catch (e) {
    failed += 1
    console.log(`  FAIL ${name}: ${e.message}`)
  }
}

/** Асинхронный вариант t(): для тестов с Promise (fetch-мок, T8). */
async function ta(name, fn) {
  try {
    await fn()
    passed += 1
    console.log(`  ok ${name}`)
  } catch (e) {
    failed += 1
    console.log(`  FAIL ${name}: ${e.message}`)
  }
}

const here = (p) => fileURLToPath(new URL(p, import.meta.url))

// ---------- T1 parseDownloadFilename ----------
console.log('T1 parseDownloadFilename (имя файла из Content-Disposition):')

t('T1a filename="KinLedger-backup-0.2.0-2026-12-24.kinbackup"', () => {
  assert.equal(
    parseDownloadFilename(
      'attachment; filename="KinLedger-backup-0.2.0-2026-12-24.kinbackup"',
    ),
    'KinLedger-backup-0.2.0-2026-12-24.kinbackup',
  )
})

t('T1b filename без кавычек', () => {
  assert.equal(
    parseDownloadFilename('attachment; filename=plain.kinbackup'),
    'plain.kinbackup',
  )
})

t('T1c RFC 5987 filename*=UTF-8\'\' — percent-decode', () => {
  assert.equal(
    parseDownloadFilename("attachment; filename*=UTF-8''%D0%A0.kinbackup"),
    'Р.kinbackup',
  )
})

t('T1d filename*= имеет приоритет над filename=', () => {
  assert.equal(
    parseDownloadFilename(
      "attachment; filename=\"old.kinbackup\"; filename*=UTF-8''new.kinbackup",
    ),
    'new.kinbackup',
  )
})

t('T1e битый percent-encoding в filename* → fallback на filename=', () => {
  assert.equal(
    parseDownloadFilename(
      "attachment; filename=\"fallback.kinbackup\"; filename*=UTF-8''%E0%A4%A",
    ),
    'fallback.kinbackup',
  )
})

t('T1f null / пусто / без filename → null', () => {
  assert.equal(parseDownloadFilename(null), null)
  assert.equal(parseDownloadFilename(''), null)
  assert.equal(parseDownloadFilename('attachment'), null)
})

t('T1g filename с пробелами по краям → обрезается', () => {
  assert.equal(
    parseDownloadFilename('attachment; filename="  a.kinbackup  "'),
    'a.kinbackup',
  )
})

// ---------- T2 treeCounts ----------
console.log('T2 treeCounts (превью импорта через GET /api/tree):')

t('T2a люди = people + isolated, семьи = families', () => {
  const tree = {
    people: [{ id: 'p1' }, { id: 'p2' }],
    isolated: [{ id: 'p3' }],
    families: [{ a: 'p1', b: 'p2' }],
  }
  assert.deepEqual(treeCounts(tree), { people: 3, families: 1 })
})

t('T2b пустое дерево → 0/0', () => {
  assert.deepEqual(treeCounts({ people: [], isolated: [], families: [] }), {
    people: 0,
    families: 0,
  })
})

t('T2c null / undefined / partial → 0/0 (не роняет превью)', () => {
  assert.deepEqual(treeCounts(null), { people: 0, families: 0 })
  assert.deepEqual(treeCounts(undefined), { people: 0, families: 0 })
  assert.deepEqual(treeCounts({ people: [{ id: 'p' }] }), { people: 1, families: 0 })
})

t('T2d null-поля дерева (people/isolated/families: null) → 0/0', () => {
  assert.deepEqual(
    treeCounts({ people: null, isolated: null, families: null }),
    { people: 0, families: 0 },
  )
  assert.deepEqual(treeCounts({ people: [], isolated: null }), {
    people: 0,
    families: 0,
  })
})

// ---------- T3 getDesktopBackupApi ----------
console.log('T3 getDesktopBackupApi (desktop-детект, паттерн W10):')

t('T3a без window → null (Node-рантайм)', () => {
  assert.equal(typeof globalThis.window, 'undefined')
  assert.equal(getDesktopBackupApi(), null)
})

t('T3b браузер: window без pywebview → null', () => {
  globalThis.window = {}
  try {
    assert.equal(getDesktopBackupApi(), null)
  } finally {
    delete globalThis.window
  }
})

t('T3c pywebview есть, api без backup-методов (только get_token) → null', () => {
  globalThis.window = { pywebview: { api: { get_token: async () => 'tok' } } }
  try {
    assert.equal(getDesktopBackupApi(), null)
  } finally {
    delete globalThis.window
  }
})

t('T3d pywebview.api с полным backup-набором → api доступен', () => {
  const api = {
    get_token: async () => 'tok',
    backup_export: async () => ({ ok: true }),
    backup_pick_archive: async () => ({ ok: true, path: 'C:/x.kinbackup' }),
    backup_pick_folder: async () => ({ ok: true, path: 'C:/old' }),
    backup_import_archive: async () => ({ ok: true }),
    backup_import_folder: async () => ({ ok: true }),
  }
  globalThis.window = { pywebview: { api } }
  try {
    const got = getDesktopBackupApi()
    assert.ok(got, 'backup api должен находиться')
    assert.equal(typeof got.backup_export, 'function')
    assert.equal(typeof got.backup_pick_archive, 'function')
    assert.equal(typeof got.backup_pick_folder, 'function')
    assert.equal(typeof got.backup_import_archive, 'function')
    assert.equal(typeof got.backup_import_folder, 'function')
  } finally {
    delete globalThis.window
  }
})

t('T3e частичный набор (только import без pick) → null (контракт полный)', () => {
  // ADDITIVE-разделение (feat/import-as-new-tree): без backup_pick_* импорт
  // не запускается — детект должен вернуть null, а не наполовину рабочий api.
  const api = {
    backup_export: async () => ({ ok: true }),
    backup_import_archive: async () => ({ ok: true }),
    backup_import_folder: async () => ({ ok: true }),
  }
  globalThis.window = { pywebview: { api } }
  try {
    assert.equal(getDesktopBackupApi(), null)
  } finally {
    delete globalThis.window
  }
})

// ---------- T4 triggerBlobDownload ----------
console.log('T4 triggerBlobDownload (вне браузера — no-op):')

t('T4a Node-рантайм без document/window: не бросает', () => {
  assert.equal(typeof globalThis.document, 'undefined')
  triggerBlobDownload(new Blob(['x']), 'x.kinbackup')
})

// ---------- T5 i18n-ключи секции «Данные» ----------
console.log('T5 i18n (ключи settings.data* в ru/en, паритет плейсхолдеров):')

const ru = JSON.parse(readFileSync(here('../src/i18n/locales/ru.json'), 'utf8'))
const en = JSON.parse(readFileSync(here('../src/i18n/locales/en.json'), 'utf8'))

const DATA_KEYS = Object.keys(ru).filter((k) => k.startsWith('settings.data'))

t('T5a ключи settings.data* существуют в обеих локалях и непустые', () => {
  assert.ok(DATA_KEYS.length >= 15, `ожидалось ≥15 ключей, найдено ${DATA_KEYS.length}`)
  for (const key of DATA_KEYS) {
    assert.equal(typeof ru[key], 'string', `ru: ${key} не строка`)
    assert.ok(String(ru[key]).length > 0, `ru: ${key} пустой`)
    assert.equal(typeof en[key], 'string', `en: ${key} отсутствует или не строка`)
    assert.ok(String(en[key]).length > 0, `en: ${key} пустой`)
  }
})

t('T5b паритет плейсхолдеров {…} между локалями', () => {
  const ph = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort()
  for (const key of DATA_KEYS) {
    assert.deepEqual(
      ph(ru[key]),
      ph(en[key]),
      `${key}: наборы плейсхолдеров расходятся`,
    )
  }
})

t('T5c ключевые строки секции на месте (секция/экспорт/импорт/рестарт)', () => {
  assert.equal(ru['settings.data'], 'Данные')
  assert.equal(en['settings.data'], 'Data')
  assert.ok(ru['settings.dataRestartRequired'].includes('Перезапустите приложение'))
  assert.ok(en['settings.dataRestartRequired'].includes('Restart the application'))
  assert.ok(ru['settings.dataImportArchive'].includes('.kinbackup'))
  assert.ok(en['settings.dataImportFolder'].includes('old version'))
})

// ---------- T6 wiring SettingsDrawer ----------
console.log('T6 SettingsDrawer.tsx (секция «Данные» wired):')

const drawerSrc = readFileSync(
  here('../src/components/SettingsDrawer.tsx'),
  'utf8',
)

t('T6a секция рендерит заголовок и hint из i18n', () => {
  assert.ok(drawerSrc.includes("t('settings.data')"), 'нет секции settings.data')
  assert.ok(drawerSrc.includes("t('settings.dataHint')"))
})

t('T6b экспорт: оба транспорта (js_api backup_export + browserExport)', () => {
  assert.ok(drawerSrc.includes('backup_export'))
  assert.ok(drawerSrc.includes('browserExport'))
  assert.ok(drawerSrc.includes('triggerBlobDownload'))
})

t('T6c импорт: inspect → превью → подтверждение → import (browser)', () => {
  assert.ok(drawerSrc.includes('browserInspect'))
  assert.ok(drawerSrc.includes("t('settings.dataImportPreview'"))
  assert.ok(drawerSrc.includes('browserImport'))
  assert.ok(drawerSrc.includes('doImportConfirmed'))
})

t('T6d desktop-импорт: pick-диалог → ConfirmDialog → import по пути', () => {
  assert.ok(drawerSrc.includes('getDesktopBackupApi'))
  assert.ok(drawerSrc.includes('doImportDesktop'))
  // ADDITIVE-разделение: выбор пути (pick) отделён от импорта по пути
  assert.ok(drawerSrc.includes('backup_pick_archive'), 'нет backup_pick_archive')
  assert.ok(drawerSrc.includes('backup_pick_folder'), 'нет backup_pick_folder')
  assert.ok(drawerSrc.includes('backup_import_archive'))
  assert.ok(drawerSrc.includes('backup_import_folder'))
  // подтверждение с путём источника (desktop=true) до записи в БД
  assert.ok(
    drawerSrc.includes("t('settings.dataImportDesktopConfirmText'"),
    'desktop-подтверждение с путём отсутствует',
  )
})

t('T6e needs_restart → сообщение о перезапуске; отмена диалога — тихо', () => {
  assert.ok(drawerSrc.includes("t('settings.dataRestartRequired')"))
  assert.ok(drawerSrc.includes('res.cancelled'), 'обработка отмены диалога отсутствует')
})

t('T6f превью «сейчас» считает через GET /api/tree (people+isolated)', () => {
  assert.ok(drawerSrc.includes("authFetch('/api/tree')"))
  assert.ok(drawerSrc.includes('treeCounts'))
})

// ---------- T7 backupClient: authFetch, не голый fetch ----------
console.log('T7 backupClient.ts (HTTP через authFetch):')

const clientSrc = readFileSync(here('../src/backupClient.ts'), 'utf8')

t('T7a все три эндпоинта через authFetch', () => {
  assert.ok(clientSrc.includes("authFetch('/api/backup/export')"))
  assert.ok(clientSrc.includes("authFetch('/api/backup/inspect'"))
  assert.ok(clientSrc.includes("authFetch('/api/backup/import'"))
})

t('T7b нет прямого fetch( — только через authFetch', () => {
  // голый fetch допустим только как часть authFetch-обёрток; в клиенте
  // запросы к /api/backup/* должны идти исключительно через authFetch.
  const rawFetchCalls = clientSrc.match(/(?<!auth)fetch\(\s*'\/api/g)
  assert.equal(rawFetchCalls, null, 'найдён прямой fetch к /api без authFetch')
})

// ---------- T8 browserExport/browserInspect/browserImport (fetch-мок) ----------
console.log('T8 backupClient: browser-функции через fetch-мок (все поля тел/ответов):')

const realFetch = globalThis.fetch

/** Подменить globalThis.fetch заглушкой с заданным статусом/телом/заголовками. */
function mockFetch(status, body, headers = {}) {
  globalThis.__lastRequest = null
  globalThis.fetch = async (url, init) => {
    globalThis.__lastRequest = { url, init }
    return {
      ok: status >= 200 && status < 300,
      status,
      headers: { get: (k) => headers[String(k).toLowerCase()] ?? null },
      json: async () => body,
      blob: async () => body,
    }
  }
}

try {
  await ta('T8a browserExport: успех → {filename из заголовка, blob}, GET /api/backup/export', async () => {
    mockFetch(200, {}, { 'content-disposition': 'attachment; filename="got.kinbackup"' })
    const out = await browserExport()
    assert.equal(out.filename, 'got.kinbackup')
    assert.ok(out.blob, 'blob должен присутствовать')
    assert.equal(globalThis.__lastRequest.url, '/api/backup/export')
  })

  await ta('T8b browserExport: без Content-Disposition → дефолтное имя', async () => {
    mockFetch(200, {}, {})
    const out = await browserExport()
    assert.equal(out.filename, 'kinledger-backup.kinbackup')
  })

  await ta('T8c browserExport: 409 → исключение с текстом бэкенда', async () => {
    mockFetch(409, { error: 'database is not initialized yet' }, {})
    await assert.rejects(() => browserExport(), /not initialized/)
  })

  await ta('T8d browserInspect: тело {path} отправлено, ответ пропущен целиком', async () => {
    const body = { manifest: { counts: { people: 1 } }, zip_ok: true, archive: '/x.kinbackup' }
    mockFetch(200, body, {})
    const out = await browserInspect('/x.kinbackup')
    assert.deepEqual(out, body)
    assert.equal(JSON.parse(globalThis.__lastRequest.init.body).path, '/x.kinbackup')
  })

  await ta('T8e browserInspect: 400 → исключение с текстом бэкенда', async () => {
    mockFetch(400, { error: 'archive not found: /nope' }, {})
    await assert.rejects(() => browserInspect('/nope'), /archive not found/)
  })

  await ta('T8f browserImport: тело {mode, path}, ADDITIVE-ответ со всеми 5 полями', async () => {
    const body = { trees: 2, people: 5, families: 1, media: 3, needs_restart: false }
    mockFetch(200, body, {})
    const out = await browserImport('folder', 'C:/old-install')
    assert.deepEqual(out, body)
    const sent = JSON.parse(globalThis.__lastRequest.init.body)
    assert.equal(sent.mode, 'folder')
    assert.equal(sent.path, 'C:/old-install')
  })

  await ta('T8g browserImport: 400 unknown mode → ошибка как есть', async () => {
    mockFetch(400, { error: "unknown mode: 'zip'" }, {})
    await assert.rejects(() => browserImport('zip', 'x'), /unknown mode/)
  })
} finally {
  globalThis.fetch = realFetch
  delete globalThis.__lastRequest
}

// ---------- итог ----------
console.log('')
console.log(`backup_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)