// SettingsDrawer — правый drawer настроек интерфейса (дельта 20.12.2026).
//
// Секции: Внешний вид (тема/шрифт/размеры/текстура), Язык (сегмент из
// реестра локалей — самоназвание из ресурса, не хардкод), Интеграция
// (тумблер MCP + пояснение), О проекте. Контролы в палитре проекта
// (amber-акцент): сегменты, слайдеры, switch — стили .settings-* в app.css.
//
// Значения применяются на лету: слайдеры ведут локальный state (мгновенный
// отклик) и дебаунс-патчат onPatch (App.tsx: optimistic setState + PATCH +
// откат с toast при ошибке). Тема/шрифт/язык/MCP — дискретные, патчатся
// сразу. Закрытие: Esc, клик по фону (backdrop в App.tsx), крестик;
// на <768px — full-screen sheet (app.css @media max-width:767px).
//
// FONT_STACKS — единственное место определения стеков шрифтов; App.tsx
// использует их же в applySettings (CSS-переменная --font-ui), чтобы
// дефолт app.css и применение настройки не разъезжались.

import { useEffect, useRef, useState } from 'react'
import type { UiFontFamily, UiSettings } from '../api/types'
import { useLang, type Lang } from '../i18n'

/** Стек --font-ui по ключу font_family (sans = дефолтный стек app.css). */
export const FONT_STACKS: Record<UiFontFamily, string> = {
  sans: "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
  serif: "Georgia, 'Times New Roman', serif",
  round: "'Trebuchet MS', 'Segoe UI', Verdana, sans-serif",
}

/** Секция-карточка: small-caps заголовок + контролы столбиком. */
function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="settings-section">
      <h3 className="settings-section-title">{title}</h3>
      {children}
    </section>
  )
}

interface SettingsDrawerProps {
  open: boolean
  settings: UiSettings
  /** Оптимистичный патч настроек (App.patchSettings: PATCH + откат + toast). */
  onPatch: (patch: Partial<UiSettings>) => void
  onClose: () => void
}

export default function SettingsDrawer({ open, settings, onPatch, onClose }: SettingsDrawerProps) {
  const { lang, setLang, t, locales } = useLang()

  // ---------- Слайдеры: локальный state + дебаунс-патч ----------
  // Локальный state даёт мгновенный отклик перетаскивания; PATCH уходит
  // дебаунсом (500ms после последнего движения), чтобы не шлить десятки
  // запросов за один жест. Синхронизация с settings: внешний эффект
  // (переключение из топбара, откат при ошибке) возвращает значения к
  // серверным — эффект ниже перетирает локальные при изменении props.
  const [local, setLocal] = useState(() => ({
    font_size: settings.font_size,
    circle_size: settings.circle_size,
    texture: Math.round(settings.texture_opacity * 100),
  }))
  useEffect(() => {
    setLocal({
      font_size: settings.font_size,
      circle_size: settings.circle_size,
      texture: Math.round(settings.texture_opacity * 100),
    })
  }, [settings.font_size, settings.circle_size, settings.texture_opacity])

  const patchTimer = useRef<number | null>(null)
  useEffect(() => () => {
    if (patchTimer.current !== null) window.clearTimeout(patchTimer.current)
  }, [])

  /** Движение слайдера: локальный state + отложенный PATCH одного ключа. */
  function slide(
    key: 'font_size' | 'circle_size' | 'texture_opacity',
    value: number,
    localKey: 'font_size' | 'circle_size' | 'texture',
  ) {
    setLocal((s) => ({ ...s, [localKey]: value }))
    if (patchTimer.current !== null) window.clearTimeout(patchTimer.current)
    const patch: Partial<UiSettings> =
      key === 'texture_opacity' ? { texture_opacity: value / 100 } : { [key]: value }
    patchTimer.current = window.setTimeout(() => onPatch(patch), 500)
  }

  // Esc — закрытие (по образцу PersonDrawer; фон/крестик — в App/header).
  useEffect(() => {
    if (!open) return
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, onClose])

  return (
    <aside
      className={`settings-drawer${open ? ' open' : ''}`}
      role="dialog"
      aria-modal="true"
      aria-label={t('settings.title')}
      aria-hidden={!open}
    >
      <div className="settings-head">
        <h2 className="settings-title">{t('settings.title')}</h2>
        <button
          type="button"
          className="icon-btn"
          onClick={onClose}
          aria-label={t('common.close')}
          title={t('common.close')}
        >
          ×
        </button>
      </div>

      <div className="settings-body">
        <Section title={t('settings.appearance')}>
          {/* Тема: сегмент ☾ Ночь / ☀ День — синхрон с топбар-тогглом
              (один стор: settings.theme → onPatch → App). */}
          <div className="settings-row">
            <span className="settings-label">{t('settings.theme')}</span>
            <div className="settings-seg" role="group" aria-label={t('settings.theme')}>
              <button
                type="button"
                className={`settings-seg-btn${settings.theme === 'dark' ? ' active' : ''}`}
                aria-pressed={settings.theme === 'dark'}
                onClick={() => onPatch({ theme: 'dark' })}
              >
                {t('settings.themeNight')}
              </button>
              <button
                type="button"
                className={`settings-seg-btn${settings.theme === 'light' ? ' active' : ''}`}
                aria-pressed={settings.theme === 'light'}
                onClick={() => onPatch({ theme: 'light' })}
              >
                {t('settings.themeDay')}
              </button>
            </div>
          </div>

          {/* Шрифт: сегмент sans/serif/round с превью «Аа Бб» каждым стеком. */}
          <div className="settings-row">
            <span className="settings-label">{t('settings.font')}</span>
            <div className="settings-seg settings-seg--full" role="group" aria-label={t('settings.font')}>
              {(Object.keys(FONT_STACKS) as UiFontFamily[]).map((f) => (
                <button
                  key={f}
                  type="button"
                  className={`settings-seg-btn${settings.font_family === f ? ' active' : ''}`}
                  aria-pressed={settings.font_family === f}
                  onClick={() => onPatch({ font_family: f })}
                >
                  <span className="settings-seg-preview" style={{ fontFamily: FONT_STACKS[f] }}>
                    Аа Бб
                  </span>
                </button>
              ))}
            </div>
          </div>

          {/* Размер шрифта: слайдер 12–20px (значение в подписи). */}
          <div className="settings-row">
            <div className="settings-row-head">
              <span className="settings-label">{t('settings.fontSize')}</span>
              <span className="settings-value">{local.font_size} px</span>
            </div>
            <input
              type="range"
              className="settings-range"
              min={12}
              max={20}
              step={1}
              value={local.font_size}
              aria-label={t('settings.fontSize')}
              onChange={(e) => slide('font_size', Number(e.target.value), 'font_size')}
            />
          </div>

          {/* Размер круга: слайдер 80–200px. */}
          <div className="settings-row">
            <div className="settings-row-head">
              <span className="settings-label">{t('settings.circleSize')}</span>
              <span className="settings-value">{local.circle_size} px</span>
            </div>
            <input
              type="range"
              className="settings-range"
              min={80}
              max={200}
              step={2}
              value={local.circle_size}
              aria-label={t('settings.circleSize')}
              onChange={(e) => slide('circle_size', Number(e.target.value), 'circle_size')}
            />
          </div>

          {/* Текстура фона: слайдер 0–100%. */}
          <div className="settings-row">
            <div className="settings-row-head">
              <span className="settings-label">{t('settings.texture')}</span>
              <span className="settings-value">{local.texture}%</span>
            </div>
            <input
              type="range"
              className="settings-range"
              min={0}
              max={100}
              step={1}
              value={local.texture}
              aria-label={t('settings.texture')}
              onChange={(e) => slide('texture_opacity', Number(e.target.value), 'texture')}
            />
          </div>
        </Section>

        <Section title={t('settings.language')}>
          {/* Сегмент языка из реестра локалей (тот же стор, что у глобуса):
              самоназвание — ключ __name ресурса локали; добавление языка
              сюда не требует правок. */}
          <div className="settings-seg settings-seg--full" role="group" aria-label={t('settings.language')}>
            {locales.map((loc) => (
              <button
                key={loc.code}
                type="button"
                className={`settings-seg-btn${lang === loc.code ? ' active' : ''}`}
                aria-pressed={lang === loc.code}
                onClick={() => setLang(loc.code as Lang)}
              >
                {loc.name}
              </button>
            ))}
          </div>
        </Section>

        <Section title={t('settings.integration')}>
          <div className="settings-row settings-row-inline">
            <span className="settings-label">{t('settings.mcp')}</span>
            <span className="settings-switch">
              <input
                type="checkbox"
                checked={settings.mcp_enabled}
                aria-label={t('settings.mcp')}
                onChange={(e) => onPatch({ mcp_enabled: e.target.checked })}
              />
              <span className="settings-switch-track" aria-hidden="true" />
            </span>
          </div>
          <p className="settings-hint">{t('settings.mcpHint')}</p>
        </Section>

        <Section title={t('settings.about')}>
          <div>
            <p className="settings-about-name">{t('settings.appName')}</p>
            <p className="settings-about-tagline">{t('settings.tagline')}</p>
          </div>
          <p className="settings-hint">{t('settings.openSource')}</p>
        </Section>
      </div>
    </aside>
  )
}