// Revision API — автообновление фронта при внешних изменениях (26.12.2026).
//
// Бэкенд: familytree/api.py — GET /api/revision (контракт docs/API_CONTRACT.md,
// раздел «GET /api/revision»). Значение — ЦЕЛОЕ число, монотонный счётчик
// ВСЕХ записей БД (db.get_revision: REST, MCP, сид — один инкремент на
// транзакцию записи). Фронт опрашивает значение (~раз в 5 секунд + одноразово
// на window focus): изменилось → перезагружает дерево и заметки (App.tsx).
//
// Самодостаточный модуль: импортирует ТОЛЬКО token.ts (явные .ts-расширения —
// node ESM type-stripping в tests/резолвит цепочку только с явными расширениями;
// см. шапку notes.ts). Стиль — по образцу src/api/notes.ts.

import type { RevisionResponse } from './types.ts'
import { authFetch } from './token.ts'

/** GET /api/revision → ревизия (целое число). Ошибка (non-2xx) → throw. */
export async function getRevision(): Promise<number> {
  const res = await authFetch('/api/revision')
  if (!res.ok) {
    throw new Error(await errorText(res))
  }
  const body = (await res.json()) as RevisionResponse
  // Runtime-проверка контракта (N4, ревью 26.12.2026): формат зафиксирован —
  // ЦЕЛОЕ число; любое отклонение ловим здесь, а не в сравнении ревизий.
  if (typeof body.revision !== 'number') {
    throw new Error('GET /api/revision: unexpected body — revision is not a number')
  }
  return body.revision
}

/** ЧИСТАЯ логика сравнения ревизий (покрыта tests/revision_test.mjs):
 * изменилось ли значение с прошлого опроса.
 * prev=null (ещё не получали — начальная загрузка) → false: начальная
 * загрузка свежая, перезапускать нечего. next=null (ошибка запроса) →
 * false: при сетевом сбое не перезагружаем. */
export function revisionChanged(prev: number | null, next: number | null): boolean {
  return prev !== null && next !== null && prev !== next
}

/** Сообщение ошибки бэкенда {"error": …} / {"detail": …}; fallback — HTTP-статус.
 *
 * Дубль errorText из notes.ts СОЗНАТЕЛЕН (N6, ревью 26.12.2026): конвенция
 * src/api/ — самодостаточные модули, импортирующие ТОЛЬКО token.ts (шапки
 * notes.ts/revision.ts; node type-stripping резолвит цепочку только с явными
 * расширениями). Общий хелпер вынести — отдельная задача, когда таких модулей
 * станет больше; связность revision.ts ↔ notes.ts сломала бы конвенцию. */
async function errorText(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { error?: string; detail?: string }
    return body.error ?? body.detail ?? `HTTP ${res.status}`
  } catch {
    // тело не JSON (шлюз/обрыв) — статус вместо сообщения
    return `HTTP ${res.status}`
  }
}
