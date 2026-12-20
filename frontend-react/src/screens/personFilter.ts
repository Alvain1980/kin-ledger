// personFilter.ts — чистый фильтр списка людей по строке поиска.
// Требование: «плашка для поиска человека в самом верху
// панели с ФИО; при поиске накладывает фильтр на список».
//
// Логика намеренно минимальная и тестируемая вне React (tests/search_test.mjs):
// подстрока по любому из ФИО-полей, регистронезависимо, с нормализацией ё→е
// (в русских фамилиях это одна буква; «Иванов» и «Иванёв» — один
// человек поиска).
//
// Дельта 20.12.2026 (три поля ФИО): матчим по last_name/first_name/middle_name/
// name_note И по display-строке name. Поле name — каноническая сборка
// «Фамилия Имя Отчество (note)», поэтому запросы через границу полей
// («ов Анато») ловятся именно через него; по отдельным полям — «Пётр»,
// «Анатольевна» и хвосты пояснений.

/** Нормализация для поиска: нижний регистр + ё→е. */
export function normalizeForSearch(s: string | null | undefined): string {
  return (s || '').toLowerCase().replace(/ё/g, 'е')
}

/** Поля персоны, участвующие в поиске (Person + ФИО-дельта 20.12.2026). */
export type SearchablePerson = {
  name?: string | null
  last_name?: string | null
  first_name?: string | null
  middle_name?: string | null
  name_note?: string | null
}

/** Фильтр списка по ФИО: пустой запрос (или только пробелы) — список без изменений. */
export function filterPeopleByQuery<T extends SearchablePerson>(
  people: T[],
  query: string | null | undefined,
): T[] {
  const q = normalizeForSearch((query || '').trim())
  if (!q) return people
  return people.filter((p) =>
    [p.name, p.last_name, p.first_name, p.middle_name, p.name_note].some((field) =>
      normalizeForSearch(field).includes(q),
    ),
  )
}