// PersonIdBadge.tsx — бейдж person_id с кнопкой копирования (фича «копировать id»).
// Общий для PersonDrawer (самый верх панели, над аватаром и полями ФИО) и
// PersonFeed (шапка карточки, под именем). Формат буфера — чистый хелпер
// formatPersonIdCopy (drawerState.ts, покрыт tests/copyPersonId_test.mjs):
// "person_id": "<значение>" — двойные кавычки вокруг ключа и значения.

import { useEffect, useRef, useState } from 'react'
import { formatPersonIdCopy } from './drawerState'
import { copyText } from '../clipboard'
import { useLang } from '../i18n'

/** Длительность фидбека «Скопировано» после успешного копирования, мс. */
const COPIED_FEEDBACK_MS = 1500

export default function PersonIdBadge({ personId }: { personId: string }) {
  const { t } = useLang()
  const [copied, setCopied] = useState(false)
  const timerRef = useRef<number | null>(null)
  // Смена персоны — сброс фидбека; размонтирование — гасим таймер.
  useEffect(() => {
    setCopied(false)
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
    }
  }, [personId])

  const handleCopy = () => {
    void copyText(formatPersonIdCopy(personId)).then((ok) => {
      if (!ok) return
      setCopied(true)
      if (timerRef.current !== null) window.clearTimeout(timerRef.current)
      timerRef.current = window.setTimeout(() => setCopied(false), COPIED_FEEDBACK_MS)
    })
  }

  return (
    <div className="person-id-badge">
      <code className="person-id-value" title={personId}>
        {personId}
      </code>
      <button
        type="button"
        className="person-id-copy"
        aria-label={copied ? t('common.copied') : t('common.copy')}
        onClick={handleCopy}
      >
        {copied ? t('common.copied') : t('common.copy')}
      </button>
    </div>
  )
}