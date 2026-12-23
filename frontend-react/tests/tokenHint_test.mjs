// tokenHint_test.mjs — ЮНИТ-ТЕСТЫ сценарного хинта TokenGate (src/tokenHint.ts
// + строки i18n ru/en), W10, 24.12.2026.
// Запуск: node tests/tokenHint_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу token_test.mjs: assert + счётчик, итог «tokenHint_test: N/N PASS»,
// exit 1 при провалах.
//
// Покрытия:
//  H1 network_mode=true → auth.hint.network (приоритет над token_source).
//  H2 network_mode=false + token_source='file' → auth.hint.file.
//  H3 network_mode=false + token_source='env' → auth.hint.env.
//  H4 token_source=null / отсутствует / meta=null → auth.hint (нейтральный).
//  H5-parity ключи auth.hint{,.network,.file,.env} есть в ru И en локалях.
//  H6-strings содержимое хинтов: file → путь %APPDATA%\KinLedger\token +
//     «Блокнот»/«Notepad»; env → KINLEDGER_TOKEN и БЕЗ утверждения про файл;
//     network → «владельца сервера»/«server owner».
//  H7-rename (решение владельца 24.12.2026): русская локаль оставляет
//     «Родовое»/«Родового» (settings.appName, auth.hint); английская —
//     «Kin Ledger» (auth.hint, settings.appName), без «Родовое».

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { authHintKey } from '../src/tokenHint.ts'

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

function loadLocale(name) {
  const url = new URL(`../src/i18n/locales/${name}.json`, import.meta.url)
  return JSON.parse(readFileSync(url, 'utf8'))
}

const ru = loadLocale('ru')
const en = loadLocale('en')

// ---------- H1–H4: выбор ключа хинта по сценарию ----------

t('H1 network_mode=true → auth.hint.network (приоритет)', () => {
  assert.equal(authHintKey({ network_mode: true, auth_required: true, token_source: 'file' }), 'auth.hint.network')
  assert.equal(authHintKey({ network_mode: true, auth_required: true, token_source: null }), 'auth.hint.network')
})

t('H2 network_mode=false + file → auth.hint.file', () => {
  assert.equal(authHintKey({ network_mode: false, auth_required: true, token_source: 'file' }), 'auth.hint.file')
})

t('H3 network_mode=false + env → auth.hint.env', () => {
  assert.equal(authHintKey({ network_mode: false, auth_required: true, token_source: 'env' }), 'auth.hint.env')
})

t('H4 неизвестный источник / нет meta → auth.hint (нейтральный)', () => {
  assert.equal(authHintKey({ network_mode: false, auth_required: true, token_source: null }), 'auth.hint')
  assert.equal(authHintKey({ network_mode: false, auth_required: true }), 'auth.hint')
  assert.equal(authHintKey({ network_mode: false, auth_required: false }), 'auth.hint')
  assert.equal(authHintKey(null), 'auth.hint')
  assert.equal(authHintKey(undefined), 'auth.hint')
})

// ---------- H5: паритет ключей локалей ----------

t('H5-parity ключи auth.hint* есть в ru и en', () => {
  const keys = ['auth.hint', 'auth.hint.network', 'auth.hint.file', 'auth.hint.env']
  for (const k of keys) {
    assert.ok(typeof ru[k] === 'string' && ru[k].length > 0, `ru: нет ключа ${k}`)
    assert.ok(typeof en[k] === 'string' && en[k].length > 0, `en: нет ключа ${k}`)
  }
})

// ---------- H6: содержимое хинтов ----------

t('H6-strings ru: file → путь + Блокнот; env → KINLEDGER_TOKEN без файла; network → владелец', () => {
  assert.ok(ru['auth.hint.file'].includes('%APPDATA%'), 'ru file: нет пути %APPDATA%')
  assert.ok(ru['auth.hint.file'].includes('KinLedger'), 'ru file: нет KinLedger в пути')
  assert.ok(ru['auth.hint.file'].includes('token'), 'ru file: нет имени файла token')
  assert.ok(ru['auth.hint.file'].includes('Блокнот'), 'ru file: нет упоминания Блокнота')
  assert.ok(ru['auth.hint.env'].includes('KINLEDGER_TOKEN'), 'ru env: нет KINLEDGER_TOKEN')
  assert.ok(!ru['auth.hint.env'].includes('%APPDATA%'), 'ru env: НЕ должен утверждать про файл')
  assert.ok(!ru['auth.hint.env'].includes('Блокнот'), 'ru env: НЕ должен упоминать Блокнот')
  assert.ok(ru['auth.hint.network'].includes('владельца сервера'), 'ru network: нет «владельца сервера»')
})

t('H6-strings en: file → путь + Notepad; env → KINLEDGER_TOKEN без файла; network → server owner', () => {
  assert.ok(en['auth.hint.file'].includes('%APPDATA%'), 'en file: нет пути %APPDATA%')
  assert.ok(en['auth.hint.file'].includes('KinLedger'), 'en file: нет KinLedger в пути')
  assert.ok(en['auth.hint.file'].includes('Notepad'), 'en file: нет упоминания Notepad')
  assert.ok(en['auth.hint.env'].includes('KINLEDGER_TOKEN'), 'en env: нет KINLEDGER_TOKEN')
  assert.ok(!en['auth.hint.env'].includes('%APPDATA%'), 'en env: НЕ должен утверждать про файл')
  assert.ok(en['auth.hint.network'].includes('server owner'), 'en network: нет «server owner»')
})

// ---------- H7: rename решения владельца (ru — «Родовое», en — «Kin Ledger») ----------

t('H7-rename ru: auth.hint и settings.appName оставляют «Родов*»', () => {
  assert.ok(ru['auth.hint'].includes('«Родового»'), 'ru auth.hint: ожидалось «Родового»')
  assert.ok(!ru['auth.hint'].includes('Kin Ledger'), 'ru auth.hint: английское название недопустимо')
  assert.equal(ru['settings.appName'], 'Родовое')
  // Новые хинты product-name не содержат — проверка на всякий случай.
  for (const k of ['auth.hint.network', 'auth.hint.file', 'auth.hint.env']) {
    assert.ok(!ru[k].includes('Kin Ledger'), `ru ${k}: не должно быть «Kin Ledger»`)
  }
})

t('H7-rename en: auth.hint и settings.appName — «Kin Ledger», без «Родов*»', () => {
  assert.ok(en['auth.hint'].includes('Kin Ledger'), 'en auth.hint: ожидалось «Kin Ledger»')
  assert.ok(!en['auth.hint'].includes('Родов'), 'en auth.hint: старое имя недопустимо')
  assert.equal(en['settings.appName'], 'Kin Ledger')
  for (const k of ['auth.hint.network', 'auth.hint.file', 'auth.hint.env']) {
    assert.ok(!en[k].includes('Родов'), `en ${k}: старое имя недопустимо`)
  }
})

console.log(`tokenHint_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)