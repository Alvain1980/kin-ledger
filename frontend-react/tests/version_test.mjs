// version_test.mjs — проверка отображения версии приложения в UI
// (единый источник familytree.__version__ → GET /api/meta.version →
// блок «О проекте» SettingsDrawer, 24.12.2026).
// Запуск: node tests/version_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу backup_test.mjs / drawer_test.mjs: assert + счётчик,
// итог «version_test: N/N PASS», exit 1 при провалах.
//
// Покрытия:
//  V1 i18n — ключ settings.version есть в ru.json и en.json, значения непустые.
//  V2 SettingsDrawer.tsx — версия рендерится из ПРОПА (не хардкод):
//     t('settings.version') + {version}; класс settings-about-version.
//  V3 App.tsx — version прокидывается в SettingsDrawer из meta
//     (/api/meta), а не из константы: version={meta?.version ?? null}.
//  V4 types.ts — ServerMeta содержит поле version (контракт /api/meta).

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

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

const here = (p) => fileURLToPath(new URL(p, import.meta.url))

// ---------- V1 i18n: ключ settings.version ----------
console.log('V1 i18n (ключ settings.version в ru/en):')

const ru = JSON.parse(readFileSync(here('../src/i18n/locales/ru.json'), 'utf8'))
const en = JSON.parse(readFileSync(here('../src/i18n/locales/en.json'), 'utf8'))

t('V1a ключ settings.version существует в обеих локалях и непустой', () => {
  assert.equal(typeof ru['settings.version'], 'string')
  assert.ok(ru['settings.version'].length > 0)
  assert.equal(typeof en['settings.version'], 'string')
  assert.ok(en['settings.version'].length > 0)
  assert.equal(ru['settings.version'], 'Версия')
  assert.equal(en['settings.version'], 'Version')
})

// ---------- V2 SettingsDrawer: версия из пропа ----------
console.log('V2 SettingsDrawer.tsx (версия из пропа, не хардкод):')

const drawerSrc = readFileSync(
  here('../src/components/SettingsDrawer.tsx'),
  'utf8',
)

t('V2a строка версии рендерится из i18n + пропа version', () => {
  assert.ok(
    drawerSrc.includes("t('settings.version')"),
    'нет ключа settings.version в SettingsDrawer',
  )
  assert.ok(
    drawerSrc.includes('{version}'),
    'значение версии не рендерится из пропа',
  )
})

t('V2b версия скрыта, когда prop не задан (нет мета/старый сервер)', () => {
  assert.ok(
    /version &&/.test(drawerSrc),
    'нет условного рендера version (null/undefined не скрывают строку)',
  )
})

t('V2c проп version объявлен в SettingsDrawerProps', () => {
  assert.ok(
    /version\?: string \| null/.test(drawerSrc),
    'проп version не объявлен в интерфейсе пропсов',
  )
})

// ---------- V3 App.tsx: version из /api/meta ----------
console.log('V3 App.tsx (version прокидывается из meta):')

const appSrc = readFileSync(here('../src/App.tsx'), 'utf8')

t('V3a version={meta?.version ?? null} передаётся в SettingsDrawer', () => {
  assert.ok(
    appSrc.includes('version={meta?.version ?? null}'),
    'version не прокидывается из meta в SettingsDrawer',
  )
})

t('V3b мета запрашивается с публичного /api/meta (не константа)', () => {
  assert.ok(
    appSrc.includes("fetch('/api/meta')"),
    'App не запрашивает /api/meta',
  )
})

// ---------- V4 types.ts: контракт ServerMeta ----------
console.log('V4 types.ts (ServerMeta.version):')

const typesSrc = readFileSync(here('../src/api/types.ts'), 'utf8')

t('V4a ServerMeta содержит поле version', () => {
  const metaInterface = /export interface ServerMeta \{([\s\S]*?)\}/.exec(typesSrc)
  assert.ok(metaInterface, 'интерфейс ServerMeta не найден')
  assert.ok(
    /version\?: string/.test(metaInterface[1]),
    'ServerMeta.version отсутствует или не строка',
  )
})

// ---------- итог ----------
console.log('')
console.log(`version_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)