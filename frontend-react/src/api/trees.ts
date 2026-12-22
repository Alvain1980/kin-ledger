// trees.ts — типизированный REST-клиент макро-уровня «деревья» (одна БД →
// много деревьев). Контракт: docs/API_CONTRACT.md (familytree/api.py).
// Ошибки — JSON {"error": "…"} (400/404); HTTP-хелперы (json/JSON_HEADERS)
// переиспользуются из people.ts, чтобы не дублировать разбор ошибок.

import type { OkResponse, Tree, TreesResponse } from './types'
import { json, JSON_HEADERS } from './people'
import { authFetch } from './token'

/** GET /api/trees — список всех деревьев (с числом людей в каждом). */
export async function listTrees(): Promise<TreesResponse> {
  const res = await authFetch('/api/trees')
  return json<TreesResponse>(res)
}

/** POST /api/trees — создать дерево (201 → Tree). Пустое имя → 400. */
export async function createTree(name: string): Promise<Tree> {
  const res = await authFetch('/api/trees', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ name }),
  })
  return json<Tree>(res)
}

/** PATCH /api/trees/{id} — переименовать дерево (Tree; 404 если не найдено). */
export async function renameTree(id: string, name: string): Promise<Tree> {
  const res = await authFetch(`/api/trees/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: JSON_HEADERS,
    body: JSON.stringify({ name }),
  })
  return json<Tree>(res)
}

/** DELETE /api/trees/{id} — удалить дерево вместе со всеми его людьми. */
export async function deleteTree(id: string): Promise<OkResponse> {
  const res = await authFetch(`/api/trees/${encodeURIComponent(id)}`, { method: 'DELETE' })
  return json<OkResponse>(res)
}
