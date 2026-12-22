// people.ts — типизированный REST-клиент мутаций персон и медиа.
// Контракт: docs/API_CONTRACT.md (familytree/api.py). Все ошибки — JSON
// {"error": "…"} (404/400/422) — разбирается в ApiError; сетевые сбои —
// TypeError от fetch (уловить и показать на стороне вызова).

import type {
  AddParentResponse,
  BioBlock,
  CreateBioBlockRequest,
  CreateFamilyRequest,
  CreateMediaLinkRequest,
  CreatePersonRequest,
  Family,
  Media,
  MediaKind,
  OkResponse,
  Person,
  PersonDetailResponse,
  UpdateBioBlockRequest,
  UpdateFamilyRequest,
  UpdatePersonRequest,
} from './types'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

/** non-OK → ApiError с detail из JSON-поля `error` (фолбэк: "HTTP <status>"). */
async function throwForError(res: Response): Promise<void> {
  if (res.ok) return
  let message = `HTTP ${res.status}`
  try {
    const body = (await res.json()) as { error?: unknown }
    if (body && typeof body.error === 'string' && body.error) message = body.error
  } catch {
    // тело не JSON — оставляем статус
  }
  throw new ApiError(res.status, message)
}

export async function json<T>(res: Response): Promise<T> {
  await throwForError(res)
  return (await res.json()) as T
}

import { authFetch } from './token'

export const JSON_HEADERS = { 'Content-Type': 'application/json' }

/** PATCH /api/people/{id} — live-save дифф и фото. */
export async function updatePerson(id: string, patch: UpdatePersonRequest): Promise<Person> {
  const res = await authFetch(`/api/people/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: JSON_HEADERS,
    body: JSON.stringify(patch),
  })
  return json<Person>(res)
}

/** POST /api/people — создание со связями (расширенный контракт PersonCreate). */
export async function createPerson(payload: CreatePersonRequest): Promise<Person> {
  const res = await authFetch('/api/people', {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(payload),
  })
  return json<Person>(res)
}

/** DELETE /api/people/{id}. */
export async function deletePerson(id: string): Promise<OkResponse> {
  const res = await authFetch(`/api/people/${encodeURIComponent(id)}`, { method: 'DELETE' })
  return json<OkResponse>(res)
}

/**
 * POST /api/people/{child_id}/parents — привязка существующего человека как
 * родителя (идемпотентно: ребро уже есть → {"ok": true} без ids). Ошибки:
 * 404 (child), 400 (parent неизвестен / parent==child / цикл).
 */
export async function addParent(childId: string, parentId: string): Promise<AddParentResponse> {
  const res = await authFetch(`/api/people/${encodeURIComponent(childId)}/parents`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ parent_id: parentId }),
  })
  return json<AddParentResponse>(res)
}

/**
 * DELETE /api/people/{child_id}/parents/{parent_id} — снятие ребра
 * родитель↔ребёнок. Идемпотентно: нет ребра → {"ok": true}; 404 — кто-то
 * из людей не найден.
 */
export async function removeParent(childId: string, parentId: string): Promise<OkResponse> {
  const res = await authFetch(
    `/api/people/${encodeURIComponent(childId)}/parents/${encodeURIComponent(parentId)}`,
    { method: 'DELETE' },
  )
  return json<OkResponse>(res)
}

/**
 * POST /api/people/{person_id}/families — создать семью (брачный союз) с
 * периодом. Идемпотентно по паре: семья уже есть → возвращается как есть
 * (даты не затираются). Ответ — Family. Ошибки: 404 (person), 400 (супруг
 * неизвестен / сам-с-собой / cross-tree), 422 (end_reason вне списка).
 */
export async function createFamily(
  personId: string,
  body: CreateFamilyRequest,
): Promise<Family> {
  const res = await authFetch(`/api/people/${encodeURIComponent(personId)}/families`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  })
  return json<Family>(res)
}

/** PATCH /api/families/{family_id} — частичное обновление семьи (даты/note). */
export async function updateFamily(
  familyId: string,
  patch: UpdateFamilyRequest,
): Promise<Family> {
  const res = await authFetch(`/api/families/${encodeURIComponent(familyId)}`, {
    method: 'PATCH',
    headers: JSON_HEADERS,
    body: JSON.stringify(patch),
  })
  return json<Family>(res)
}

/** DELETE /api/families/{family_id} — удалить семью. 404 — семьи нет. */
export async function deleteFamily(familyId: string): Promise<OkResponse> {
  const res = await authFetch(`/api/families/${encodeURIComponent(familyId)}`, {
    method: 'DELETE',
  })
  return json<OkResponse>(res)
}

export interface UploadMediaOptions {
  title?: string
  kind?: MediaKind
}

/** POST /api/people/{id}/media — multipart (поля file/title/kind). */
export async function uploadMedia(
  personId: string,
  file: File,
  opts: UploadMediaOptions = {},
): Promise<Media> {
  const form = new FormData()
  form.append('file', file)
  form.append('title', opts.title ?? '')
  if (opts.kind) form.append('kind', opts.kind)
  const res = await authFetch(`/api/people/${encodeURIComponent(personId)}/media`, {
    method: 'POST',
    body: form,
  })
  return json<Media>(res)
}

/** DELETE /api/media/{id}. */
export async function deleteMedia(id: string): Promise<OkResponse> {
  const res = await authFetch(`/api/media/${encodeURIComponent(id)}`, { method: 'DELETE' })
  return json<OkResponse>(res)
}

/** PATCH /api/media/{id} — частичное обновление метаданных (rotation). */
export async function updateMedia(id: string, body: { rotation?: number }): Promise<Media> {
  const res = await authFetch(`/api/media/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  })
  return json<Media>(res)
}

/** GET /api/people/{id} — карточка с блоками био (GET /api/tree блоки не отдаёт). */
export async function fetchPerson(id: string): Promise<PersonDetailResponse> {
  const res = await authFetch(`/api/people/${encodeURIComponent(id)}`)
  return json<PersonDetailResponse>(res)
}

/** POST /api/people/{id}/blocks — добавить блок биографии. */
export async function addBioBlock(
  personId: string,
  body: CreateBioBlockRequest,
): Promise<BioBlock> {
  const res = await authFetch(`/api/people/${encodeURIComponent(personId)}/blocks`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  })
  return json<BioBlock>(res)
}

/** PATCH /api/blocks/{block_id} — частичное обновление блока био. */
export async function updateBioBlock(
  blockId: string,
  patch: UpdateBioBlockRequest,
): Promise<BioBlock> {
  const res = await authFetch(`/api/blocks/${encodeURIComponent(blockId)}`, {
    method: 'PATCH',
    headers: JSON_HEADERS,
    body: JSON.stringify(patch),
  })
  return json<BioBlock>(res)
}

/** DELETE /api/blocks/{block_id}. */
export async function deleteBioBlock(blockId: string): Promise<OkResponse> {
  const res = await authFetch(`/api/blocks/${encodeURIComponent(blockId)}`, { method: 'DELETE' })
  return json<OkResponse>(res)
}

/** POST /api/people/{id}/media/link. */
export async function addMediaLink(personId: string, body: CreateMediaLinkRequest): Promise<Media> {
  const res = await authFetch(`/api/people/${encodeURIComponent(personId)}/media/link`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify(body),
  })
  return json<Media>(res)
}
