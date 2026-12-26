// revision_test.mjs — автообновление фронта при внешних изменениях
// (ревизия GET /api/revision, 26.12.2026).
// Запуск: node tests/revision_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу version_test.mjs / backup_test.mjs: assert + счётчик,
// итог «revision_test: N/N PASS», exit 1 при провалах.
//
// Покрытия:
//  R1 revision.ts — ЧИСТАЯ логика revisionChanged: смена значения,
//     совпадение, prev=null (первый опрос), next=null (ошибка запроса).
//  R2 revision.ts — экспорты getRevision/revisionChanged + запрос на
//     /api/revision через authFetch (не публичный fetch).
//  R3 types.ts — RevisionResponse { revision: number } (контракт).
//  R4 App.tsx — wiring: импорт revision-модуля, опрос интервалом 5000 мс,
//     listener window focus, перезагрузка дерева/заметок/деревьев при смене,
//     синк ревизии перед запросом данных (reloadTree).
//  R5 NotesScreen.tsx — проп refreshKey в deps загрузочного эффекта +
//     guard «не затирать несохранённые правки» + pending-догоняющий refresh
//     (M2, ревью 26.12.2026).

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { revisionChanged } from '../src/api/revision.ts'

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

// ---------- R1 чистая логика revisionChanged ----------
console.log('R1 revisionChanged (чистая логика сравнения):')

t('R1a значение изменилось → true', () => {
  assert.equal(revisionChanged(5, 6), true)
  assert.equal(revisionChanged(0, 1), true)
  assert.equal(revisionChanged(1, 0), true) // откат тоже «изменение» (счётчик немонотонен лишь на бумаге)
})

t('R1b значение совпало → false', () => {
  assert.equal(revisionChanged(5, 5), false)
  assert.equal(revisionChanged(0, 0), false)
})

t('R1c prev=null (ещё не получали) → false: начальная загрузка свежая', () => {
  assert.equal(revisionChanged(null, 5), false)
  assert.equal(revisionChanged(null, 0), false)
})

t('R1d next=null (ошибка запроса) → false: при сбое не перезагружаем', () => {
  assert.equal(revisionChanged(5, null), false)
  assert.equal(revisionChanged(null, null), false)
})

// ---------- R2 revision.ts: экспорты и запрос ----------
console.log('R2 revision.ts (экспорты, authFetch на /api/revision):')

const revSrc = readFileSync(here('../src/api/revision.ts'), 'utf8')

t('R2a модуль экспортирует getRevision и revisionChanged', () => {
  assert.ok(
    /export async function getRevision/.test(revSrc),
    'getRevision не экспортируется',
  )
  assert.ok(
    /export function revisionChanged/.test(revSrc),
    'revisionChanged не экспортируется',
  )
})

t('R2b запрос идёт через authFetch на /api/revision (маршрут под токеном)', () => {
  assert.ok(
    revSrc.includes("authFetch('/api/revision')"),
    'getRevision не запрашивает /api/revision через authFetch',
  )
  // После вырезания вхождений authFetch голый fetch( не остаётся:
  // маршрут закрыт токеном, публичный fetch не годится.
  const stripped = revSrc.replaceAll('authFetch', '')
  assert.ok(
    !/[^A-Za-z]fetch\s*\(/.test(stripped),
    'в revision.ts есть голый fetch (маршрут не публичный)',
  )
})

// ---------- R3 types.ts: контракт ----------
console.log('R3 types.ts (RevisionResponse):')

const typesSrc = readFileSync(here('../src/api/types.ts'), 'utf8')

t('R3a RevisionResponse содержит revision: number', () => {
  const m = /export interface RevisionResponse \{([\s\S]*?)\}/.exec(typesSrc)
  assert.ok(m, 'интерфейс RevisionResponse не найден')
  assert.ok(/revision: number/.test(m[1]), 'RevisionResponse.revision отсутствует или не number')
})

// ---------- R4 App.tsx: wiring ----------
console.log('R4 App.tsx (wiring автообновления):')

const appSrc = readFileSync(here('../src/App.tsx'), 'utf8')

t('R4a App импортирует getRevision и revisionChanged из api/revision', () => {
  assert.ok(
    /import \{[^}]*getRevision[^}]*\} from '\.\/api\/revision'/.test(appSrc),
    'App не импортирует getRevision из ./api/revision',
  )
})

t('R4b опрос с интервалом 5000 мс (window.setInterval)', () => {
  assert.ok(
    /window\.setInterval\([\s\S]{0,80}5000\)/.test(appSrc),
    'нет setInterval(..., 5000) — интервал опроса',
  )
})

t('R4c одноразовая проверка на window focus', () => {
  assert.ok(
    /window\.addEventListener\('focus'/.test(appSrc),
    'нет listenerа window focus',
  )
})

t('R4d при смене ревизии перезагружаются дерево, заметки и список деревьев', () => {
  assert.ok(
    appSrc.includes('revisionChanged(revisionRef.current, next)'),
    'нет сравнения ревизии revisionChanged(revisionRef.current, next)',
  )
  assert.ok(
    /setNotesRefreshKey\(\(k\) => k \+ 1\)/.test(appSrc),
    'нет инкремента notesRefreshKey (перезагрузка заметок)',
  )
  assert.ok(
    /setTreesKey\(\(k\) => k \+ 1\)/.test(appSrc),
    'нет инкремента treesKey (перезагрузка списка деревьев)',
  )
  assert.ok(
    appSrc.includes('refreshKey={notesRefreshKey}'),
    'NotesScreen не получает refreshKey',
  )
})

t('R4e reloadTree синхронизирует ревизию перед запросом данных', () => {
  // own-mutations не должны triggering'ить внешний цикл: синк ДО запроса.
  const m = /const reloadTree = useCallback[\s\S]*?try \{/.exec(appSrc)
  assert.ok(m, 'reloadTree не найден')
  assert.ok(
    /await syncRevision\(\)/.test(m[0]),
    'reloadTree не синхронизирует ревизию перед запросом',
  )
})

// ---------- R5 NotesScreen.tsx: refreshKey + guard ----------
console.log('R5 NotesScreen.tsx (refreshKey + guard dirty):')

const notesSrc = readFileSync(here('../src/screens/NotesScreen.tsx'), 'utf8')

t('R5a проп refreshKey объявлен и входит в deps загрузочного эффекта', () => {
  assert.ok(
    /refreshKey\?: number/.test(notesSrc),
    'проп refreshKey не объявлен',
  )
  assert.ok(
    /\}, \[treeId, hasId, clearTimer, refreshKey, reloadTick\]\)/.test(notesSrc),
    'refreshKey/reloadTick не в deps загрузочного эффекта',
  )
})

t('R5b guard: несохранённые правки не затираются автообновлением', () => {
  assert.ok(
    /prevTreeIdRef\.current === treeId && dirtyRef\.current/.test(notesSrc),
    'нет guardа «тот же treeId + dirty → не перечитывать»',
  )
})

// M2 (ревью 26.12.2026): пропущенный guard'ом refresh НЕ теряется —
// pending-флаг + догоняющий bump reloadTick, когда редактор стал чистым.
t('R5c guard при dirty ставит pending-флаг пропущенного refresh', () => {
  assert.ok(
    /pendingRefreshRef\.current = true/.test(notesSrc),
    'guard не ставит pending-флаг пропущенного refresh',
  )
})

t('R5d догоняющий refresh: чистый редактор + pending → bump reloadTick', () => {
  assert.ok(
    /!dirty && pendingRefreshRef\.current/.test(notesSrc),
    'нет эффекта «pending + чистый редактор → доогнать refresh»',
  )
  assert.ok(
    /setReloadTick\(\(tick\) => tick \+ 1\)/.test(notesSrc),
    'нет bump reloadTick (догоняющий refresh)',
  )
})

// ---------- итог ----------
console.log('')
console.log(`revision_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)
