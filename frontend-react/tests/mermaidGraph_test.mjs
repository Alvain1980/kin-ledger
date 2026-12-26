// mermaidGraph_test.mjs — ЮНИТ-ТЕСТЫ генератора mermaid-текста графа (mermaidGraph.ts).
// Запуск: node tests/mermaidGraph_test.mjs   (Node ≥ 23.6 — type stripping для .ts)
//
// По образцу search_test.mjs / drawer_test.mjs: assert + счётчик,
// итог «mermaidGraph_test: N/N PASS», exit 1 при провалах.
//
// Фикстура — маленькое дерево (inline):
//   u1 Петров Иван (1890 — 1965)   — два брака: U0 с u2, U1 с u3
//   u2 Петрова Мария (1892 — 1970) — жена в U0, мать ребёнка u4
//   u3 Смирнова Анна (урожд. Кузьмина) (1920) — жена в U1, девичья фамилия
//      в скобках (дополнение отдельной строкой в TD-метке)
//   u4 Кузнецова Ольга (без годов) — ребёнок (от брака U0 и от u5 напрямую)
//   u5 Jean "Le Simple" (без годов)— родитель БЕЗ брака + кавычка в метке
// Имена — в официальном стиле (фамилия первой): так работает splitName.
//
// Покрытия:
//  T1 первая строка graph TD; узлы людей и браков с правильными метками (en-dash).
//  T2 экранирование кавычки в метке → #quot;.
//  T3 рёбра: супруг→узел брака от обоих; ребёнок от брака — от узла брака;
//     родитель без брака → прямое ребро; нет прямого ребра от состоящего в браке.
//  T4 человек с двумя браками: два узла брака, оба соединены с ним и супругами.
//  T5 personNodeId уникален и покрывает всех людей; unions покрывают все пары.
//  T6 clickDirectives в форме click P<i> call __ftPerson("<uuid>");
//     в text нет подстрок «click » и «classDef ».
//  T7 kinOf: родители+дети+супруги и узлы браков; неизвестный uuid → пусто.
//  T8 детерминизм: два вызова на одном tree → идентичный text; tree не мутируется.
//  T9 formatYears: только 4-значные группы; полная дата → годы en-dash (QA-фикс).
//  T10 svgFilename: sanitize имени семьи + '_graf.svg'; пустое → 'familytree'.
//  T11 dir: первая строка «graph LR» при dir=LR; по умолчанию «graph TD».
//  T12 † в метке человека с двумя годами жизни; один год / без годов — без †.
//  T13 строка периода на плашке брака (+T13b note вне графа).
//  T14 правило атрибуции детей: кейсы а/б/в.
//  T15 familyKinOf: супруги и дети семьи по узлу U<i> (правило атрибуции
//     18.12 — те же дети, что получают рёбра от узла семьи в buildMermaid);
//     неизвестный/битый id → пусто; tree не мутируется.
//  T16 death-only years («ум. …»): компактный «-1936» без скобок и † (LR «Имя -1936»,
//     TD-строка «-1936»); голый «ум.» → только имя (A2).

import assert from 'node:assert/strict'

import { buildMermaid, clickDirectives, familyKinOf, kinOf, svgFilename } from '../src/mermaidGraph.ts'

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

const person = (id, name, years) => ({
  id,
  name,
  years,
  role: '',
  bio: '',
  gender: null,
  photo: null,
  photo_alt: '',
  created_at: '',
  updated_at: '',
  media: [],
})

const tree = {
  family_name: 'Петровы',
  tree_id: 't1',
  people: [
    person('u1', 'Петров Иван', '1890 — 1965'),
    person('u2', 'Петрова Мария', '1892 — 1970'),
    person('u3', 'Смирнова Анна (урожд. Кузьмина)', '1920'),
    person('u4', 'Кузнецова Ольга', ''),
    person('u5', 'Jean "Le Simple"', ''),
  ],
  isolated: [],
  parent_child: [
    { parent_id: 'u2', child_id: 'u4' }, // родитель u2 в браке U0, но пара {u1,u2} ⊄ parent set u4
    { parent_id: 'u5', child_id: 'u4' }, // родитель без брака → прямое ребро
  ],
  families: [
    { id: 'f0', a: 'u1', b: 'u2', marriage_date: '', end_date: '', end_reason: '', note: '' }, // U0
    { id: 'f1', a: 'u1', b: 'u3', marriage_date: '', end_date: '', end_reason: '', note: '' }, // U1 — второй брак u1
  ],
  stats: { people_count: 5, generations: 2 },
}

const { text, personNodeId, unions, edges } = buildMermaid(tree)
const lines = text.split('\n')

t('T1 graph TD первой строкой; узлы людей и браков с правильными метками', () => {
  assert.equal(lines[0], 'graph TD')
  // Годы: en-dash независимо от разделителя в years; один год — в скобках;
  // без годов — без скобок. Две группы годов (умерший) → «†» после имени.
  // TD (дефолт) — метка человека многострочная: Фамилия / Имя Отчество † /
  // (дополнение) / (годы) — каждый элемент на своей строке (решение 17.12).
  assert.ok(lines.includes('P0["Петров<br/>Иван †<br/>(1890–1965)"]'), 'P0 метка')
  assert.ok(lines.includes('P1["Петрова<br/>Мария †<br/>(1892–1970)"]'), 'P1 метка')
  assert.ok(lines.includes('P2["Смирнова<br/>Анна<br/>(урожд. Кузьмина)<br/>(1920)"]'), 'P2 метка')
  assert.ok(lines.includes('P3["Кузнецова<br/>Ольга"]'), 'P3 метка без годов')
  // Метка брака (TD): каждый супруг — Фамилия / Имя Отчество, «+» отдельной
  // строкой; скобочное дополнение (девичья фамилия) на плашке НЕ дублируется.
  assert.ok(lines.includes('U0["Петров<br/>Иван<br/>+<br/>Петрова<br/>Мария"]'), 'U0 метка')
  assert.ok(lines.includes('U1["Петров<br/>Иван<br/>+<br/>Смирнова<br/>Анна"]'), 'U1 метка')
})

t('T2 кавычка в метке экранируется в #quot;', () => {
  // 'Jean "Le Simple"' — три токена, splitName режет: Jean / "Le Simple".
  assert.ok(lines.includes('P4["Jean<br/>#quot;Le Simple#quot;"]'), 'P4 экранирование')
  assert.ok(!text.includes('"Le Simple"'), 'сырых кавычек внутри метки нет')
})

t('T3 рёбра: супруги→семья от обоих; ребёнок — по правилу атрибуции (пара ⊄ parent set → прямое ребро)', () => {
  // Оба супруга каждой семьи соединены с узлом семьи.
  assert.ok(lines.includes('P0 --> U0'), 'u1 → U0')
  assert.ok(lines.includes('P1 --> U0'), 'u2 → U0')
  // Правило атрибуции (кейс «Ирина», дельта 18.12.2026): parent set u4 = {u2,u5},
  // семья U0 = (u1,u2): u1 НЕ родитель u4 → пара не входит в parent set →
  // прямое ребро от u2, узел U0 БЕЗ выходов к детям.
  assert.ok(lines.includes('P1 --> P3'), 'u2 → ребёнок напрямую (пара семьи не атрибутируется)')
  assert.ok(!lines.includes('U0 --> P3'), 'U0 не получает ребро на ребёнка')
  // Родитель без брака → прямое ребро на ребёнка.
  assert.ok(lines.includes('P4 --> P3'), 'P4 → ребёнок напрямую')
  // edges — в порядке строк текста (порядок значим для DOM-поиска рёбер).
  assert.deepEqual(edges, [
    ['P0', 'U0'],
    ['P1', 'U0'],
    ['P0', 'U1'],
    ['P2', 'U1'],
    ['P1', 'P3'],
    ['P4', 'P3'],
  ])
})

t('T4 человек с двумя браками: два узла брака, оба соединены с ним и супругами', () => {
  assert.ok(lines.includes('P0 --> U1'), 'u1 → U1 (второй брак)')
  assert.ok(lines.includes('P2 --> U1'), 'u3 → U1')
  assert.equal(unions.length, 2)
  assert.deepEqual(unions[0], { id: 'U0', familyId: 'f0', spouseIds: ['u1', 'u2'] })
  assert.deepEqual(unions[1], { id: 'U1', familyId: 'f1', spouseIds: ['u1', 'u3'] })
})

t('T5 personNodeId уникален и покрывает всех людей; unions покрывают все пары', () => {
  assert.deepEqual([...personNodeId.entries()], [
    ['u1', 'P0'],
    ['u2', 'P1'],
    ['u3', 'P2'],
    ['u4', 'P3'],
    ['u5', 'P4'],
  ])
  assert.equal(new Set(personNodeId.values()).size, personNodeId.size, 'nid уникальны')
  assert.equal(unions.length, tree.families.length, 'unions на каждую семью families')
})

t('T6 clickDirectives в форме click P<i> call __ftPerson("<uuid>"); text чистый', () => {
  const cd = clickDirectives(personNodeId)
  assert.equal(cd.length, 5)
  // Порядок детерминированный — insertion order Map (порядок people).
  assert.equal(cd[0], 'click P0 call __ftPerson("u1")')
  assert.equal(cd[4], 'click P4 call __ftPerson("u5")')
  for (const line of cd) {
    assert.match(line, /^click P\d+ call __ftPerson\("[^"]+"\)$/)
  }
  // В text-экспорте click-директив быть не должно; classDef разрешён ТОЛЬКО
  // статичный ftUnion (размер шрифта меряется dagre при раскладке), динамическая
  // подсветка в text не живёт.
  assert.ok(!text.includes('click '), 'нет «click » в text')
  assert.ok(lines.includes('classDef ftUnion font-size:11px'), 'classDef ftUnion в тексте')
  assert.ok(lines.includes('class U0 ftUnion'), 'класс на узле U0')
  assert.ok(!/classDef\s+(ftCurrent|ftKin)/.test(text), 'динамической подсветки в text нет')
})

t('T7 kinOf: категории родители/дети/партнёры + узлы семей; неизвестный → пусто', () => {
  // u2 — жена в U0, мать ребёнка u4: дети [u4], партнёры [u1], узел U0.
  const k = kinOf(tree, 'u2')
  assert.deepEqual(k.parents, [])
  assert.deepEqual(k.children, ['u4'])
  assert.deepEqual(k.partners, ['u1'])
  assert.deepEqual(k.unions, ['U0'])
  // u1 — две семьи: оба узла и оба партнёра; детей/родителей нет.
  const k1 = kinOf(tree, 'u1')
  assert.deepEqual(k1.unions, ['U0', 'U1'])
  assert.deepEqual(k1.partners, ['u2', 'u3'])
  assert.deepEqual(k1.parents, [])
  assert.deepEqual(k1.children, [])
  // u4 — двое родителей (u2 и u5), семьи нет.
  const k4 = kinOf(tree, 'u4')
  assert.deepEqual(k4.parents, ['u2', 'u5'])
  assert.deepEqual(k4.unions, [])
  assert.deepEqual(kinOf(tree, 'unknown-uuid'), {
    parents: [],
    children: [],
    partners: [],
    unions: [],
  })
})

t('T8 детерминизм: два вызова на одном tree → идентичный text; tree не мутируется', () => {
  const snapshot = JSON.stringify(tree)
  const a = buildMermaid(tree)
  const b = buildMermaid(tree)
  assert.equal(a.text, b.text)
  assert.deepEqual([...a.personNodeId], [...b.personNodeId])
  assert.deepEqual(a.unions, b.unions)
  assert.equal(JSON.stringify(tree), snapshot, 'tree не мутируется')
})

t('T9 formatYears: только 4-значные группы; полная дата → годы en-dash', () => {
  // QA-фикс 15.12: «29.09.1921 — 12.03.1998» раньше давал «29–09–1921…».
  const t9 = {
    family_name: 'x', tree_id: 't9',
    people: [
      person('a', 'Полная дата', '29.09.1921 — 12.03.1998'),
      person('b', 'Одна дата', '29.09.1921'),
      person('c', 'Ок. год', 'ок. 1900'),
    ],
    isolated: [], parent_child: [], families: [],
    stats: { people_count: 3, generations: 1 },
  }
  const l = buildMermaid(t9).text.split('\n')
  // 'Полная дата' / 'Одна дата' — два токена → фамилия+имя двумя строками.
  assert.ok(l.includes('P0["Полная<br/>дата †<br/>(1921–1998)"]'), 'полная дата → годы + †')
  assert.ok(l.includes('P1["Одна<br/>дата<br/>(1921)"]'), 'одна полная дата → год, без †')
  // 'Ок. год' — два токена → две строки имени + годы третьей.
  assert.ok(l.includes('P2["Ок.<br/>год<br/>(1900)"]'), '«ок. 1900» → год')
})

t('T10 svgFilename: sanitize имени семьи; пустое/null → familytree', () => {
  assert.equal(svgFilename('Ивановы'), 'Ивановы_graf.svg')
  assert.equal(svgFilename('Соколовы (двор)'), 'Соколовы_двор_graf.svg')
  assert.equal(svgFilename('Smith'), 'Smith_graf.svg')
  assert.equal(svgFilename(null), 'familytree_graf.svg')
  assert.equal(svgFilename(''), 'familytree_graf.svg')
  assert.equal(svgFilename('   '), 'familytree_graf.svg')
  // Символы вне алфавита/цифр/_/- выкидываются (даже кириллица вне диапазона).
  assert.equal(svgFilename('Деревня/Ёлки#42'), 'ДеревняЁлки42_graf.svg')
})

t('T11 dir: «graph LR» первой строкой при dir=LR; по умолчанию TD', () => {
  const lr = buildMermaid(tree, 'LR').text.split('\n')
  assert.equal(lr[0], 'graph LR')
  assert.equal(lines[0], 'graph TD')
  // В LR метки остаются однострочными (многострочность — только для TD).
  assert.ok(lr.includes('P0["Петров Иван † (1890–1965)"]'), 'LR метка человека')
  assert.ok(lr.includes('U0["Петров Иван<br/>+ Петрова Мария"]'), 'LR метка брака')
})

t('T12 † в метке при двух годах жизни; один год / без годов — без †', () => {
  assert.ok(lines.includes('P0["Петров<br/>Иван †<br/>(1890–1965)"]'), 'две группы годов → †')
  assert.ok(!lines.some((l) => l.startsWith('P2[') && l.includes('†')), 'один год → без †')
  assert.ok(!lines.some((l) => l.startsWith('P3[') && l.includes('†')), 'без годов → без †')
})

// T13/T14 — дельта 18.12.2026: строка периода на плашке брака и ПРАВИЛО
// АТРИБУЦИИ ДЕТЕЙ (кейсы а/б/в из ТЗ). Отдельные фикстуры, чтобы не путать
// с основным деревом.

t('T13 строка периода на плашке брака: (marriage) / (marriage – end); нет marriage_date — строки нет', () => {
  const t13 = {
    family_name: 'x', tree_id: 't13',
    people: [
      person('a', 'Иванов Иван', ''),
      person('b', 'Петрова Мария', ''),
      person('c', 'Сидоров Пётр', ''),
      person('d', 'Кузнецова Анна', ''),
    ],
    isolated: [], parent_child: [],
    families: [
      { id: 'fa', a: 'a', b: 'b', marriage_date: '1910', end_date: '', end_reason: '', note: '' },
      { id: 'fb', a: 'c', b: 'd', marriage_date: '1920', end_date: '1925', end_reason: 'divorce', note: '' },
      { id: 'fc', a: 'a', b: 'c', marriage_date: '', end_date: '', end_reason: '', note: '' },
    ],
    stats: { people_count: 4, generations: 1 },
  }
  // TD: период — последняя строка метки узла семьи; en-dash с пробелами.
  const l = buildMermaid(t13).text.split('\n')
  assert.ok(l.includes('U0["Иванов<br/>Иван<br/>+<br/>Петрова<br/>Мария<br/>(1910)"]'), 'U0: (1910)')
  assert.ok(
    l.includes('U1["Сидоров<br/>Пётр<br/>+<br/>Кузнецова<br/>Анна<br/>(1920 – 1925)"]'),
    'U1: (1920 – 1925)',
  )
  assert.ok(
    l.includes('U2["Иванов<br/>Иван<br/>+<br/>Сидоров<br/>Пётр"]'),
    'U2: marriage_date пусто → строки периода нет',
  )
  // note в графе НЕ рендерится (ТЗ п.6): ни одна метка не содержит note-текст.
  // (здесь note у всех '' — отдельная проверка ниже в T13b.)
  // LR: период дописывается строкой после «+ имя».
  const lr = buildMermaid(t13, 'LR').text.split('\n')
  assert.ok(lr.includes('U0["Иванов Иван<br/>+ Петрова Мария<br/>(1910)"]'), 'LR U0 период')
  assert.ok(
    lr.includes('U1["Сидоров Пётр<br/>+ Кузнецова Анна<br/>(1920 – 1925)"]'),
    'LR U1 период',
  )
})

t('T13b note семьи не попадает в mermaid-метку (только даты периода)', () => {
  const t13b = {
    family_name: 'x', tree_id: 't13b',
    people: [person('a', 'Иванов Иван', ''), person('b', 'Петрова Мария', '')],
    isolated: [], parent_child: [],
    families: [
      { id: 'fa', a: 'a', b: 'b', marriage_date: '1910', end_date: '', end_reason: '', note: 'предварительно' },
    ],
    stats: { people_count: 2, generations: 1 },
  }
  const text13b = buildMermaid(t13b).text
  assert.ok(!text13b.includes('предварительно'), 'note не рендерится в графе')
  assert.ok(text13b.includes('(1910)'), 'даты периода — рендерятся')
})

t('T14 правило атрибуции детей: кейсы а/б/в (узел семьи ← ребёнок только при паре ⊆ parent set)', () => {
  // Люди (порядок → P<i>): 0 Анна, 1 Василий, 2 Марфа, 3 Морозов,
  // 4 Державин, 5 Ефимья, 6 Саша, 7 Ирина, 8 Нина.
  const t14 = {
    family_name: 'x', tree_id: 't14',
    people: [
      person('anna', 'Анна Смирнова', ''),
      person('vasily', 'Василий Петров', ''),
      person('marfa', 'Марфа Соколова', ''),
      person('morozov', 'Алексей Морозов', ''),
      person('derzhavin', 'Борис Державин', ''),
      person('efimya', 'Ефимья Смирнова', ''),
      person('sasha', 'Саша Петров', ''),
      person('irina', 'Ирина Морозова', ''),
      person('nina', 'Нина Петрова', ''),
    ],
    isolated: [],
    parent_child: [
      { parent_id: 'anna', child_id: 'sasha' },     // кейс а
      { parent_id: 'vasily', child_id: 'sasha' },   // кейс а
      { parent_id: 'marfa', child_id: 'irina' },  // кейс б
      { parent_id: 'morozov', child_id: 'irina' },  // кейс б
      { parent_id: 'vasily', child_id: 'nina' },    // кейс в
      { parent_id: 'efimya', child_id: 'nina' },    // кейс в
    ],
    families: [
      { id: 'f_av', a: 'anna', b: 'vasily', marriage_date: '', end_date: '', end_reason: '', note: '' },        // U0
      { id: 'f_ed', a: 'marfa', b: 'derzhavin', marriage_date: '', end_date: '', end_reason: '', note: '' },  // U1
      { id: 'f_ve', a: 'vasily', b: 'efimya', marriage_date: '', end_date: '', end_reason: '', note: '' },      // U2
    ],
    stats: { people_count: 9, generations: 2 },
  }
  const g = buildMermaid(t14)
  const l14 = g.text.split('\n')
  // Кейс а: Саша (P6), родители {Анна(P0), Василий(P1)}; семья U0=(Анна,Василий)
  //   → пара ⊆ parent set → ребро ОТ узла семьи U0, не прямое от родителей.
  assert.ok(l14.includes('U0 --> P6'), 'а: Саша от узла семьи U0')
  assert.ok(!l14.includes('P0 --> P6'), 'а: нет прямого ребра Анна→Саша')
  assert.ok(!l14.includes('P1 --> P6'), 'а: нет прямого ребра Василий→Саша')
  // Кейс б: Ирина (P7), родители {Марфа(P2), Морозов(P3)}; семья U1=(Марфа,
  //   Державин): Державин НЕ родитель → пара ⊄ parent set → прямые рёбра от
  //   обоих родителей; узел U1 (Марфа+Державин) БЕЗ выходов к детям.
  assert.ok(l14.includes('P2 --> P7'), 'б: Марфа→Ирина напрямую')
  assert.ok(l14.includes('P3 --> P7'), 'б: Морозов→Ирина напрямую')
  assert.ok(!l14.includes('U1 --> P7'), 'б: узел (Марфа,Державин) без детей')
  // Узел U1 всё равно соединён со своими супругами.
  assert.ok(l14.includes('P2 --> U1'), 'б: Марфа→U1 (супруг)')
  assert.ok(l14.includes('P4 --> U1'), 'б: Державин→U1 (супруг)')
  // Кейс в: Нина (P8), родители {Василий(P1), Ефимья(P5)}; семья U2=(Василий,
  //   Ефимья) → пара ⊆ parent set → ребро от U2. Семья U0=(Анна,Василий) содержит
  //   Василия (родитель Нины), но Анна НЕ родитель → U0 НЕ атрибутирует Нине.
  assert.ok(l14.includes('U2 --> P8'), 'в: Нина от узла семьи U2')
  assert.ok(!l14.includes('U0 --> P8'), 'в: U0 (Анна,Василий) не даёт ребро Нине')
  assert.ok(!l14.includes('P1 --> P8'), 'в: нет прямого ребра Василий→Нина')
  // Порядок рёбер: сначала все семьи (в порядке families), затем дети (в порядке
  // parent_child по правилу атрибуции).
  assert.deepEqual(g.edges, [
    ['P0', 'U0'], ['P1', 'U0'],           // U0 супруги
    ['P2', 'U1'], ['P4', 'U1'],           // U1 супруги
    ['P1', 'U2'], ['P5', 'U2'],           // U2 супруги
    ['U0', 'P6'],                          // Саша от U0
    ['P2', 'P7'], ['P3', 'P7'],            // Ирина напрямую от обоих
    ['U2', 'P8'],                          // Нина от U2
  ])
})

t('T15 familyKinOf: супруги и дети семьи по узлу U<i>; неизвестный id → пусто', () => {
  // Основное дерево: u4 (ребёнок u2 и u5) — пара U0 (u1,u2) ⊄ parent set →
  // у U0 детей нет (то же правило атрибуции, что в T3/T14).
  const snap = JSON.stringify(tree)
  assert.deepEqual(familyKinOf(tree, 'U0'), { spouses: ['u1', 'u2'], children: [] })
  assert.deepEqual(familyKinOf(tree, 'U1'), { spouses: ['u1', 'u3'], children: [] })
  // Фикстура T14: у семьи U0=(anna,vasily) ребёнок Саша (пара ⊆ parent set);
  // U1=(marfa,derzhavin) — детей нет (Ирина не атрибутируется); U2 — Нина.
  const t14 = {
    family_name: 'x', tree_id: 't14',
    people: [
      person('anna', 'Анна Смирнова', ''),
      person('vasily', 'Василий Петров', ''),
      person('marfa', 'Марфа Соколова', ''),
      person('morozov', 'Алексей Морозов', ''),
      person('derzhavin', 'Борис Державин', ''),
      person('efimya', 'Ефимья Смирнова', ''),
      person('sasha', 'Саша Петров', ''),
      person('irina', 'Ирина Морозова', ''),
      person('nina', 'Нина Петрова', ''),
    ],
    isolated: [],
    parent_child: [
      { parent_id: 'anna', child_id: 'sasha' },
      { parent_id: 'vasily', child_id: 'sasha' },
      { parent_id: 'marfa', child_id: 'irina' },
      { parent_id: 'morozov', child_id: 'irina' },
      { parent_id: 'vasily', child_id: 'nina' },
      { parent_id: 'efimya', child_id: 'nina' },
    ],
    families: [
      { id: 'f_av', a: 'anna', b: 'vasily', marriage_date: '', end_date: '', end_reason: '', note: '' },
      { id: 'f_ed', a: 'marfa', b: 'derzhavin', marriage_date: '', end_date: '', end_reason: '', note: '' },
      { id: 'f_ve', a: 'vasily', b: 'efimya', marriage_date: '', end_date: '', end_reason: '', note: '' },
    ],
    stats: { people_count: 9, generations: 2 },
  }
  const snap14 = JSON.stringify(t14)
  assert.deepEqual(familyKinOf(t14, 'U0'), { spouses: ['anna', 'vasily'], children: ['sasha'] })
  assert.deepEqual(familyKinOf(t14, 'U1'), { spouses: ['marfa', 'derzhavin'], children: [] })
  assert.deepEqual(familyKinOf(t14, 'U2'), { spouses: ['vasily', 'efimya'], children: ['nina'] })
  // Инвариант: состав children familyKinOf = состав детей с рёбрами U<i>→ребёнок
  // в buildMermaid (правило атрибуции 18.12); порядок — порядок parent_child,
  // не обязательно порядок рёбер (familyKinOf пушит ребёнка на первой строке
  // parent_child этого ребёнка, buildMermaid печатает ребро на первой строке,
  // где родитель ∈ {a,b}), поэтому сравнение как множеств.
  const g14 = buildMermaid(t14)
  for (const u of g14.unions) {
    const fkin = familyKinOf(t14, u.id)
    const fromEdges = g14.edges
      .filter(([from]) => from === u.id)
      .map(([, to]) => [...g14.personNodeId.entries()].find(([, v]) => v === to)?.[0] ?? '?')
    assert.deepEqual(
      [...fkin.children].sort(),
      [...fromEdges].sort(),
      `состав детей ${u.id} = рёбра ${u.id} --> дети (как множества)`,
    )
  }
  // Неизвестный/битый id → пусто; tree не мутируется.
  assert.deepEqual(familyKinOf(t14, 'U99'), { spouses: [], children: [] })
  assert.deepEqual(familyKinOf(t14, 'P0'), { spouses: [], children: [] })
  assert.deepEqual(familyKinOf(t14, ''), { spouses: [], children: [] })
  assert.equal(JSON.stringify(t14), snap14, 'фикстура не мутируется')
  assert.equal(JSON.stringify(tree), snap, 'tree не мутируется')
})

t('T16 death-only years («ум. …»): компактный «-1936» без скобок и †; голый «ум.» → только имя', () => {
  // Решение владельца 27.12.2026: «ум. 1936» → «-1936» (дефис сам является меткой
  // смерти: без скобок, без †). A2: голый «ум.» (после префикса пусто) → fall-through
  // в nums-путь — годы пусты → метка только с именем.
  const t16 = {
    family_name: 'x', tree_id: 't16',
    people: [
      person('a', 'Иванов Иван', 'ум. 1936'),
      person('b', 'Соколова Мария', 'ум. 2026 (осень)'),
      person('c', 'Пётр', 'ум. ок. 1929'),
      person('d', 'Анна', 'ум.'),
    ],
    isolated: [], parent_child: [], families: [],
    stats: { people_count: 4, generations: 1 },
  }
  // TD (дефолт): годова часть — последняя строка «-1936» (Фамилия / Имя / -1936);
  // имя из одного токена — всё имя одной строкой (splitName: surname='' → given).
  const l = buildMermaid(t16).text.split('\n')
  assert.ok(l.includes('P0["Иванов<br/>Иван<br/>-1936"]'), 'TD: «-1936» последней строкой')
  assert.ok(l.includes('P1["Соколова<br/>Мария<br/>-2026 (осень)"]'), 'TD: текст после года сохранён')
  assert.ok(l.includes('P2["Пётр<br/>-ок. 1929"]'), 'TD: «-ок. 1929»')
  assert.ok(l.includes('P3["Анна"]'), 'TD: голый «ум.» → только имя (A2)')
  assert.ok(!l.some((x) => x.startsWith('P') && x.includes('†')), 'в death-only метках нет †')
  // LR: одна строка «Имя -1936».
  const lr = buildMermaid(t16, 'LR').text.split('\n')
  assert.ok(lr.includes('P0["Иванов Иван -1936"]'), 'LR: «Иванов Иван -1936»')
  assert.ok(lr.includes('P1["Соколова Мария -2026 (осень)"]'), 'LR: текст после года')
  assert.ok(lr.includes('P2["Пётр -ок. 1929"]'), 'LR: «Пётр -ок. 1929»')
  assert.ok(lr.includes('P3["Анна"]'), 'LR: голый «ум.» → только имя (A2)')
})

console.log(`mermaidGraph_test: ${passed}/${passed + failed} PASS`)
if (failed > 0) process.exit(1)
