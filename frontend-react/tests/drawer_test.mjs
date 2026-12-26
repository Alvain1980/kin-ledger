// drawer_test.mjs — ЮНИТ-ТЕСТЫ чистых хелперов PersonDrawer (drawerState.ts).
// Запуск: node tests/drawer_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу place_test.mjs / adapter_test.mjs: assert + счётчик,
// итог «drawer_test: N/N PASS», exit 1 при провалах.
//
// Покрытия (утверждённая спека):
//  T1 collectDiff — live-save PATCH-дифф: trim, только изменившиеся ключи,
//     пустой объект = не PATCH, сброс поля в '' входит в дифф. С дельты
//     20.12.2026 поля name — четыре ФИО-поля (last/first/middle/note);
//     T1h/T1i — ФИО-дифф и joinNameFields (паритет join_person_name).
//  T2 findSpouseId — обе ориентации пары, отсутствие → null, null-пары
//     пропускаются, пустой/undefined список.
//  T3 relativePayloads — формы POST /api/people: +Родитель (child_ids),
//     +Супруг (spouse_id), +Ребёнок (parent_ids [me] / [me, spouse]),
//     неизвестный тип → null.
//  T4 photoFilter — только kind='photo' с непустым url; null/undefined → [].
//  T5 пол — normalizeGender (мусор/'' → null), gender в диффе и trim-снапшоте.
//  T6 parentCandidates — пул (a) поколение-1 и супруги уровня; пул (b) из
//     tree.isolated; исключение себя и потомков (BFS); сортировка ru + tie-break id.
//  T7 currentParentId — привязанная мать/отец по рёбрам; несколько однополых —
//     первый в порядке рёбер; нет привязанного/пустой список → null.
//  T8 parentOptions — текущее значение всегда видно, даже если его нет в пуле.
//  T9 parentChangeAction — add/remove/replace/null (контракт диффа select'а).
//  T11 isInlinePdf — инлайн-просмотр PDF в <iframe>: только локальный /media/… .pdf;
//     внешние http(s)/протокольно-относительные URL, не-PDF и пустые значения → false.
//  T12 хелперы союзов (дельта 26.12.2026 — общие для PersonDrawer «Союзы и
//     браки» и боковой карточки UnionCard): unionDraftFrom/orderToStr — числа
//     в строки черновика (null/undefined → ''); parseMarriageOrder — '' = «без
//     изменений», «целое ≥ 1» валидно, иначе invalid; orderDirty/unionDirty —
//     dirty-логика (независимость полей a/b, '' не dirty); END_REASONS — четыре
//     опции причины окончания.

import assert from 'node:assert/strict'

import {
  SAVE_DEBOUNCE_MS,
  collectDiff,
  currentParentId,
  END_REASONS,
  findSpouseId,
  joinNameFields,
  normalizeGender,
  orderDirty,
  orderToStr,
  parentCandidates,
  parentChangeAction,
  parentOptions,
  parseMarriageOrder,
  photoFilter,
  relativePayloads,
  spouseCandidates,
  trimFields,
  unionDraftFrom,
  unionDirty,
} from '../src/components/drawerState.ts'
import { isInlinePdf } from '../src/api/media.ts'

let passed = 0
let total = 0
const failures = []
function check(name, fn) {
  total++
  try {
    fn()
    passed++
    console.log(`  ok  ${name}`)
  } catch (e) {
    failures.push({ name, message: e.message })
    console.error(`  FAIL ${name}: ${e.message}`)
  }
}

const BASE = {
  last_name: 'Иванова',
  first_name: 'Анна',
  middle_name: 'Петровна',
  name_note: '',
  role: 'Мама',
  years: '1954 — 2010',
  gender: null, // полный trimFields-снапшот: все FIELD_KEYS (gender — в конце)
}

// ---------- T1 collectDiff ----------
console.log('T1 collectDiff (live-save PATCH-дифф):')

check('T1a без изменений → {} (PATCH не нужен)', () => {
  assert.deepEqual(collectDiff({ ...BASE }, { ...BASE }), {})
})

check('T1b trim: разница только в пробелах → {}', () => {
  const current = { ...BASE, first_name: '  Анна ' }
  const lastSaved = { ...BASE }
  assert.deepEqual(collectDiff(current, lastSaved), {})
})

check('T1c изменение нескольких полей → только эти ключи, значения trim-нуты', () => {
  const current = { ...BASE, role: 'Бабушка  ', years: '1954 — 2011' }
  const diff = collectDiff(current, { ...BASE })
  assert.deepEqual(Object.keys(diff).sort(), ['role', 'years'])
  assert.equal(diff.role, 'Бабушка')
  assert.equal(diff.years, '1954 — 2011')
  assert.equal(diff.first_name, undefined)
})

check('T1d сброс поля в пусто → ключ с пустой строкой (PATCH "удалил")', () => {
  const diff = collectDiff({ ...BASE, role: '   ' }, { ...BASE })
  assert.deepEqual(diff, { role: '' })
})

check('T1e пустые значения current тракуются как "" (null-safe)', () => {
  // lastSaved — всегда trimFields-снапшот (все ключи присутствуют).
  const lastSaved = {
    last_name: 'x',
    first_name: '',
    middle_name: '',
    name_note: '',
    role: '',
    years: '',
    gender: null,
  }
  const diff = collectDiff({ last_name: null, role: undefined, years: '' }, lastSaved)
  assert.deepEqual(diff, { last_name: '' })
})

check('T1f SAVE_DEBOUNCE_MS = 500 (паритет legacy)', () => {
  assert.equal(SAVE_DEBOUNCE_MS, 500)
})

check('T1g trimFields: текстовые поля trim-нуты, пол проходит как есть', () => {
  assert.deepEqual(
    trimFields({
      last_name: ' a ',
      first_name: ' b ',
      middle_name: ' c ',
      name_note: ' d ',
      role: ' e ',
      years: ' f ',
      gender: 'm',
    }),
    {
      last_name: 'a',
      first_name: 'b',
      middle_name: 'c',
      name_note: 'd',
      role: 'e',
      years: 'f',
      gender: 'm',
    },
  )
})

// Дельта 20.12.2026: ФИО-поля в диффе и joinNameFields (паритет
// бэкендового join_person_name).
check('T1h collectDiff: правка одного ФИО-поля → только этот ключ', () => {
  const diff = collectDiff({ ...BASE, last_name: 'Петрова' }, { ...BASE })
  assert.deepEqual(diff, { last_name: 'Петрова' })
})

check('T1i joinNameFields: «Фамилия Имя Отчество (note)», пустые части пропускаются', () => {
  assert.equal(
    joinNameFields({ last_name: 'Иванова', first_name: 'Анна', middle_name: 'Петровна', name_note: '' }),
    'Иванова Анна Петровна',
  )
  assert.equal(
    joinNameFields({ last_name: '', first_name: 'Анна', middle_name: '', name_note: '(фамилия неизвестна)' }),
    'Анна (фамилия неизвестна)',
  )
  assert.equal(
    joinNameFields({ last_name: ' Соколова ', first_name: '  ', middle_name: 'Матвеевич', name_note: ' (урожд. Смирнова)' }),
    'Соколова Матвеевич (урожд. Смирнова)',
  )
  // Регрессионные края (паритет бэкенд-бага с note-only базой): note при пустой
  // базе — без ведущего пробела (trim); only-middle — часть как есть.
  assert.equal(
    joinNameFields({ last_name: '', first_name: '', middle_name: '', name_note: ' (урожд. Соколова) ' }),
    '(урожд. Соколова)',
  )
  assert.equal(
    joinNameFields({ last_name: '', first_name: '', middle_name: ' Иванович ', name_note: '' }),
    'Иванович',
  )
  assert.equal(joinNameFields({ last_name: '', first_name: '', middle_name: '', name_note: '' }), '')
})

// ---------- T2 findSpouseId ----------
console.log('T2 findSpouseId (tree.families, пары a<b):')

const FAMILIES = [
  { a: 'A', b: 'B' },
  { a: 'C', b: 'D' },
]

check('T2a обе ориентации пары', () => {
  assert.equal(findSpouseId('A', FAMILIES), 'B')
  assert.equal(findSpouseId('B', FAMILIES), 'A')
  assert.equal(findSpouseId('D', FAMILIES), 'C')
})

check('T2b супруга нет → null', () => {
  assert.equal(findSpouseId('Z', FAMILIES), null)
})

check('T2c null-пары в списке пропускаются (legacy `if (!pair) continue`)', () => {
  assert.equal(findSpouseId('C', [null, { a: 'C', b: 'D' }]), 'D')
})

check('T2d пустой список / undefined → null', () => {
  assert.equal(findSpouseId('A', []), null)
  assert.equal(findSpouseId('A', undefined), null)
})

// ---------- T3 relativePayloads ----------
console.log('T3 relativePayloads (формы POST /api/people):')

check('T3a +Родитель: {name:"Родитель", child_ids:[me]}, связей spouse/parent нет', () => {
  const p = relativePayloads('parent', 'me', 'sp')
  assert.deepEqual(p, { name: 'Родитель', child_ids: ['me'] })
  assert.equal(p.parent_ids, undefined)
  assert.equal(p.spouse_id, undefined)
})

check('T3b +Супруг: {name:"Супруг(а)", spouse_id: me} (spouseId игнорируется)', () => {
  const p = relativePayloads('spouse', 'me', 'other')
  assert.deepEqual(p, { name: 'Супруг(а)', spouse_id: 'me' })
  assert.equal(p.parent_ids, undefined)
  assert.equal(p.child_ids, undefined)
})

check('T3c +Ребёнок без супруга: parent_ids = [me]', () => {
  const p = relativePayloads('child', 'me', null)
  assert.deepEqual(p, { name: 'Новый родственник', parent_ids: ['me'] })
  assert.equal(p.spouse_id, undefined)
})

check('T3d +Ребёнок с супругом: parent_ids = [me, spouse] (порядок me → spouse)', () => {
  const p = relativePayloads('child', 'me', 'sp')
  assert.deepEqual(p, { name: 'Новый родственник', parent_ids: ['me', 'sp'] })
  assert.equal(p.child_ids, undefined)
})

check('T3e неизвестный тип → null (создание не запускается)', () => {
  assert.equal(relativePayloads('grandparent', 'me', null), null)
})

// ---------- T4 photoFilter ----------
console.log('T4 photoFilter (пикер «Из архива»):')

const MEDIA = [
  { id: 'm1', person_id: 'p', kind: 'photo', title: '', description: '', url: '/media/p/1.jpg', source_path: null, created_at: '' },
  { id: 'm2', person_id: 'p', kind: 'video', title: 'Видео', description: '', url: '/media/p/2.mp4', source_path: null, created_at: '' },
  { id: 'm3', person_id: 'p', kind: 'photo', title: 'Без урла', description: '', url: '', source_path: null, created_at: '' },
  { id: 'm4', person_id: 'p', kind: 'photo', title: 'Две', description: '', url: 'https://x/y.jpg', source_path: null, created_at: '' },
  { id: 'm5', person_id: 'p', kind: 'doc', title: 'PDF', description: '', url: '/media/p/5.pdf', source_path: null, created_at: '' },
]

check('T4a только photo с непустым url (порядок сохранён)', () => {
  const photos = photoFilter(MEDIA)
  assert.deepEqual(photos.map((m) => m.id), ['m1', 'm4'])
})

check('T4b пустой список → []', () => {
  assert.deepEqual(photoFilter([]), [])
})

check('T4c null / undefined → [] (person.media может отсутствовать)', () => {
  assert.deepEqual(photoFilter(null), [])
  assert.deepEqual(photoFilter(undefined), [])
})

// ---------- T5 пол (select «Не указан»/«Мужской»/«Женский») ----------
console.log('T5 normalizeGender + gender в диффе/снапшоте:')

check('T5a normalizeGender: пропускаются только m/f', () => {
  assert.equal(normalizeGender('m'), 'm')
  assert.equal(normalizeGender('f'), 'f')
})

check('T5b normalizeGender: null/пусто/мусор/undefined → null (не пустая строка)', () => {
  assert.equal(normalizeGender(null), null)
  assert.equal(normalizeGender(''), null)
  assert.equal(normalizeGender('x'), null)
  assert.equal(normalizeGender('M'), null)
  assert.equal(normalizeGender(undefined), null)
})

check('T5c trimFields: пол нормализуется, не триммерится', () => {
  assert.equal(trimFields({ ...BASE, gender: 'f' }).gender, 'f')
  assert.equal(trimFields({ ...BASE, gender: null }).gender, null)
  assert.equal(trimFields({ ...BASE, gender: 'zzz' }).gender, null)
})

check('T5d collectDiff: смена пола → ключ gender с значением как есть', () => {
  const diff = collectDiff({ ...BASE, gender: 'm' }, { ...BASE, gender: null })
  assert.deepEqual(diff, { gender: 'm' })
})

check('T5e collectDiff: пол не менялся → ключа gender нет в диффе', () => {
  const base = { ...BASE, gender: 'f' }
  assert.deepEqual(collectDiff({ ...base }, { ...base }), {})
})

check('T5f collectDiff: m → «Не указан» (null) входит в дифф', () => {
  const diff = collectDiff({ ...BASE, gender: null }, { ...BASE, gender: 'm' })
  assert.deepEqual(diff, { gender: null })
})

check('T5g collectDiff: мусор нормализуется в null (M против null → без диффа)', () => {
  const diff = collectDiff({ ...BASE, gender: 'M' }, { ...BASE, gender: null })
  assert.deepEqual(diff, {})
})

// ---------- T6 parentCandidates (пулы (a)+(b), исключения, сортировка) ----------
console.log('T6 parentCandidates (кандидаты «Мать»/«Отец»):')

/** Минимальная персона для чистых хелперов (используются id/name/gender). */
const P = (id, name, gender) => ({
  id, name, role: '', years: '', bio: '', gender,
  photo: null, photo_alt: '', created_at: '', updated_at: '',
})

// Граф для пула (a): дедушка pa + бабушка ma (gen 0) → me (gen 1);
// супруг me — sp (gen 1: равенство поколений брака); ребёнок me — kid (gen 2).
// computeGenerationRows: якорь = пара (ma,pa) (max span), gen: ma=0, pa=0,
// me=1, sp=1, kid=2 — конфликтов нет.
const FAM_PEOPLE = [
  P('pa', 'Пётр Сидорович', 'm'),
  P('ma', 'Мария Петровна', 'f'),
  P('me', 'Иван Петрович', 'm'),
  P('sp', 'Ольга Ивановна', 'f'),
  P('kid', 'Малыш Иванович', 'm'),
]
const FAM_PC = [
  { parent_id: 'pa', child_id: 'me' },
  { parent_id: 'ma', child_id: 'me' },
  { parent_id: 'me', child_id: 'kid' },
]
const FAM_FAM = [{ a: 'ma', b: 'pa' }, { a: 'me', b: 'sp' }]
// Пул (b): изолированный (ноль рёбер) приходит из tree.isolated, не из people.
const FAM_ISO = [P('fyodor', 'Смирнов Фёдор Игнатьевич', 'm')]

check('T6a пул (a): поколение на один выше входит (pa, ma), супруги уровня тоже; ' +
      'своё поколение (sp) и потомок (kid) — нет', () => {
  const ids = parentCandidates('me', FAM_PEOPLE, FAM_PC, FAM_FAM, FAM_ISO).map((p) => p.id)
  assert.ok(ids.includes('pa'), 'дедушка (gen 0) должен быть кандидатом')
  assert.ok(ids.includes('ma'), 'бабушка (gen 0, spouse уровня) должна быть кандидатом')
  assert.ok(!ids.includes('me'), 'себя не предлагаем')
  assert.ok(!ids.includes('sp'), 'супруг моего поколения (gen 1) — не кандидат')
  assert.ok(!ids.includes('kid'), 'потомок — не кандидат')
})

check('T6b пул (b): изолированный из tree.isolated входит, даже когда пул (a) пуст', () => {
  // Редактируем pa (gen 0): пул (a) = gen -1 → пуст; остаётся только пул (b).
  const ids = parentCandidates('pa', FAM_PEOPLE, FAM_PC, FAM_FAM, FAM_ISO).map((p) => p.id)
  assert.deepEqual(ids, ['fyodor'])
  // И в общем случае изолированный присутствует:
  const idsMe = parentCandidates('me', FAM_PEOPLE, FAM_PC, FAM_FAM, FAM_ISO).map((p) => p.id)
  assert.ok(idsMe.includes('fyodor'), 'изолированный должен входить в кандидатов')
})

check('T6c себя не предлагаем (изолированный редактирует сам себя)', () => {
  const ids = parentCandidates('fyodor', [], [], [], FAM_ISO).map((p) => p.id)
  assert.deepEqual(ids, [])
})

check('T6d потомков исключаем (BFS): цикл x1↔x2 — при правке x2 кандидатом ' +
      'становится x1 (gen 0), но он потомок по ребру цикла → пустой список', () => {
  const cycPeople = [P('x1', 'Цикл Первый', 'm'), P('x2', 'Цикл Второй', 'm')]
  const cycPc = [
    { parent_id: 'x1', child_id: 'x2' },
    { parent_id: 'x2', child_id: 'x1' },
  ]
  const ids = parentCandidates('x2', cycPeople, cycPc, [], []).map((p) => p.id)
  assert.deepEqual(ids, [])
})

check('T6e сортировка по имени (ru) + tie-break по id', () => {
  // Пул (a): Анна (b1) и Борис (a2) — gen 0; пул (b): Виктор (z9) и два
  // однофамильца Гаврила (bb, aa) — tie-break по id: aa < bb.
  const sortPeople = [
    P('b1', 'Анна Сергеевна', 'f'),
    P('a2', 'Борис Сергеевич', 'm'),
    P('c3', 'Иван Иванович', 'm'),
  ]
  const sortPc = [
    { parent_id: 'b1', child_id: 'c3' },
    { parent_id: 'a2', child_id: 'c3' },
  ]
  const sortFam = [{ a: 'a2', b: 'b1' }]
  const sortIso = [P('z9', 'Виктор Петрович', 'm'), P('bb', 'Гаврила', 'm'), P('aa', 'Гаврила', 'm')]
  const ids = parentCandidates('c3', sortPeople, sortPc, sortFam, sortIso).map((p) => p.id)
  assert.deepEqual(ids, ['b1', 'a2', 'z9', 'aa', 'bb'])
})

// ---------- T7 currentParentId ----------
console.log('T7 currentParentId (привязанная мать/отец по рёбрам):')

const CP_PEOPLE = [
  P('m1', 'Анна', 'f'),
  P('f1', 'Борис', 'm'),
  P('g1', 'Галина', 'f'),
  P('c1', 'Иван', 'm'),
]

check('T7a мать = родитель с gender f, отец = родитель с gender m', () => {
  const pc = [
    { parent_id: 'f1', child_id: 'c1' },
    { parent_id: 'm1', child_id: 'c1' },
    { parent_id: 'g1', child_id: 'c1' },
  ]
  assert.equal(currentParentId('c1', 'mother', CP_PEOPLE, pc), 'm1')
  assert.equal(currentParentId('c1', 'father', CP_PEOPLE, pc), 'f1')
})

check('T7b несколько однополых родителей — первый в порядке parent_child', () => {
  const pc = [
    { parent_id: 'g1', child_id: 'c1' }, // Галина — ПЕРВАЯ женская рёбра
    { parent_id: 'm1', child_id: 'c1' },
  ]
  assert.equal(currentParentId('c1', 'mother', CP_PEOPLE, pc), 'g1')
})

check('T7c привязанного родителя нет → null', () => {
  const pc = [{ parent_id: 'f1', child_id: 'c1' }]
  assert.equal(currentParentId('c1', 'mother', CP_PEOPLE, pc), null)
  assert.equal(currentParentId('c1', 'father', CP_PEOPLE, pc), 'f1')
})

check('T7d у персоны нет рёбер → null для обеих ролей', () => {
  const pc = [{ parent_id: 'f1', child_id: 'other' }]
  assert.equal(currentParentId('c1', 'mother', CP_PEOPLE, pc), null)
  assert.equal(currentParentId('c1', 'father', CP_PEOPLE, pc), null)
})

check('T7e пустой/undefined список рёбер → null', () => {
  assert.equal(currentParentId('c1', 'mother', CP_PEOPLE, []), null)
  assert.equal(currentParentId('c1', 'father', CP_PEOPLE, undefined), null)
})

check('T7f сломанное ребро (родителя нет в people) → null', () => {
  const pc = [{ parent_id: 'zz-zanet', child_id: 'c1' }]
  assert.equal(currentParentId('c1', 'mother', CP_PEOPLE, pc), null)
  assert.equal(currentParentId('c1', 'father', CP_PEOPLE, pc), null)
})

// ---------- T8 parentOptions (гарантия видимости текущего значения) ----------
console.log('T8 parentOptions (текущее значение всегда в опциях):')

check('T8a текущее значение есть среди кандидатов → список как есть', () => {
  const ma = FAM_PEOPLE[1]
  const pa = FAM_PEOPLE[0]
  const opts = parentOptions('ma', [ma, pa], FAM_PEOPLE)
  assert.deepEqual(opts.map((p) => p.id), ['ma', 'pa'])
})

check('T8b привязанный родитель НЕ попал в пул (аномалия данных) → добавлен в конец', () => {
  // ma в пуле, pa (привязанный отец) по какой-то аномалии поколений не входит.
  const ma = FAM_PEOPLE[1]
  const pa = FAM_PEOPLE[0]
  const opts = parentOptions('pa', [ma], FAM_PEOPLE)
  assert.deepEqual(opts.map((p) => p.id), ['ma', 'pa'])
})

check('T8c нет привязанного значения → кандидаты без изменений', () => {
  const ma = FAM_PEOPLE[1]
  const opts = parentOptions(null, [ma], FAM_PEOPLE)
  assert.deepEqual(opts.map((p) => p.id), ['ma'])
})

check('T8d привязанный id отсутствует даже в people (сломанные данные) → кандидаты как есть', () => {
  const ma = FAM_PEOPLE[1]
  const opts = parentOptions('zz-zanet', [ma], FAM_PEOPLE)
  assert.deepEqual(opts.map((p) => p.id), ['ma'])
})

// ---------- T9 parentChangeAction (дифф выбора select'а) ----------
console.log('T9 parentChangeAction (add/remove/replace/null):')

check('T9a выбор нового родителя при отсутствии привязки → add', () => {
  assert.deepEqual(parentChangeAction(null, 'p1'), { kind: 'add', parentId: 'p1' })
})

check('T9b смена одного родителя на другого → replace (remove старого + add нового: ' +
      'select однозначный, смена = замена)', () => {
  assert.deepEqual(parentChangeAction('p1', 'p2'), { kind: 'replace', removeId: 'p1', addId: 'p2' })
})

check('T9c пустая опция при привязанном → remove', () => {
  assert.deepEqual(parentChangeAction('p1', ''), { kind: 'remove', parentId: 'p1' })
})

check('T9d выбор текущего значения → null (запрос не нужен)', () => {
  assert.equal(parentChangeAction('p1', 'p1'), null)
})

check('T9e пусто при отсутствии привязки → null (запрос не нужен)', () => {
  assert.equal(parentChangeAction(null, ''), null)
})

console.log('T10 spouseCandidates (кандидаты «привязать существующего супруга»):')

// Граф: дедушка (pa) + бабушка (ma) → отец (fa) и тётя (si, их дочь); fa + мать
// (mo) → me (me). Изолированный: fedor. Прямая кровь me: fa, mo (родители) +
// pa, ma (дедушки/бабушки). Тётя si — боковая связь (не прямая кровь) → кандидат.
const SPOUSE_PEOPLE = [
  P('pa', 'Дед Пётр', 'm'),
  P('ma', 'Бабка Маша', 'f'),
  P('fa', 'Папа Иван', 'm'),
  P('mo', 'Мама Оля', 'f'),
  P('si', 'Тетя Аня', 'f'),
  P('me', 'Я Саша', 'm'),
]
const SPOUSE_PC = [
  { parent_id: 'pa', child_id: 'fa' },
  { parent_id: 'ma', child_id: 'fa' },
  { parent_id: 'pa', child_id: 'si' },
  { parent_id: 'ma', child_id: 'si' },
  { parent_id: 'fa', child_id: 'me' },
  { parent_id: 'mo', child_id: 'me' },
]
const SPOUSE_ISO = [P('fedor', 'Федя Смирнов', 'm')]

check('T10a исключает себя и прямую кровь (предки: родители + дедушки/бабушки)', () => {
  const ids = spouseCandidates('me', SPOUSE_PEOPLE, SPOUSE_PC, SPOUSE_ISO).map((p) => p.id)
  assert.ok(!ids.includes('me'), 'себя не предлагаем')
  assert.ok(!ids.includes('fa'), 'отец (предок) — не кандидат')
  assert.ok(!ids.includes('mo'), 'мать (предок) — не кандидат')
  assert.ok(!ids.includes('pa'), 'дед (предок) — не кандидат')
  assert.ok(!ids.includes('ma'), 'бабка (предок) — не кандидат')
})

check('T10b боковая ветвь (тётя — не прямая кровь) и изолированный входят', () => {
  const ids = spouseCandidates('me', SPOUSE_PEOPLE, SPOUSE_PC, SPOUSE_ISO).map((p) => p.id)
  assert.ok(ids.includes('si'), 'тётя (боковая связь) — кандидат')
  assert.ok(ids.includes('fedor'), 'изолированный — кандидат')
})

check('T10c потомков исключаем (BFS вниз): ребёнок редактируемого — не кандидат', () => {
  const ppl = [P('me', 'Я Саша', 'm'), P('kid', 'Сын Ваня', 'm'), P('oth', 'Сторонний', 'm')]
  const pc = [{ parent_id: 'me', child_id: 'kid' }]
  const ids = spouseCandidates('me', ppl, pc, []).map((p) => p.id)
  assert.ok(!ids.includes('kid'), 'потомок — не кандидат')
  assert.ok(ids.includes('oth'), 'некровный — кандидат')
})

check('T10d пустые/NULL рёбра → все, кроме себя (кровь определить не из чего)', () => {
  const ids = spouseCandidates('me', SPOUSE_PEOPLE, [], []).map((p) => p.id)
  assert.ok(!ids.includes('me'))
  assert.equal(ids.length, SPOUSE_PEOPLE.length - 1)
  // null-safe: people/isolated могут быть null/undefined.
  assert.deepEqual(spouseCandidates('me', [], null, undefined), [])
})

check('T10e сортировка по имени (ru) + tie-break по id', () => {
  const ppl = [
    P('z1', 'Яков', 'm'),
    P('a1', 'Анна', 'f'),
    P('b1', 'Борис', 'm'),
    P('c1', 'Гаврила', 'm'),
    P('c2', 'Гаврила', 'm'),
  ]
  const ids = spouseCandidates('me', ppl, [], []).map((p) => p.id)
  assert.deepEqual(ids, ['a1', 'b1', 'c1', 'c2', 'z1'])
})

// ---------- T11 isInlinePdf (инлайн-просмотр PDF в <iframe>) ----------
console.log('T11 isInlinePdf (инлайн-просмотр локального PDF в <iframe>):')

check('T11a локальный /media/… .pdf → true (с квери и без)', () => {
  assert.equal(isInlinePdf('/media/p1/file.pdf'), true)
  assert.equal(isInlinePdf('/media/p1/file.pdf?x=1'), true)
})

check('T11b внешние http(s)/протокольно-относительные URL → false (сервер может слать X-Frame-Options)', () => {
  assert.equal(isInlinePdf('https://x.com/f.pdf'), false)
  assert.equal(isInlinePdf('http://x.com/f.pdf'), false)
  assert.equal(isInlinePdf('//x.com/f.pdf'), false)
})

check('T11c не-PDF и пустые значения → false', () => {
  assert.equal(isInlinePdf('/media/p1/file.docx'), false)
  assert.equal(isInlinePdf(null), false)
  assert.equal(isInlinePdf(undefined), false)
  assert.equal(isInlinePdf(''), false)
})

// ---------- T12: хелперы союзов (дельта 26.12.2026) ----------

const FAMILY_U = {
  id: 'fam-1',
  a: 'p1',
  b: 'p2',
  marriage_date: '1950',
  end_date: '',
  end_reason: '',
  note: '',
  marriage_order_a: 1,
  marriage_order_b: 2,
}

check('T12a unionDraftFrom — черновик из значений семьи (числа → строки; null → \'\')', () => {
  const d = unionDraftFrom(FAMILY_U)
  assert.equal(d.marriage_date, '1950')
  assert.equal(d.marriage_order_a, '1')
  assert.equal(d.marriage_order_b, '2')
  const d2 = unionDraftFrom({ ...FAMILY_U, marriage_order_a: null, marriage_order_b: undefined })
  assert.equal(d2.marriage_order_a, '')
  assert.equal(d2.marriage_order_b, '')
})

check('T12b parseMarriageOrder — \'\' = «без изменений» (value null, invalid false)', () => {
  assert.deepEqual(parseMarriageOrder(''), { value: null, invalid: false })
  assert.deepEqual(parseMarriageOrder('   '), { value: null, invalid: false })
})

check('T12c parseMarriageOrder — целое ≥ 1 валидно (trim, ведущий ноль)', () => {
  assert.deepEqual(parseMarriageOrder('1'), { value: 1, invalid: false })
  assert.deepEqual(parseMarriageOrder(' 3 '), { value: 3, invalid: false })
  assert.deepEqual(parseMarriageOrder('07'), { value: 7, invalid: false })
})

check('T12d parseMarriageOrder — 0, отрицательное, дробное, мусор → invalid', () => {
  assert.equal(parseMarriageOrder('0').invalid, true)
  assert.equal(parseMarriageOrder('-2').invalid, true)
  assert.equal(parseMarriageOrder('2.5').invalid, true)
  assert.equal(parseMarriageOrder('abc').invalid, true)
  assert.equal(parseMarriageOrder('0').value, null)
})

check('T12e orderDirty — независимая проверка a/b; \'\' = «без изменений»', () => {
  const d0 = unionDraftFrom(FAMILY_U)
  assert.equal(orderDirty(d0, FAMILY_U), false)
  assert.equal(orderDirty({ ...d0, marriage_order_a: '2' }, FAMILY_U), true) // 1 → 2
  assert.equal(orderDirty({ ...d0, marriage_order_b: '' }, FAMILY_U), false) // '' = без изменений
  assert.equal(orderDirty({ ...d0, marriage_order_a: '' }, FAMILY_U), false)
  // Неизвестный порядок (null → '') + черновик '1' — изменение (номер задан)
  const fNull = { ...FAMILY_U, marriage_order_a: null }
  assert.equal(orderDirty(unionDraftFrom(fNull), fNull), false)
  assert.equal(orderDirty({ ...unionDraftFrom(fNull), marriage_order_a: '1' }, fNull), true)
})

check('T12f unionDirty — любое поле отличается; равный черновик → false', () => {
  const d0 = unionDraftFrom(FAMILY_U)
  assert.equal(unionDirty(d0, FAMILY_U), false)
  assert.equal(unionDirty({ ...d0, marriage_date: '1951' }, FAMILY_U), true)
  assert.equal(unionDirty({ ...d0, end_date: '1960' }, FAMILY_U), true)
  assert.equal(unionDirty({ ...d0, end_reason: 'divorce' }, FAMILY_U), true)
  assert.equal(unionDirty({ ...d0, note: 'x' }, FAMILY_U), true)
  assert.equal(unionDirty({ ...d0, marriage_order_a: '5' }, FAMILY_U), true)
  assert.equal(unionDirty({ ...d0, marriage_order_b: '5' }, FAMILY_U), true)
  // Сброс номера в '' — не dirty (PATCH None-поля не трогает)
  assert.equal(unionDirty({ ...d0, marriage_order_a: '' }, FAMILY_U), false)
})

check('T12g END_REASONS — четыре опции, значения в контракте Family', () => {
  assert.deepEqual(END_REASONS.map((r) => r.value), ['', 'divorce', 'death', 'other'])
  assert.equal(END_REASONS.every((r) => typeof r.labelKey === 'string' && r.labelKey.length > 0), true)
})

check('T12h orderToStr — null/undefined → \'\', число → строка', () => {
  assert.equal(orderToStr(null), '')
  assert.equal(orderToStr(undefined), '')
  assert.equal(orderToStr(3), '3')
})

// ---------- итог ----------
console.log('')
if (failures.length > 0) {
  console.error(`drawer_test: ${passed}/${total} PASS — ${failures.length} провал(ов):`)
  for (const f of failures) console.error(`  FAIL ${f.name}: ${f.message}`)
  process.exit(1)
} else {
  console.log(`drawer_test: ${passed}/${total} PASS`)
}
