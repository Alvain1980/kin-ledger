// backupClient.ts — клиент бэкапа для браузера (волна feat/data-backup,
// пункт C, 24.12.2026; ADDITIVE-импорт с feat/import-as-new-tree).
//
// Браузерный путь (HTTP): экспорт GET /api/backup/export (download),
// инспекция POST /api/backup/inspect (превью «сейчас → добавится»),
// импорт POST /api/backup/import {mode: archive|folder, path}. Все запросы
// через authFetch (bearer-токен, 401 → TokenGate). Ошибки бэкенда —
// ApiError/BackupError → HTTP 400 с понятным текстом в теле {error}:
// показываем как есть.
//
// ADDITIVE-импорт: деревья источника ДОБАВЛЯЮТСЯ в текущую базу НОВЫМИ
// деревьями (новые ID, remap ссылок) — существующие деревья/люди/семьи не
// заменяются и не удаляются; needs_restart=false (подмены БД больше нет).
//
// Desktop-путь (pywebview js_api) живёт в desktop.ts (getDesktopBackupApi):
// нативные диалоги (выбор пути) + подтверждение в UI + тот же сервис
// backup.py; форма результата эквивалентна.
//
// Чистые хелперы (parseDownloadFilename, treeCounts, triggerBlobDownload)
// вынесены для юнит-тестов tests/backup_test.mjs — без window/fetch/document.

import { authFetch } from './api/token.ts'

/** counts из manifest.json архива (формат familytree/backup.py). */
export interface BackupCounts {
  people: number
  families: number
  media_files: number
  /** Относительные пути медиа, которых нет на диске (в архив не вошли). */
  media_missing: string[]
}

/** manifest.json внутри .kinbackup. */
export interface BackupManifest {
  app_version: string
  exported_at: string
  schema_marker?: string
  counts: BackupCounts
}

/** Ответ POST /api/backup/inspect (manifest + zip_ok, без полной распаковки). */
export interface BackupInspectResponse {
  manifest?: BackupManifest
  zip_ok?: boolean
  archive?: string
}

/** Успешный ADDITIVE-импорт (HTTP-ответ POST /api/backup/import): сколько
 * деревьев/людей/семей/медиа-записей ДОБАВЛЕНО в текущую базу. */
export interface BackupImportResult {
  trees: number
  people: number
  families: number
  media: number
  /** false у текущего сервиса (additive-вставка видна серверу сразу;
   * подмены БД больше нет); поле оставлено для совместимости. */
  needs_restart: boolean
}

/** Результат desktop-экспорта (exe_launcher._DesktopJsApi.backup_export). */
export interface DesktopExportResult {
  ok: boolean
  path?: string
  manifest?: { counts?: BackupCounts }
  error?: string
  /** true — пользователь отменил нативный диалог (НЕ ошибка). */
  cancelled?: boolean
}

/** Результат desktop-импорта (backup_import_archive / backup_import_folder). */
export interface DesktopImportResult {
  ok: boolean
  trees?: number
  people?: number
  families?: number
  media?: number
  needs_restart?: boolean
  error?: string
  cancelled?: boolean
}

/** Имена people+isolated и families для превью импорта (GET /api/tree).
 * Эндпоинта GET /api/people нет — листинг людей живёт в ответе дерева. */
export interface TreeCounts {
  people: number
  families: number
}

export function treeCounts(
  tree: { people?: unknown[]; isolated?: unknown[]; families?: unknown[] } | null | undefined,
): TreeCounts {
  const people = (tree?.people?.length ?? 0) + (tree?.isolated?.length ?? 0)
  return { people, families: tree?.families?.length ?? 0 }
}

/** Имя файла из заголовка Content-Disposition (attachment; filename=…).
 * Приоритет у RFC 5987 filename*=UTF-8''… (percent-encoding); затем
 * filename="…"/filename=…; нет имени → null (вызывающий ставит дефолт). */
export function parseDownloadFilename(contentDisposition: string | null): string | null {
  if (!contentDisposition) return null
  const ext = /filename\*=(?:UTF-8|utf-8)''([^;]+)/.exec(contentDisposition)
  if (ext) {
    try {
      return decodeURIComponent(ext[1].trim())
    } catch {
      // битый percent-encoding — fall through к простому filename=
    }
  }
  const plain = /filename="?([^";]+)"?/.exec(contentDisposition)
  return plain ? plain[1].trim() : null
}

/** Скачать blob как файл (anchor + objectURL). Вне браузера — no-op. */
export function triggerBlobDownload(blob: Blob, filename: string): void {
  if (typeof document === 'undefined' || typeof window === 'undefined') return
  try {
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    document.body.appendChild(a)
    a.click()
    a.remove()
    // objectURL освобождаем с задержкой: click уже запустил скачивание.
    window.setTimeout(() => URL.revokeObjectURL(url), 1000)
  } catch {
    // приватный режим/iframe — best-effort, UI не роняем
  }
}

/** Браузерный экспорт: GET /api/backup/export → {filename, blob}.
 * Нерезкодовый ответ (409/400 с {error}) → исключение с текстом бэкенда. */
export async function browserExport(): Promise<{ filename: string; blob: Blob }> {
  const res = await authFetch('/api/backup/export')
  if (!res.ok) {
    const body = (await res.json().catch(() => ({}))) as { error?: string }
    throw new Error(body.error ?? `export failed: HTTP ${res.status}`)
  }
  const filename =
    parseDownloadFilename(res.headers.get('content-disposition')) ??
    'kinledger-backup.kinbackup'
  return { filename, blob: await res.blob() }
}

/** POST /api/backup/inspect {path} — превью архива; ошибка → исключение. */
export async function browserInspect(path: string): Promise<BackupInspectResponse> {
  const res = await authFetch('/api/backup/inspect', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ path }),
  })
  const body = (await res.json().catch(() => ({}))) as BackupInspectResponse & {
    error?: string
  }
  if (!res.ok) throw new Error(body.error ?? `inspect failed: HTTP ${res.status}`)
  return body
}

/** POST /api/backup/import {mode, path} — ADDITIVE-импорт (деревья источника
 * добавляются НОВЫМИ деревьями); ошибка → исключение. */
export async function browserImport(
  mode: 'archive' | 'folder',
  path: string,
): Promise<BackupImportResult> {
  const res = await authFetch('/api/backup/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ mode, path }),
  })
  const body = (await res.json().catch(() => ({}))) as BackupImportResult & {
    error?: string
  }
  if (!res.ok) throw new Error(body.error ?? `import failed: HTTP ${res.status}`)
  return body
}