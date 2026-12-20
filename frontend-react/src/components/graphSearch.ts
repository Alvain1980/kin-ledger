// graphSearch.ts — чистая логика поиска людей в тулбаре графа (волна 1, 20.12).
//
// Фильтрация НЕ дублирует personFilter: нормализация (регистр, ё→е) и
// подстрока — внутри filterPeopleByQuery (src/screens/personFilter.ts);
// здесь только форма результата для выпадающего списка и навигация по нему.
// Тестируется вне React: tests/graphSearch_test.mjs.

import { filterPeopleByQuery, type SearchablePerson } from '../screens/personFilter.ts'

/** Строка результата поиска: id (uuid) для прыжка + данные для отображения. */
export interface SearchResult {
  id: string
  name: string
  years: string
}

/** Сколько результатов показывает список (ограничение высоты dropdown). */
export const SEARCH_MAX_RESULTS = 12

/**
 * Поиск людей по ФИО для графа: тот же фильтр, что и у экрана «Данные»
 * (filterPeopleByQuery), плюс форма результата (id/name/years). Пустой
 * запрос (или только пробелы) → пустой список — в отличие от фильтра списка
 * «Данные» (там пустой запрос оставляет список целиком), в dropdown графа
 * пустой запрос не показывает всех.
 */
export function searchPeople(
  people: (SearchablePerson & { id: string; years?: string | null })[],
  query: string | null | undefined,
  limit: number = SEARCH_MAX_RESULTS,
): SearchResult[] {
  const q = (query ?? '').trim()
  if (!q) return []
  return filterPeopleByQuery(people, q)
    .slice(0, limit)
    .map((p) => ({ id: p.id, name: p.name ?? '', years: p.years ?? '' }))
}

/** Результат под индексом для Enter/клик; вне диапазона → null. */
export function resultAt(results: SearchResult[], idx: number): SearchResult | null {
  if (idx < 0 || idx >= results.length) return null
  return results[idx]
}

/**
 * Перемещение активного индекса стрелками с зацикливанием; пустой список → -1
 * (ничего не активно). current = -1 (ничего не выбрано): стрелка вниз → 0
 * (первый), стрелка вверх → count-1 (последний) — -1 не участвует в модульной
 * арифметики, иначе «вверх из ничего» дало бы не последний элемент.
 */
export function moveActiveIdx(current: number, delta: number, count: number): number {
  if (count <= 0) return -1
  if (current < 0) return delta < 0 ? count - 1 : 0
  return (((current + delta) % count) + count) % count
}