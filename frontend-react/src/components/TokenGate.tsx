// TokenGate — полноэкранный ввод ключа доступа (security-слой, 21.12.2026).
//
// Показывается, когда сервер требует токен (/api/meta.auth_required) и в
// браузере его нет (первый визит), либо любой запрос вернул 401 (ключ
// неверный — prop invalid). Один input + кнопка; после ввода App сохраняет
// токен и перезапускает загрузку данных с заголовком Authorization.
//
// Хинт (W10, 24.12.2026): по сценарию сервера из /api/meta (prop meta) —
// network/file/env/нейтральный; выбор ключа — tokenHint.ts.
import { useState, type FormEvent } from 'react'
import type { ServerMeta } from '../api/types'
import { useLang } from '../i18n'
import { authHintKey } from '../tokenHint'

export default function TokenGate({
  onSubmit,
  invalid,
  meta,
}: {
  onSubmit: (token: string) => void
  /** Ключ уже вводили, но сервер ответил 401 — показать ошибку. */
  invalid?: boolean
  /** Режим сервера (публичный GET /api/meta, W10): хинт собирается
   * по сценарию network/file/env; null/undefined — нейтральный. */
  meta?: ServerMeta | null
}) {
  const { t } = useLang()
  const [value, setValue] = useState('')

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    const token = value.trim()
    if (!token) return
    onSubmit(token)
  }

  return (
    <div className="token-gate">
      <form className="token-gate-card" onSubmit={handleSubmit}>
        <h1 className="token-gate-title">{t('auth.title')}</h1>
        <p className="token-gate-hint">{t(authHintKey(meta))}</p>
        <input
          className="token-gate-input"
          type="password"
          value={value}
          onChange={(e) => setValue(e.target.value)}
          placeholder={t('auth.placeholder')}
          autoFocus
          autoComplete="off"
          aria-label={t('auth.placeholder')}
        />
        {invalid && (
          <p className="token-gate-error" role="alert">
            {t('auth.invalid')}
          </p>
        )}
        <button className="token-gate-submit" type="submit">
          {t('auth.submit')}
        </button>
      </form>
    </div>
  )
}