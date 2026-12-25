// Notes API — фича «Заметки» (25.12.2026): per-tree заметки; с WYSIWYG
// (25.12.2026) — HTML-строка (санитизация на клиенте, src/notesHtml.ts).
//
// Бэкенд: familytree/api.py — GET/PUT /api/trees/{tree_id}/notes (контракт
// docs/API_CONTRACT.md, раздел «Заметки дерева»). Заметки живут в колонке
// trees.notes (идемпотентная миграция _migrate_tree_notes): у каждого дерева
// свои заметки.
//
// Самодостаточный модуль: импортирует ТОЛЬКО token.ts (явные .ts-расширения —
// node ESM type-stripping в tests/notesApi_test.mjs резолвит цепочку только с
// явными расширениями; people.ts содержит импорт без расширения, и его
// подтягивание ломало бы резолв в Node). Стиль — по образцу src/api/trees.ts
// (authFetch, encodeURIComponent, типизированные тела).

import type { TreeNotes } from './types.ts'
import { authFetch } from './token.ts'

const JSON_HEADERS = { 'Content-Type': 'application/json' }

/** GET /api/trees/{treeId}/notes → HTML-строка заметок. Ошибка (non-2xx) → throw. */
export async function getTreeNotes(treeId: string): Promise<string> {
  const res = await authFetch(`/api/trees/${encodeURIComponent(treeId)}/notes`)
  if (!res.ok) {
    throw new Error(await errorText(res))
  }
  const body = (await res.json()) as TreeNotes
  return body.notes
}

/** PUT /api/trees/{treeId}/notes — полная замена HTML. Возвращает принятую строку. */
export async function putTreeNotes(treeId: string, notes: string): Promise<string> {
  const res = await authFetch(`/api/trees/${encodeURIComponent(treeId)}/notes`, {
    method: 'PUT',
    headers: JSON_HEADERS,
    body: JSON.stringify({ notes }),
  })
  if (!res.ok) {
    throw new Error(await errorText(res))
  }
  const body = (await res.json()) as TreeNotes
  return body.notes
}

/** Сообщение ошибки бэкенда {"error": …} / {"detail": …}; fallback — HTTP-статус. */
async function errorText(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { error?: string; detail?: string }
    return body.error ?? body.detail ?? `HTTP ${res.status}`
  } catch {
    // тело не JSON (шлюз/обрыв) — статус вместо сообщения
    return `HTTP ${res.status}`
  }
}
