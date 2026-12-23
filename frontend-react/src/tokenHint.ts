// tokenHint.ts — выбор хинта TokenGate по сценарию сервера (W10, 24.12.2026).
//
// Хинт не должен лгать о том, ГДЕ ключ: network-режим → ключ у владельца
// сервера; локально + файл → %APPDATA%\KinLedger\token (открыть Блокнотом);
// локально + env → переменная окружения KINLEDGER_TOKEN (про файл НЕ
// утверждать). Источник неизвестен (meta не загрузилась / старый сервер без
// поля token_source) → нейтральный auth.hint.

import type { ServerMeta } from './api/types'
import type { MessageKey } from './i18n'

/** Ключ i18n хинта TokenGate для /api/meta (network_mode + token_source). */
export function authHintKey(meta: ServerMeta | null | undefined): MessageKey {
  if (meta?.network_mode) return 'auth.hint.network'
  if (meta?.token_source === 'file') return 'auth.hint.file'
  if (meta?.token_source === 'env') return 'auth.hint.env'
  return 'auth.hint'
}