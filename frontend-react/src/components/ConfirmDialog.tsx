// ConfirmDialog.tsx — общий диалог подтверждения (волна 2, D1 п.3/п.5).
//
// Одно место для двух сценариев: подтверждение удаления персоны (карточка
// drawer с графа и лента «Данные» — без дублирования строк) и подтверждение
// закрытия edit-drawer с несохранёнными изменениями (D1 п.4).
//
// А11y (план D1): дефолтный фокус — на кнопке «Отмена» (безопасное действие
// по умолчанию); role="dialog" + aria-modal; Esc на самом диалоге закрывает
// его (stopPropagation — событие не уходит в window-слушатели drawer'а/графу).

import { useEffect, useRef, type ReactNode } from 'react'
import { useLang } from '../i18n'

export interface ConfirmDialogProps {
  /** aria-label диалога. */
  label: string
  /** Текст сообщения (ReactNode — имя персоны и счётчики подставляются вызывающей стороной). */
  text: ReactNode
  /** Надпись кнопки подтверждения («Удалить», «Закрыть»). */
  confirmLabel: string
  /** Опасное подтверждение: кнопка confirm в var(--danger). */
  danger?: boolean
  /** Запрос в полёте: кнопки блокируются (двойной клик не удвоит DELETE). */
  busy?: boolean
  onConfirm: () => void
  onCancel: () => void
}

export default function ConfirmDialog({
  label,
  text,
  confirmLabel,
  danger = false,
  busy = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const { t } = useLang()
  const cancelRef = useRef<HTMLButtonElement>(null)

  // Дефолтный фокус — «Отмена» (acceptance D1): случайный Enter не удалит данные.
  useEffect(() => {
    cancelRef.current?.focus()
  }, [])

  return (
    <div
      className="confirm-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          // Свой Esc закрывает только диалог; всплытие в window-слушатели
          // (закрытие drawer'а, сброс пути графа) гасим.
          e.preventDefault()
          e.stopPropagation()
          if (!busy) onCancel()
        }
      }}
      onClick={(e) => {
        // Клик по подложке — отмена (но не во время запроса).
        if (e.target === e.currentTarget && !busy) onCancel()
      }}
    >
      <div className="confirm-card">
        <div className="confirm-text">{text}</div>
        <div className="confirm-actions">
          <button
            ref={cancelRef}
            type="button"
            className="btn btn-outline"
            disabled={busy}
            onClick={onCancel}
          >
            {t('common.cancel')}
          </button>
          <button
            type="button"
            className={`btn ${danger ? 'btn-danger' : 'btn-black'}`}
            disabled={busy}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}