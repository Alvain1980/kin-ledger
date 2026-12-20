// LangPopover — глобус-поповер выбора языка (дельта 20.12.2026, i18n).
//
// Кнопка 🌐 в topbar-right: открывает маленький поповер со списком локалей
// из реестра i18n (listLocales — самоназвание из ключа __name ресурса, НЕ
// хардкодим; добавление языка не требует правок здесь). Клик по языку —
// setLang (пишет ft.lang, синхронизирует <html lang>, перерисовывает всё
// через стор useLang) + закрытие. Клик вне / Esc — закрытие.
//
// Сегмент RU/EN в панели настроек (SettingsDrawer) — тот же стор, дубль
// синхронный: смена языка отсюда мгновенно видна в поповере и наоборот.

import { useEffect, useRef, useState } from 'react'
import { useLang, type Lang } from '../i18n'

export default function LangPopover() {
  const { lang, setLang, t, locales } = useLang()
  const [open, setOpen] = useState(false)
  const wrapRef = useRef<HTMLDivElement>(null)

  // Клик вне поповера — закрытие (capture-фаза: не мешаем внутренним кликам).
  useEffect(() => {
    if (!open) return
    function onDown(e: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false)
      }
    }
    document.addEventListener('mousedown', onDown, true)
    return () => document.removeEventListener('mousedown', onDown, true)
  }, [open])

  // Esc — закрытие (паритет с drawer'ами и требованием задачи).
  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  function pick(next: Lang) {
    setLang(next)
    setOpen(false)
  }

  return (
    <div className="lang-pop-wrap" ref={wrapRef}>
      <button
        type="button"
        className="icon-btn lang-globe-btn"
        onClick={() => setOpen((v) => !v)}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t('lang.select')}
        title={t('lang.select')}
      >
        🌐
      </button>
      <div
        className={`lang-popover${open ? ' open' : ''}`}
        role="menu"
        aria-label={t('lang.menuTitle')}
      >
        {locales.map((loc) => (
          <button
            key={loc.code}
            type="button"
            role="menuitemradio"
            aria-checked={lang === loc.code}
            className={`lang-popover-item${lang === loc.code ? ' active' : ''}`}
            onClick={() => pick(loc.code)}
          >
            {loc.name}
          </button>
        ))}
      </div>
    </div>
  )
}