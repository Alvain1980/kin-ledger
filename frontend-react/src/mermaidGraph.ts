// mermaidGraph.ts — чистый генератор mermaid-текста графа FamilyTree.
//
// Без React/DOM: TreeResponse → mermaid-текст + данные для UI (id узлов,
// click-директивы, порядок рёбер, круг знакомых открытой персоны).
//
// Модель графа:
// - человек → узел P<index> (index в порядке tree.people), метка
//   «Имя † (годы)»: en-dash между 4-значными группами (независимо от
//   разделителя в Person.years); ДВЕ группы годов = умерший → «†» после
//   имени (работает в печати и SVG-экспорте, не только на экране); одна
//   группа → «Имя (1920)»; без годов → просто «Имя»;
//   death-only («ум. …», решение владельца 27.12.2026 «везде, где отображение») —
//   годова часть компактно: «-<дата>» без скобок и «†» (LR: «Имя -1936»;
//   TD — строка «-1936» вместо «(1936)»);
//   В TD-направлении метка многострочная (поуже плашка — решение
//   17.12.2026): Фамилия / Имя Отчество † / (дополнение, напр. «урожд. …»)
//   / (годы) — каждый элемент на своей строке; в LR — одна строка;
// - семья (брачный союз) → отдельный узел U<i> (порядок tree.families),
//   метка «ИмяA<br/>+ ИмяB» + строка периода (дельта 18.12.2026):
//   marriage_date есть, end_date нет → «(marriage_date)»; оба заданы →
//   «(marriage_date – end_date)» (en-dash, как у людей; строки хранятся
//   и рендерятся как есть — свободный текст); нет marriage_date — строки
//   периода нет;
// - рёбра от обоих супругов к узлу семьи;
// - ПРАВИЛО АТРИБУЦИИ ДЕТЕЙ (решение 18.12.2026): ребёнок связывается
//   ребром с узлом семьи ТОЛЬКО если ОБА партнёра этой семьи входят в
//   множество родителей ребёнка (parent set ⊇ {a, b}); во всех остальных
//   случаях — прямое ребро от каждого индивидуального родителя. Так узел
//   брака «А + Б» не получает детей, если у ребёнка parents ⊉ {А, Б}
//   (кейс Марфы: родители {Пётр}, семья (Пётр, Марфа) — parents ⊉ {Пётр,
//   Марфа}, прямое ребро от Петра, узел Марфы-супруги без выходов к детям).
// - метки целиком в двойных кавычках; внутри метки экранируются & < > " (#amp;
//   #lt; #gt; #quot;) и управляющие символы/переводы строк → пробел (P1-3,
//   ревью 25.12.2026 — см. escapeLabel).
//
// Стилизация экрана — НЕ через classDef в тексте, а через CSS-классы на
// узлах, которые вешает MermaidGraph.tsx post-process'ом (ftGenderM/
// ftGenderF — базовая обводка по полу, ftCurrent, ftKin, ftUnion — правила
// в styles/app.css): так подсветка переключается без ре-рендера mermaid, а
// шрифт узлов браков уменьшается по теме. Базовая обводка (мужчины синий,
// женщины розовый, браки фиолетовый — решение 19.12.2026) действует только
// на невыделенные узлы: правила kin/ftCurrent в app.css идут позднее и
// перекрывают её при выделении круга.
//
// Детерминизм: все порядки производны от массивов tree и insertion order
// Map/Set; tree не мутируется.

import type { Family, TreeResponse } from './api/types'
import { displayYears, isDeathOnly } from './yearsDisplay.ts'

/** Узел семьи (брачный союз): id узла + uuid супругов (пара нормализована a<b). */
export interface MermaidUnion {
  id: string
  /** id семьи из tree.families (для сверки с UI). */
  familyId: string
  spouseIds: [string, string]
}

/** Результат buildMermaid: чистый текст + данные для UI. */
export interface MermaidGraph {
  text: string
  /** uuid человека → nid его узла (P<index>). */
  personNodeId: Map<string, string>
  unions: MermaidUnion[]
  /** Рёбра в порядке строк текста: [fromNid, toNid] — порядок значим
   * (индексы для DOM-поиска рёбер по id). */
  edges: [string, string][]
}

/** Направление графа: TD — сверху вниз, LR — слева направо. */
export type GraphDir = 'TD' | 'LR'

const EN_DASH = '–'
const DEATH_MARK = ' †'

/** 4-значные группы цифр из строки годов: в «29.09.1921» день/месяц — не годы. */
function yearNums(years: string): string[] {
  return years.match(/\d+/g)?.filter((n) => /^\d{4}$/.test(n)) ?? []
}

/**
 * Экранирование метки для mermaid (P1-3, ревью 25.12.2026): имена —
 * пользовательский ввод, а SVG рендерится через innerHTML. Порядок важен:
 * сначала "&" → "#amp;" (иначе последующие сущности дали бы двойное
 * экранирование), затем "<"/">"/"'" → "#lt;"/"#gt;"/"#quot;". mermaid
 * декодирует #entity; в HTML-сущности перед DOMPurify — HTML из имени не
 * исполняется и не ломает разметку. Управляющие символы (C0/C1, включая
 * \n \r \t) → пробел: перевод строки внутри метки разрывал бы структуру
 * графа. "<br/>"-джойны генератора не затрагиваются — добавляются уже
 * после экранирования.
 */
function escapeLabel(s: string): string {
  return s
    .replace(/&/g, '#amp;')
    .replace(/</g, '#lt;')
    .replace(/>/g, '#gt;')
    .replace(/"/g, '#quot;')
    .replace(/[\u0000-\u001f\u007f-\u009f]/g, ' ')
}

/**
 * Годы из строки Person.years в метку mermaid: только 4-значные группы,
 * соединённые en-dash; пусто → '' (без скобок в метке). QA-фикс 15.12:
 * «29.09.1921» не должно давать «29–09–1921».
 */
function formatYears(years: string): string {
  const nums = yearNums(years)
  if (nums.length === 0) return ''
  return nums.join(EN_DASH)
}

/**
 * Разбивает ФИО на части для многострочной метки (TD): Фамилия / Имя
 * Отчество / скобочное дополнение («(урожд. …)», «(фамилия неизвестна)»).
 * Конвенция: фамилия — первый токен (данные в официальном стиле
 * «Иванова Зоя Матвеевна (урожд. Мельникова)»). Имя из одного токена не
 * режется — всё имя идёт строкой «имени».
 */
function splitName(name: string): { surname: string; given: string; paren: string } {
  let base = name.trim()
  let paren = ''
  const pi = base.indexOf(' (')
  if (pi >= 0 && base.endsWith(')')) {
    paren = base.slice(pi + 1)
    base = base.slice(0, pi).trim()
  }
  const tokens = base.split(/\s+/).filter(Boolean)
  if (tokens.length >= 2) {
    return { surname: tokens[0], given: tokens.slice(1).join(' '), paren }
  }
  return { surname: '', given: base, paren }
}

/**
 * Метка узла-человека. LR: «Имя † (годы)» одной строкой. TD (multiline):
 * Фамилия / Имя Отчество † / (дополнение) / (годы) — каждый элемент на
 * своей строке, плашка поуже (решение по UI).
 * Death-only years («ум. …»): годова часть — «-<дата>» без скобок и «†».
 */
function personLabel(name: string, years: string, multiline = false): string {
  // Решение владельца 27.12.2026 («везде, где отображение»): death-only years
  // («ум. 1936») — компактный вид «-<дата>» БЕЗ скобок и без «†»: дефис сам
  // является меткой смерти. Иначе одна 4-значная группа годов давала бы
  // «Имя (1936)» — год смерти выглядел бы годом рождения. Предикат и формат
  // — из yearsDisplay (единый источник истины с остальными экранами).
  if (isDeathOnly(years)) {
    const compact = escapeLabel(displayYears(years))
    // A2: компактный вид не превратился в дефисный («ум.» без даты) — ниже nums-путь.
    if (compact.startsWith('-')) {
      if (!multiline) return `${escapeLabel(name)} ${compact}`
      const { surname, given, paren } = splitName(name)
      const lines: string[] = []
      if (surname) lines.push(escapeLabel(surname))
      lines.push(escapeLabel(given))
      if (paren) lines.push(escapeLabel(paren))
      lines.push(compact)
      return lines.join('<br/>')
    }
  }
  const nums = yearNums(years)
  const dead = nums.length >= 2 ? DEATH_MARK : ''
  const y = formatYears(years)
  if (!multiline) {
    const base = escapeLabel(name) + dead
    return y ? `${base} (${y})` : base
  }
  const { surname, given, paren } = splitName(name)
  const lines: string[] = []
  if (surname) lines.push(escapeLabel(surname))
  lines.push(escapeLabel(given) + dead)
  if (paren) lines.push(escapeLabel(paren))
  if (y) lines.push(`(${y})`)
  return lines.join('<br/>')
}

/**
 * Метка узла-брака. LR: «ИмяA<br/>+ ИмяB». TD: каждый супруг — Фамилия /
 * Имя Отчество, «+» отдельной строкой; скобочное дополнение (девичья
 * фамилия) НЕ дублируется — оно на плашке самого человека (решение
 * 17.12.2026: плашки поуже, переносов больше). Период семьи (period,
 * дельта 18.12.2026) — отдельная последняя строка в скобках; '' — строки
 * периода нет.
 */
function unionLabel(a: string, b: string, period = '', multiline = false): string {
  if (!multiline) {
    const base = `${escapeLabel(a)}<br/>+ ${escapeLabel(b)}`
    return period ? `${base}<br/>${escapeLabel(period)}` : base
  }
  const spouseLines = (n: string): string[] => {
    const { surname, given } = splitName(n)
    return surname ? [escapeLabel(surname), escapeLabel(given)] : [escapeLabel(given)]
  }
  const lines = [...spouseLines(a), '+', ...spouseLines(b)]
  if (period) lines.push(escapeLabel(period))
  return lines.join('<br/>')
}

/**
 * Строка периода семьи для метки узла (дельта 18.12.2026): marriage_date
 * есть, end_date нет → «(marriage_date)»; оба заданы → «(marriage_date –
 * end_date)» (en-dash, как у людей); нет marriage_date → '' (строки периода
 * нет). Даты — строки как есть (свободный текст), trim только для проверки
 * пустоты.
 */
function familyPeriod(f: Family): string {
  const m = (f.marriage_date ?? '').trim()
  const e = (f.end_date ?? '').trim()
  if (!m) return ''
  if (!e) return `(${m})`
  return `(${m} ${EN_DASH} ${e})`
}

/**
 * Собрать mermaid-граф дерева. Порядок строк: graph <dir> → узлы людей →
 * узлы семей → рёбра (супруги→семья в порядке families; дети в порядке
 * parent_child по правилу атрибуции). click/classDef-директив в text нет.
 */
export function buildMermaid(tree: TreeResponse, dir: GraphDir = 'TD'): MermaidGraph {
  const people = tree.people || []
  const families = tree.families || []
  const parentChild = tree.parent_child || []

  const personNodeId = new Map<string, string>()
  people.forEach((p, i) => {
    personNodeId.set(p.id, `P${i}`)
  })
  const nameOf = (id: string): string => people.find((p) => p.id === id)?.name ?? id

  const lines: string[] = [`graph ${dir}`]
  people.forEach((p, i) => {
    lines.push(`P${i}["${personLabel(p.name, p.years, dir === 'TD')}"]`)
  })

  // Узлы семей + рёбра от обоих супругов.
  const unions: MermaidUnion[] = []
  const edges: [string, string][] = []
  const edgeSeen = new Set<string>()
  const addEdge = (from: string, to: string) => {
    const key = `${from}>${to}`
    if (edgeSeen.has(key)) return
    edgeSeen.add(key)
    edges.push([from, to])
  }
  families.forEach((f, i) => {
    const uid = `U${i}`
    unions.push({ id: uid, familyId: f.id, spouseIds: [f.a, f.b] })
    // Имена семьи — unionLabel: в LR «ИмяA<br/>+ ИмяB» (явный перенос делает
    // плашку компактной — баг 17.12), в TD каждый супруг — две строки
    // (Фамилия / Имя Отчество), «+» отдельной строкой; строка периода
    // (дельта 18.12.2026) — последней строкой.
    lines.push(
      `${uid}["${unionLabel(nameOf(f.a), nameOf(f.b), familyPeriod(f), dir === 'TD')}"]`,
    )
    for (const sid of [f.a, f.b]) {
      const nid = personNodeId.get(sid)
      if (!nid) continue
      addEdge(nid, uid)
    }
  })

  // Множество родителей каждого ребёнка — для правила атрибуции (дельта
  // 18.12.2026): ребро ребёнка идёт от узла семьи ТОЛЬКО если оба партнёра
  // этой семьи входят в parent set ребёнка; иначе — прямое ребро от каждого
  // индивидуального родителя.
  const parentsOf = new Map<string, Set<string>>()
  for (const pc of parentChild) {
    const set = parentsOf.get(pc.child_id)
    if (set) set.add(pc.parent_id)
    else parentsOf.set(pc.child_id, new Set([pc.parent_id]))
  }

  for (const pc of parentChild) {
    const childNid = personNodeId.get(pc.child_id)
    const parentNid = personNodeId.get(pc.parent_id)
    if (!childNid || !parentNid) continue
    const parentSet = parentsOf.get(pc.child_id) ?? new Set<string>()
    const unionIds: string[] = []
    for (const u of unions) {
      const [a, b] = u.spouseIds
      const isParentUnion = a === pc.parent_id || b === pc.parent_id
      if (isParentUnion && parentSet.has(a) && parentSet.has(b)) unionIds.push(u.id)
    }
    if (unionIds.length > 0) {
      for (const uid of unionIds) addEdge(uid, childNid)
    } else {
      addEdge(parentNid, childNid)
    }
  }

  for (const [from, to] of edges) lines.push(`${from} --> ${to}`)

  // Статичная стилизация узла брака — в тексте через classDef: mermaid
  // меряет метку указанным размером шрифта ПРИ РАСКЛАДКЕ dagre. CSS-правило
  // после рендера уменьшило бы только текст, оставив рамку размера
  // «старого» шрифта (огромная плашка при мелком тексте — баг 17.12).
  // Динамическая подсветка (ftCurrent/ftKin) в текст НЕ входит намеренно —
  // она вешается DOM-классами без ре-рендера.
  if (unions.length > 0) {
    lines.push('classDef ftUnion font-size:11px')
    unions.forEach((u) => lines.push(`class ${u.id} ftUnion`))
  }

  return { text: lines.join('\n'), personNodeId, unions, edges }
}

/**
 * click-директивы для интеграции с UI: клик по узлу человека вызывает
 * window.__ftPerson(uuid). Порядок детерминированный — insertion order Map
 * (т.е. порядок people).
 */
export function clickDirectives(personNodeId: Map<string, string>): string[] {
  const out: string[] = []
  for (const [uuid, nid] of personNodeId) {
    out.push(`click ${nid} call __ftPerson("${uuid}")`)
  }
  return out
}

/** Круг знакомых персоны по КАТЕГОРИЯМ: родители, дети, партнёры (семьи) +
 * узлы семей. Категории раздельны — CSS красит их разным цветом (родители —
 * ПО ПОЛУ как точки в «данных»: мужчина --male, женщина --female; партнёры —
 * accent; дети — success). */
export interface Kin {
  parents: string[]
  children: string[]
  partners: string[]
  unions: string[]
}

/**
 * Круг близкого окружения uuid: родители и дети (в порядке parent_child),
 * партнёры (в порядке families), узлы семей персоны. Дубликаты убираются,
 * uuid персоны в ответ не входит.
 */
export function kinOf(tree: TreeResponse, uuid: string): Kin {
  const parents: string[] = []
  const children: string[] = []
  const partners: string[] = []
  const unions: string[] = []
  const push = (arr: string[], id: string) => {
    if (id && id !== uuid && !arr.includes(id)) arr.push(id)
  }
  const pushUnion = (id: string) => {
    if (!unions.includes(id)) unions.push(id)
  }
  for (const pc of tree.parent_child || []) {
    if (pc.child_id === uuid) push(parents, pc.parent_id)
    else if (pc.parent_id === uuid) push(children, pc.child_id)
  }
  ;(tree.families || []).forEach((f, i) => {
    if (f.a === uuid) {
      push(partners, f.b)
      pushUnion(`U${i}`)
    } else if (f.b === uuid) {
      push(partners, f.a)
      pushUnion(`U${i}`)
    }
  })
  return { parents, children, partners, unions }
}

/** Круг семьи (брачный союз) по клику на её узел (решение владельца
 * 20.12.2026): супруги и дети этой семьи. Категории раздельны — как у Kin,
 * CSS красит их разным цветом (супруги accent, дети success). */
export interface FamilyKin {
  spouses: string[]
  children: string[]
}

/**
 * Семья узла unionId: супруги и дети. Spouses — пара семьи в порядке
 * families (a, b). Дети — по ПРАВИЛУ АТРИБУЦИИ (решение 18.12.2026, то же
 * правило, по которому buildMermaid рисует рёбра узел→ребёнок): ребёнок
 * принадлежит семье, только если ОБА партнёра входят в parent set ребёнка;
 * дети с одним родителем из пары в круг не входят. Порядок children —
 * порядок parent_child, дубликаты убираются. unionId — id узла U<i> (i —
 * индекс в tree.families, как строит buildMermaid); неизвестный/битый id или
 * семья вне массива → пустой результат. tree не мутируется.
 */
export function familyKinOf(tree: TreeResponse, unionId: string): FamilyKin {
  const m = /^U(\d+)$/.exec(unionId)
  const families = tree.families || []
  if (!m) return { spouses: [], children: [] }
  const f = families[Number(m[1])]
  if (!f) return { spouses: [], children: [] }
  const spouses = [f.a, f.b]
  const parentChild = tree.parent_child || []
  // Множество родителей каждого ребёнка — копия логики parentsOf в buildMermaid.
  const parentsOf = new Map<string, Set<string>>()
  for (const pc of parentChild) {
    const set = parentsOf.get(pc.child_id)
    if (set) set.add(pc.parent_id)
    else parentsOf.set(pc.child_id, new Set([pc.parent_id]))
  }
  const children: string[] = []
  for (const pc of parentChild) {
    if (children.includes(pc.child_id)) continue
    const set = parentsOf.get(pc.child_id)
    if (set && set.has(f.a) && set.has(f.b)) children.push(pc.child_id)
  }
  return { spouses, children }
}

/**
 * Имя файла SVG-экспорта: `${base}_graf.svg`.
 * Правило sanitize (зафиксировано): trim; пробелы → '_'; остаются только
 * [А-Яа-яЁёA-Za-z0-9_-], прочие символы выкидываются; если после чистки
 * base пуст или имя не задано (null/'') → 'familytree'.
 */
export function svgFilename(familyName?: string | null): string {
  const raw = (familyName ?? '').trim()
  if (!raw) return 'familytree_graf.svg'
  const base = raw.replace(/ /g, '_').replace(/[^А-Яа-яЁёA-Za-z0-9_-]/g, '')
  return `${base || 'familytree'}_graf.svg`
}