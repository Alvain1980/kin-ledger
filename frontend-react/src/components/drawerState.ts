// drawerState.ts — ЧИСТЫЕ хелперы PersonDrawer (без DOM) — покрываются
// tests/drawer_test.mjs (node strip-types). Логика перенесена из
// ../frontend/js/drawer.js (collectDiff, findSpouseId, addRelative, photoFilter).

import type {
  CreatePersonRequest,
  Family,
  Gender,
  Media,
  ParentChild,
  Person,
  TreeResponse,
} from '../api/types'
// Тип-импорт (стирается при strip-types): рантайм-зависимости от i18n нет —
// модуль остаётся чистым для node-юнит-тестов.
import type { MessageKey } from '../i18n'
import { computeGenerationRows } from '../layout/generations.ts'

/** live-save debounce, мс (legacy SAVE_DEBOUNCE_MS = 500). */
export const SAVE_DEBOUNCE_MS = 500

/** Имя человека по id (people + isolated) для блоков родственников/союзов.
 * Фолбэк «Без имени» — литерал намеренно: модуль чистый (импортируется node-
 * юнит-тестами без React/Vite), i18n сюда не тянем. В сиде имён не бывает
 * пустых, так что строка практически невидима; при пустом имени в UI-блоках
 * рендерятся и так t('data.untitled')-эквивалентные пути. */
export function personName(tree: TreeResponse, id: string): string {
  const p =
    tree.people.find((x) => x.id === id) || (tree.isolated || []).find((x) => x.id === id)
  return ((p?.name || '').trim() || 'Без имени')
}

/**
 * Четыре текстовых ФИО-поля формы drawer'а + роль/годы + пол (select, не
 * текстовое поле). Дельта 20.12.2026: единое поле name заменено на
 * last_name/first_name/middle_name/name_note — источник истины (бэкенд
 * пересобирает display-строку name формулой join_person_name).
 */
export interface DrawerFields {
  last_name: string
  first_name: string
  middle_name: string
  name_note: string
  role: string
  years: string
  gender: Gender
}

/** Ключи полей в порядке legacy-коллекции; gender — в конце (добавлен при миграции на React). */
export const FIELD_KEYS: (keyof DrawerFields)[] = [
  'last_name',
  'first_name',
  'middle_name',
  'name_note',
  'role',
  'years',
  'gender',
]

/**
 * Сборка display-строки «Фамилия Имя Отчество (note)» из полей — паритет
 * бэкендового join_person_name (familytree/name_parser.py): пустые части
 * пропускаются, note присоединяется через пробел. Для заголовка/подписи во
 * время правки; источник истины name на сервере пересчитывается сам.
 */
export function joinNameFields(fields: {
  last_name: string
  first_name: string
  middle_name: string
  name_note: string
}): string {
  const base = [fields.last_name, fields.first_name, fields.middle_name]
    .map((s) => (s || '').trim())
    .filter(Boolean)
    .join(' ')
  const note = (fields.name_note || '').trim()
  if (base && note) return `${base} ${note}`
  return base || note
}

/**
 * Нормализация пола: пропускаются только 'm'/'f', всё остальное
 * (null, '', undefined, мусор из БД/MCP) → null. Пустая строка в PATCH не должна утекать.
 */
export function normalizeGender(value: unknown): Gender {
  return value === 'm' || value === 'f' ? value : null
}

/** Поля → trim-снапшот (якорь lastSaved). Пол не триммерится — нормализуется. */
export function trimFields(fields: DrawerFields): DrawerFields {
  return {
    last_name: (fields.last_name || '').trim(),
    first_name: (fields.first_name || '').trim(),
    middle_name: (fields.middle_name || '').trim(),
    name_note: (fields.name_note || '').trim(),
    role: (fields.role || '').trim(),
    years: (fields.years || '').trim(),
    gender: normalizeGender(fields.gender),
  }
}

/**
 * Дифф текущих значений (trim) против lastSaved: только изменившиеся ключи.
 * Пустой объект = PATCH не нужен (паритет legacy collectDiff).
 * Пол не триммерится: сравниваются нормализованные значения напрямую.
 */
export function collectDiff(
  current: DrawerFields,
  lastSaved: DrawerFields,
): Partial<DrawerFields> {
  const diff: Partial<DrawerFields> = {}
  for (const key of FIELD_KEYS) {
    if (key === 'gender') {
      const gender = normalizeGender(current.gender)
      if (gender !== normalizeGender(lastSaved.gender)) diff.gender = gender
      continue
    }
    const value = (current[key] ?? '').trim()
    if (value !== lastSaved[key]) diff[key] = value
  }
  return diff
}

/**
 * id супруга по списку семей дерева (нормализованные пары a<b; пара может
 * быть null — паритет legacy `if (!pair) continue`). Дельта 18.12.2026:
 * семьи вместо spouses.
 */
export function findSpouseId(id: string, families: Family[] | null | undefined): string | null {
  for (const pair of families || []) {
    if (!pair) continue
    if (pair.a === id) return pair.b
    if (pair.b === id) return pair.a
  }
  return null
}

export type RelativeType = 'parent' | 'spouse' | 'child'

/**
 * Пейлоад POST /api/people для кнопок «+ Родитель / + Супруг / + Ребёнок»
 * (расширенный контракт models.PersonCreate) — паритет legacy addRelative.
 * child: parent_ids = [me] (+ spouseId, если семья есть в tree.families).
 * spouse: spouse_id = [me] — бэкенд создаёт семью без дат (дельта 18.12.2026).
 * Неизвестный тип → null (legacy: return без создания).
 */
export function relativePayloads(
  type: RelativeType,
  meId: string,
  spouseId: string | null,
): CreatePersonRequest | null {
  if (type === 'child') {
    const parentIds = [meId]
    if (spouseId) parentIds.push(spouseId)
    return { name: 'Новый родственник', parent_ids: parentIds }
  }
  if (type === 'spouse') {
    return { name: 'Супруг(а)', spouse_id: meId }
  }
  if (type === 'parent') {
    return { name: 'Родитель', child_ids: [meId] }
  }
  return null
}

/**
 * person.media → фото с непустым url (пикер «Из архива») —
 * паритет legacy `(m) => m && m.kind === 'photo' && m.url`.
 */
export function photoFilter(media: Media[] | null | undefined): Media[] {
  return (media || []).filter((m) => m && m.kind === 'photo' && m.url)
}

// ---------- Мать / Отец (привязка существующего человека как родителя) ----------
// Контракт: POST /api/people/{child_id}/parents + DELETE …/parents/{parent_id}
// (docs/API_CONTRACT.md). Логика кандидатов — ЧИСТАЯ (computeGenerationRows —
// без side effects), тестируется в tests/drawer_test.mjs.

export type ParentRole = 'mother' | 'father'

/**
 * Сейчас привязанный родитель заданной роли: мать = родитель с gender 'f',
 * отец = 'm' (пол берётся из people). При нескольких родителях одного пола —
 * первый в порядке parent_child (детерминизм). Такового родителя нет → null.
 */
export function currentParentId(
  personId: string,
  role: ParentRole,
  people: Person[],
  parentChild: ParentChild[] | null | undefined,
): string | null {
  const wanted: Gender = role === 'mother' ? 'f' : 'm'
  const byId = new Map(people.map((p) => [p.id, p]))
  for (const link of parentChild || []) {
    if (!link || link.child_id !== personId) continue
    const parent = byId.get(link.parent_id)
    if (parent && parent.gender === wanted) return parent.id
  }
  return null
}

/**
 * Кандидаты в select «Мать»/«Отец» — объединение двух пулов (по полу НЕ
 * фильтруем), сортировка по имени (tie-break — id, детерминизм):
 *   (a) люди, поколение которых ровно на один выше поколения редактируемого
 *       (computeGenerationRows; родитель = gen ребёнка - 1). Супруги/пары этого
 *       уровня входят автоматически: семейная связь даёт равенство поколений;
 *   (b) люди вообще без родственной связи — из поля tree.isolated (GET
 *       /api/tree не включает изолированных в `people` — бэкенд-фильтр
 *       «ноль рёбер — не в дерево», решение 12.12; поле `isolated` добавлено
 *       по запросу 13.12, случай Смирнова Фёдора).
 * Исключаются: сам редактируемый человек и ВСЕ его потомки (BFS по
 * parent_child; сервер на цикл ответит 400, но в списке их не показываем).
 */
export function parentCandidates(
  personId: string,
  people: Person[],
  parentChild: ParentChild[] | null | undefined,
  families: Family[] | null | undefined,
  isolated: Person[] | null | undefined,
): Person[] {
  const { rows } = computeGenerationRows(
    people,
    parentChild ?? undefined,
    families ?? undefined,
  )
  const myGen = rows.get(personId)

  const links = parentChild || []

  // Потомки редактируемого человека (BFS вниз по parent_child; цикл-сейф через visited).
  const childrenOf = new Map<string, string[]>()
  for (const l of links) {
    if (!l || l.parent_id === l.child_id) continue
    const arr = childrenOf.get(l.parent_id)
    if (arr) arr.push(l.child_id)
    else childrenOf.set(l.parent_id, [l.child_id])
  }
  const descendants = new Set<string>()
  const stack = [personId]
  while (stack.length > 0) {
    const u = stack.pop()!
    for (const c of childrenOf.get(u) || []) {
      if (!descendants.has(c)) {
        descendants.add(c)
        stack.push(c)
      }
    }
  }

  const out = new Map<string, Person>()
  // Пул (a): поколение ровно на один выше поколения редактируемого.
  for (const p of people) {
    if (p.id === personId) continue // себя не предлагаем
    if (descendants.has(p.id)) continue // потомков — нет (сервер отклонил бы цикл)
    const gen = rows.get(p.id)
    const inParentGen = myGen !== undefined && gen !== undefined && gen === myGen - 1
    if (inParentGen) out.set(p.id, p)
  }
  // Пул (b): изолированные (tree.isolated) — в people их нет, берём из отдельного поля.
  for (const p of isolated || []) {
    if (out.has(p.id)) continue // на случай аномалии данных (пересечение пулов)
    if (p.id === personId) continue
    if (descendants.has(p.id)) continue
    out.set(p.id, p)
  }
  return [...out.values()].sort(
    (a, b) => a.name.localeCompare(b.name, 'ru') || a.id.localeCompare(b.id),
  )
}

/**
 * Список опций для select роли: кандидаты + гарантия видимости текущего
 * значения — если привязанный родитель не попал в кандидатов (аномалия
 * данных: цикл, конфликт поколений), добавляем его из people в конец списка.
 */
export function parentOptions(
  currentId: string | null,
  candidates: Person[],
  people: Person[],
): Person[] {
  if (!currentId || candidates.some((p) => p.id === currentId)) return candidates
  const cur = people.find((p) => p.id === currentId)
  return cur ? [...candidates, cur] : candidates
}

/**
 * Дифф изменения select: '' (пустая опция) при привязанном родителе → снять
 * привязку; новый id при отсутствии привязки → привязать; новый id при уже
 * привязанном → ЗАМЕНИТЬ (remove старого + add нового): select однозначный,
 * смена значения означает замену, иначе открывалось бы окно с двумя
 * родителями одной роли; без изменений → null (запрос не нужен).
 */
export type ParentChangeAction =
  | { kind: 'add'; parentId: string }
  | { kind: 'remove'; parentId: string }
  | { kind: 'replace'; removeId: string; addId: string }
  | null

export function parentChangeAction(
  currentId: string | null,
  nextValue: string,
): ParentChangeAction | null {
  const nextId = nextValue || null
  if (nextId === currentId) return null
  if (nextId && currentId) return { kind: 'replace', removeId: currentId, addId: nextId }
  if (nextId) return { kind: 'add', parentId: nextId }
  if (currentId) return { kind: 'remove', parentId: currentId }
  return null
}

/**
 * Кандидаты в select «привязать существующего супруга» — все люди дерева,
 * КРОМЕ: самого редактируемого человека и прямой крови (предки + потомки,
 * BFS по parent_child в обе стороны). В отличие от «Мать»/«Отец» (фильтр по
 * поколению), супруг — горизонтальная связь: поколение НЕ фильтруем, но прямую
 * кровь не предлагаем (нельзя женить на матери/отце/сыне/дочери). Включая
 * изолированных (tree.isolated — люди без рёбер). Сортировка по имени
 * (tie-break — id, детерминизм).
 */
export function spouseCandidates(
  personId: string,
  people: Person[],
  parentChild: ParentChild[] | null | undefined,
  isolated: Person[] | null | undefined,
): Person[] {
  const links = (parentChild || []).filter((l) => l && l.parent_id !== l.child_id)

  const childrenOf = new Map<string, string[]>()
  const parentsOf = new Map<string, string[]>()
  for (const l of links) {
    const arrC = childrenOf.get(l.parent_id)
    if (arrC) arrC.push(l.child_id)
    else childrenOf.set(l.parent_id, [l.child_id])
    const arrP = parentsOf.get(l.child_id)
    if (arrP) arrP.push(l.parent_id)
    else parentsOf.set(l.child_id, [l.parent_id])
  }

  // Прямая кровь: потомки (BFS вниз) + предки (BFS вверх); цикл-сейф через blood.
  const blood = new Set<string>()
  const down = [personId]
  while (down.length > 0) {
    const u = down.pop()!
    for (const c of childrenOf.get(u) || []) {
      if (!blood.has(c)) {
        blood.add(c)
        down.push(c)
      }
    }
  }
  const up = [personId]
  while (up.length > 0) {
    const u = up.pop()!
    for (const p of parentsOf.get(u) || []) {
      if (!blood.has(p)) {
        blood.add(p)
        up.push(p)
      }
    }
  }

  const out = new Map<string, Person>()
  for (const p of [...(people || []), ...(isolated || [])]) {
    if (!p || p.id === personId) continue
    if (blood.has(p.id)) continue
    out.set(p.id, p)
  }
  return [...out.values()].sort(
    (a, b) => a.name.localeCompare(b.name, 'ru') || a.id.localeCompare(b.id),
  )
}

/**
 * Строка буфера обмена для кнопки «копировать» у person_id (бейдж
 * PersonIdBadge в PersonDrawer + PersonFeed): РОВНО формат
 * `"person_id": "<значение>"` — двойные кавычки вокруг ключа и значения,
 * запятая-пробел между, без фигурных скобок. Чистая функция — покрыта
 * tests/copyPersonId_test.mjs (node strip-types).
 */
export function formatPersonIdCopy(personId: string): string {
  return `"person_id": "${personId}"`
}

// ---------- Союзы/браки: черновик периода + персонные номера (дельта 26.12.2026) ----------
// Хелперы общие для PersonDrawer («Союзы и браки») и боковой карточки союза
// UnionCard (фича 26.12: клик по union-узлу графа открывает карточку союза).

/** Черновик периода союза: даты/причина/note как свободный текст (ТЗ 18.12);
 *  marriage_order_a/_b — строки числовых полей (фича 26.12; '' — не задан):
 *  ПЕРСОННЫЕ номера брака для партнёров a и b РАЗДЕЛЬНО (у супругов могут
 *  различаться — требование владельца 26.12.2026). */
export type UnionDraft = {
  marriage_date: string
  end_date: string
  end_reason: string
  note: string
  marriage_order_a: string
  marriage_order_b: string
}

/** Персонный номер брака → строка черновика (null → '' — «неизвестен»). */
export const orderToStr = (v: number | null | undefined): string =>
  v == null ? '' : String(v)

/** Черновик из текущих значений семьи (базис сравнения / сброс правок). */
export function unionDraftFrom(f: Family): UnionDraft {
  return {
    marriage_date: f.marriage_date,
    end_date: f.end_date,
    end_reason: f.end_reason,
    note: f.note,
    marriage_order_a: orderToStr(f.marriage_order_a),
    marriage_order_b: orderToStr(f.marriage_order_b),
  }
}

/** Черновой персонный номер отличается от сохранённого (пустая строка =
 *  «без изменений»: сброс в «неизвестен» через API не поддерживается —
 *  PATCH None-поля не трогает). Поля a и b проверяются НЕЗАВИСИМО. */
export const orderDirty = (d: UnionDraft, f: Family): boolean => {
  const va = d.marriage_order_a.trim()
  const vb = d.marriage_order_b.trim()
  return (
    (va !== '' && va !== orderToStr(f.marriage_order_a)) ||
    (vb !== '' && vb !== orderToStr(f.marriage_order_b))
  )
}

/** Черновик союза отличается от сохранённых значений (dirty-кнопка «Сохранить»
 *  и проверка несохранённых правок при закрытии). */
export function unionDirty(d: UnionDraft, f: Family): boolean {
  return (
    d.marriage_date !== f.marriage_date ||
    d.end_date !== f.end_date ||
    d.end_reason !== f.end_reason ||
    d.note !== f.note ||
    orderDirty(d, f)
  )
}

/** Разбор персонного номера брака из строки черновика:
 *  '' — «без изменений» (value null, invalid false — PATCH-поле не шлём);
 *  «целое ≥ 1» — value = число; иначе invalid true (тост
 *  drawer.marriageOrderInvalid, PATCH не отправляется). */
export function parseMarriageOrder(raw: string): { value: number | null; invalid: boolean } {
  const trimmed = raw.trim()
  if (trimmed === '') return { value: null, invalid: false }
  const num = Number(trimmed)
  if (!Number.isInteger(num) || num < 1) return { value: null, invalid: true }
  return { value: num, invalid: false }
}

/** Опции select «Причина окончания» (единый список для PersonDrawer и UnionCard). */
export const END_REASONS: Array<{ value: Family['end_reason']; labelKey: MessageKey }> = [
  { value: '', labelKey: 'drawer.endReasonPeriod' },
  { value: 'divorce', labelKey: 'drawer.endReasonDivorce' },
  { value: 'death', labelKey: 'drawer.endReasonDeath' },
  { value: 'other', labelKey: 'drawer.endReasonOther' },
]
