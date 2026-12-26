// notesScreen_test.mjs — СТАТИЧЕСКИЕ тесты компонента NotesScreen
// (src/screens/NotesScreen.tsx, фича «Заметки», 25.12.2026; WYSIWYG — 25.12.2026).
// Компонент не рендерится в Node (нет DOM), поэтому проверяем контракт исходника:
// импорты API-клиента и санитайзера, i18n-ключи, маркеры сохранения/debounce/
// переключения дерева, contenteditable-редактор, панель форматирования (execCommand
// + queryCommandState/selectionchange) и CSS-гейт рамки редактора (box-sizing,
// фикс бага переполнения, 25.12.2026). Запуск: node --test tests/*.mjs.
//
// По образцу viewPrefs_test.mjs: t() + счётчик, итог «notesScreen_test: N/N PASS».

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

let passed = 0
let failed = 0
function t(name, fn) {
  try {
    fn()
    passed += 1
    console.log('  ok ' + name)
  } catch (e) {
    failed += 1
    console.log('  FAIL ' + name + ': ' + e.message)
  }
}

const here = (p) => fileURLToPath(new URL(p, import.meta.url))
const src = readFileSync(here('../src/screens/NotesScreen.tsx'), 'utf8')
const css = readFileSync(here('../src/styles/app.css'), 'utf8')

// Новые i18n-ключи WYSIWYG-панели (25.12.2026) — для S3 и S10.
const PANEL_KEYS = [
  'notes.format', 'notes.bold', 'notes.italic', 'notes.underline', 'notes.strike',
  'notes.ul', 'notes.ol', 'notes.heading', 'notes.blockText', 'notes.blockH1',
  'notes.blockH2', 'notes.blockH3', 'notes.quote', 'notes.link', 'notes.linkUrl',
  'notes.linkApply', 'notes.linkUnsafe',
]

t('S1 импортирует API-клиент заметок (get/put)', () => {
  assert.match(src, /import \{ getTreeNotes, putTreeNotes \} from '\.\.\/api\/notes\.ts'/)
})

t('S2 ошибки — через тосты (showToast/errMessage, паттерн DataScreen)', () => {
  assert.match(src, /import \{ errMessage, showToast \} from '\.\.\/components\/Toasts'/)
  assert.ok(src.includes('showToast(errMessage(err)'), 'ошибка должна идти в тост')
})

t('S3 используются все i18n-ключи notes.* (базовые + панель WYSIWYG)', () => {
  const keys = [
    'notes.title',
    'notes.placeholder',
    'notes.save',
    'notes.saving',
    'notes.saved',
    'notes.unsaved',
    'notes.loading',
    'notes.noTree',
  ]
  for (const key of keys) {
    assert.ok(src.includes("t('" + key + "')"), 'нет ключа ' + key)
  }
  // Ключи панели: в INLINE_BUTTONS лежат строкой ('notes.bold'), остальные — t('...').
  for (const key of PANEL_KEYS) {
    assert.ok(src.includes("'" + key + "'"), 'нет ключа панели ' + key)
  }
})

t('S4 сохранение: кнопка + debounce (AUTOSAVE_DEBOUNCE_MS)', () => {
  assert.match(src, /AUTOSAVE_DEBOUNCE_MS = 800/)
  assert.match(src, /window\.setTimeout/)
  // Кнопка активна только при изменениях и не во время записи.
  assert.match(src, /disabled=\{saving \|\| !dirty\}/)
})

t('S5 загрузка по treeId; переключение: flush старого дерева', () => {
  assert.match(src, /getTreeNotes\(treeId\)/)
  // Несохранённый HTML при смене дерева уходит в СТАРОЕ дерево (санитизированный).
  assert.match(src, /putTreeNotes\(prev, sanitizeNotesHtml\(textRef\.current\)\)/)
  // deps загрузочного эффекта: treeId/hasId/clearTimer + refreshKey (автообновление
  // по ревизии, 26.12.2026 — смена refreshKey при той же treeId перечитывает заметки)
  // + reloadTick (догоняющий pending-refresh, M2 ревью 26.12.2026).
  assert.match(src, /\[treeId, hasId, clearTimer, refreshKey, reloadTick\]/)
})

t('S6 редактор — contenteditable div (не textarea), placeholder через data-placeholder', () => {
  assert.ok(!src.includes('<textarea'), 'textarea должен быть заменён на contenteditable')
  assert.ok(!src.includes('notes-editor textarea'), 'класс .textarea у редактора больше не нужен')
  assert.match(src, /contentEditable/)
  assert.match(src, /suppressContentEditableWarning/)
  assert.match(src, /className="notes-editor"/)
  assert.match(src, /role="textbox"/)
  assert.match(src, /aria-multiline="true"/)
  assert.match(src, /data-placeholder=\{t\('notes\.placeholder'\)\}/)
  assert.match(src, /onInput=/)
  assert.match(src, /onPaste=/)
  assert.match(src, /onDrop=/)
  // неконтролируемый редактор: HTML ставится только через dangerouslySetInnerHTML (loadedHtml).
  assert.match(src, /dangerouslySetInnerHTML=\{\{ __html: loadedHtml \}\}/)
})

t('S7 панель форматирования: execCommand-команды + активные состояния', () => {
  const commands = [
    'bold', 'italic', 'underline', 'strikeThrough',
    'insertUnorderedList', 'insertOrderedList',
    'formatBlock', 'createLink', 'unlink', 'insertHTML',
  ]
  for (const cmd of commands) {
    assert.ok(src.includes("'" + cmd + "'"), 'нет команды ' + cmd)
  }
  assert.match(src, /document\.execCommand/)
  // Активные состояния кнопок: queryCommandState/Value на selectionchange.
  assert.match(src, /queryCommandState/)
  assert.match(src, /queryCommandValue/)
  assert.match(src, /selectionchange/)
  // Панель — role=toolbar; кнопки гасят mousedown (выделение не теряется).
  assert.match(src, /role="toolbar"/)
  assert.match(src, /onMouseDown=\{\(e\) => e\.preventDefault\(\)\}/)
})

t('S8 санитайзер подключён: импорт + загрузка/вставка/сохранение/ссылка', () => {
  assert.match(src, /import \{ isSafeHref, notesHtmlFromStored, sanitizeNotesHtml, textToHtml \} from '\.\.\/notesHtml\.ts'/)
  // Загрузка: legacy-миграция + санитизация сохранённого HTML.
  assert.match(src, /notesHtmlFromStored\(notes\)/)
  // Вставка из буфера/drop: HTML — через санитайзер, голый текст — экранированный.
  assert.match(src, /sanitizeNotesHtml\(html\)/)
  assert.match(src, /textToHtml\(plain\)/)
  // Сохранение/flush: защитная санитизация.
  assert.match(src, /sanitizeNotesHtml\(textRef\.current\)/)
  // Панель ссылок: политика URL = политика санитайзера.
  assert.match(src, /isSafeHref\(url\)/)
})

t('S9 save/debounce-тайминги не изменились: HTML в refs + dirty-check', () => {
  assert.match(src, /textRef\.current = value/)
  assert.match(src, /value !== savedRef\.current/)
  assert.match(src, /savedRef\.current = accepted/)
  // Браузерный <br>-остаток после полного удаления нормализуется (placeholder :empty).
  assert.match(src, /el\.innerHTML = ''/)
})

t('S10 i18n: ключи панели есть в ru И en (паритет, непустые)', () => {
  const ru = JSON.parse(readFileSync(here('../src/i18n/locales/ru.json'), 'utf8'))
  const en = JSON.parse(readFileSync(here('../src/i18n/locales/en.json'), 'utf8'))
  for (const key of PANEL_KEYS) {
    assert.equal(typeof ru[key], 'string', 'ru: нет ключа ' + key)
    assert.ok(ru[key].length > 0, 'ru: пустой ключ ' + key)
    assert.equal(typeof en[key], 'string', 'en: нет ключа ' + key)
    assert.ok(en[key].length > 0, 'en: пустой ключ ' + key)
  }
})

t('C1 CSS: глобальный reset box-sizing: border-box (фикс бага рамки, 25.12.2026)', () => {
  // Дефолтный content-box + width:100% + padding/border → переполнение контейнера
  // на padding+border. Reset делает padding/border внутри заданной ширины.
  assert.match(css, /\*,\s*\*::before,\s*\*::after\s*\{\s*box-sizing: border-box;/)
})

t('C2 CSS: .notes-editor — box-sizing: border-box явно (рамка влезает при любом размере окна)', () => {
  const m = css.match(/\.notes-editor \{[^}]*\}/)
  assert.ok(m, 'нет правила .notes-editor')
  assert.match(m[0], /box-sizing: border-box;/)
  assert.match(m[0], /width: 100%;/)
  assert.match(m[0], /padding: 12px 16px;/)
  assert.match(m[0], /border: 1px solid/)
})

console.log('notesScreen_test: ' + passed + '/' + (passed + failed) + ' PASS')
if (failed > 0) process.exit(1)
