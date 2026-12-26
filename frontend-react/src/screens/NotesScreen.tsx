// NotesScreen — вид «Заметки» (фича «Заметки», 25.12.2026; WYSIWYG — 25.12.2026):
// per-tree заметки текущего дерева. С 25.12.2026 — rich-text: редактор на
// contenteditable + панель форматирования (жирный/курсив/подчёркнутый/зачёркнутый,
// маркированный/нумерованный списки, заголовки H1–H3, ссылка, цитата); заметки
// хранятся HTML-строкой.
//
// Бэкенд: GET/PUT /api/trees/{tree_id}/notes (хранение — колонка trees.notes;
// контракт docs/API_CONTRACT.md, раздел «Заметки дерева»). Сервер хранит
// непрозрачную строку (теперь — HTML); политика доверия контента — на клиенте:
// санитайзер-allowlist (src/notesHtml.ts) на загрузке (legacy-миграция обычного
// текста), на вставке/drop из буфера и защитно на сохранении.
//
// Загрузка — при смене treeId (переключение дерева → автообновление; cancelled-
// guard: быстрый переключатель не перетирает заметки нового дерева старыми).
// Сохранение — кнопка «Сохранить» и debounce (AUTOSAVE_DEBOUNCE_MS после
// последнего нажатия клавиши, «live-save» по образцу PersonFeed): если текст не
// изменился с последнего успешно сохранённого — запрос не уходит. Переключение
// дерева с несохранённым текстом — flush-запись в СТАРОЕ дерево (fire-and-
// forget; ошибка → toast), затем загрузка заметок нового дерева.
//
// Редактор — неконтролируемый contenteditable: DOM — источник истины во время
// печатания; refs (textRef/savedRef/dirty) хранят HTML-строки для save/debounce-
// логики. dangerouslySetInnerHTML привязан ТОЛЬКО к loadedHtml (меняется при
// загрузке/переключении дерева, НЕ при нажатиях клавиш) — React не перетирает
// пользовательский контент во время печатания.

import { useCallback, useEffect, useRef, useState, type ClipboardEvent, type DragEvent } from 'react'
import { getTreeNotes, putTreeNotes } from '../api/notes.ts'
import { errMessage, showToast } from '../components/Toasts'
import { useLang, type MessageKey } from '../i18n'
import { isSafeHref, notesHtmlFromStored, sanitizeNotesHtml, textToHtml } from '../notesHtml.ts'

/** Debounce автосохранения после последнего нажатия клавиши (мс). */
const AUTOSAVE_DEBOUNCE_MS = 800

/** Инлайн-кнопки панели форматирования (глиф Ж/К/Ч/S — формат виден на самой кнопке). */
const INLINE_BUTTONS: ReadonlyArray<{ cmd: string; key: MessageKey; glyph: string; cls: string }> = [
  { cmd: 'bold', key: 'notes.bold', glyph: 'Ж', cls: 'fmt-bold' },
  { cmd: 'italic', key: 'notes.italic', glyph: 'К', cls: 'fmt-italic' },
  { cmd: 'underline', key: 'notes.underline', glyph: 'Ч', cls: 'fmt-underline' },
  { cmd: 'strikeThrough', key: 'notes.strike', glyph: 'S', cls: 'fmt-strike' },
]

/** Команды для отслеживания активных состояний (selectionchange → queryCommandState). */
const STATE_COMMANDS: ReadonlyArray<string> = [
  'bold', 'italic', 'underline', 'strikeThrough', 'insertUnorderedList', 'insertOrderedList',
]

type LoadState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready' }

export default function NotesScreen({
  treeId,
  refreshKey = 0,
}: {
  treeId: string
  /** Ключ автообновления (App, 26.12.2026): смена при той же treeId
   * перечитывает заметки — но только чистый редактор (см. guard ниже;
   * пропущенный refresh догоняется, когда редактор стал чистым — M2). */
  refreshKey?: number
}) {
  const { t } = useLang()
  const [load, setLoad] = useState<LoadState>({ status: 'loading' })
  // HTML-заметки и refs для save/debounce-логики: textRef — текущий HTML
  // (колбэк debounce не захватывает устаревшее состояние), savedRef — последний
  // сохранённый (или загруженный) HTML (dirty-check), prevTreeIdRef — предыдущее
  // дерево (flush несохранённого при переключении). DOM редактора — источник
  // истины во время печатания (неконтролируемый contenteditable).
  const textRef = useRef('')
  const savedRef = useRef('')
  const prevTreeIdRef = useRef<string | null>(null)
  const editorRef = useRef<HTMLDivElement | null>(null)
  // loadedHtml — HTML для редактора при загрузке/смене дерева (dangerouslySetInnerHTML).
  // Не меняется при нажатиях клавиш — React не перетирает пользовательский контент.
  const [loadedHtml, setLoadedHtml] = useState('')
  const [saving, setSaving] = useState(false)
  const savingRef = useRef(false)
  const [savedAt, setSavedAt] = useState<number | null>(null)
  const [dirty, setDirty] = useState(false)
  const dirtyRef = useRef(false)
  const timerRef = useRef<number | null>(null)
  // Догоняющий refresh (M2, ревью 26.12.2026): внешнее изменение при
  // dirty-редакторе пропускается guard'ом загрузочного эффекта, но НЕ
  // теряется — pendingRefreshRef хранит «пропущенный» refresh; когда
  // редактор стал чистым (успешный save/debounce flush), эффект ниже
  // bump'ает reloadTick — загрузочный эффект перечитывает заметки.
  const pendingRefreshRef = useRef(false)
  const [reloadTick, setReloadTick] = useState(0)
  // Панель форматирования: активные состояния кнопок + текущий блок (заголовок/цитата).
  const [activeCmds, setActiveCmds] = useState<Record<string, boolean>>({})
  const [blockTag, setBlockTag] = useState('')
  // Промпт ссылки: input появляется в панели; выделение в момент открытия —
  // в savedRangeRef (фокус input схлопывает выделение в редактору).
  const [linkOpen, setLinkOpen] = useState(false)
  const [linkUrl, setLinkUrl] = useState('')
  const savedRangeRef = useRef<Range | null>(null)

  // Дерево без tree_id (не должно случаться: App грузит дерево) — показываем
  // notes.noTree вместо запросов на /api/trees//notes.
  const hasId = treeId !== ''

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  /** Сохранить текущий HTML в текущее дерево; без запроса, если текст не менялся. */
  const save = useCallback(async () => {
    if (!hasId || savingRef.current) return
    // Санитизация перед записью — защитный слой (вставка/загрузка уже
    // санитизированы; здесь ловим браузерную разметку). Если санитайзер что-то
    // изменил — синхронизируем редактор с санитизированной версией (ref и DOM).
    let current = sanitizeNotesHtml(textRef.current)
    if (current !== textRef.current) {
      textRef.current = current
      if (editorRef.current) editorRef.current.innerHTML = current
    }
    if (current === savedRef.current) return
    savingRef.current = true
    setSaving(true)
    try {
      const accepted = await putTreeNotes(treeId, current)
      savedRef.current = accepted
      setSavedAt(Date.now())
      setDirty(false)
      dirtyRef.current = false
    } catch (err) {
      // Сеть/бэкенд: текст остаётся в редакторе (dirty=true) — кнопка «Сохранить»
      // для ретрая активна.
      showToast(errMessage(err), 'error')
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }, [treeId, hasId])

  // Загрузка заметок при смене treeId. Порядок: (1) отменяем отложенный debounce —
  // таймер СТАРОГО дерева не должен записать в НОВОЕ; (2) если в старом дереве
  // были несохранённые правки — flush-запись туда (fire-and-forget; ошибка →
  // toast; санитизация — защитный слой); (3) грузим заметки нового дерева.
  // cancelled — seq-guard.
  useEffect(() => {
    // Автообновление по ревизии (refreshKey сменился, treeId тот же —
    // 26.12.2026): НЕ затираем несохранённые локальные правки — перечитываем
    // только чистый редактор. Пропущенный refresh НЕ теряем (M2, ревью
    // 26.12.2026): pending-флаг — догоняем перечитывание, когда редактор
    // станет чистым (reloadTick). Смена дерева (prev !== treeId) — обычная
    // перезагрузка (flush несохранённого выполняется ниже).
    if (prevTreeIdRef.current === treeId && dirtyRef.current) {
      pendingRefreshRef.current = true
      return
    }
    // Редактор чист (или смена дерева): догонять нечего — сбрасываем флаг
    // (иначе pending старого дерева сработал бы на чужом дереве).
    pendingRefreshRef.current = false
    clearTimer()
    const prev = prevTreeIdRef.current
    prevTreeIdRef.current = treeId
    if (prev !== null && prev !== treeId && dirtyRef.current) {
      void putTreeNotes(prev, sanitizeNotesHtml(textRef.current)).catch((err) => {
        showToast(errMessage(err), 'error')
      })
    }
    if (!hasId) {
      setLoad({ status: 'error', message: '' })
      return
    }
    let cancelled = false
    setLoad({ status: 'loading' })
    setSavedAt(null)
    setDirty(false)
    dirtyRef.current = false
    setLinkOpen(false)
    setLinkUrl('')
    setActiveCmds({})
    setBlockTag('')
    getTreeNotes(treeId)
      .then((notes) => {
        if (cancelled) return
        // Legacy-миграция + санитизация: обычный текст → HTML (эскейп + \n → <br>),
        // HTML → allowlist-санитайзер (notesHtml.ts).
        const html = notesHtmlFromStored(notes)
        savedRef.current = html
        textRef.current = html
        setLoadedHtml(html)
        setLoad({ status: 'ready' })
      })
      .catch((err) => {
        if (cancelled) return
        setLoad({ status: 'error', message: errMessage(err) })
      })
    return () => {
      cancelled = true
    }
  }, [treeId, hasId, clearTimer, refreshKey, reloadTick])

  // Догоняющий refresh (M2, ревью 26.12.2026): внешний refresh был пропущен
  // guard'ом (dirty-редактор), но редактор стал чистым (успешный save /
  // debounce flush) — bump reloadTick: загрузочный эффект перечитает
  // заметки (здесь dirtyRef уже false — guard не сработает).
  useEffect(() => {
    if (!dirty && pendingRefreshRef.current) {
      pendingRefreshRef.current = false
      setReloadTick((tick) => tick + 1)
    }
  }, [dirty])

  // Размонтирование (уход с вида) — гасим отложенный debounce.
  useEffect(() => clearTimer, [clearTimer])

  /** Обновление редактора: HTML в refs + dirty-check + debounce автосохранения. */
  const handleChange = useCallback(
    (value: string) => {
      textRef.current = value
      const isDirty = value !== savedRef.current
      setDirty(isDirty)
      dirtyRef.current = isDirty
      // Debounce: таймер сбрасывается каждым нажатием; через AUTOSAVE_DEBOUNCE_MS
      // покоя — автосохранение (кнопка остаётся для ретрая после ошибки).
      clearTimer()
      timerRef.current = window.setTimeout(() => {
        timerRef.current = null
        void save()
      }, AUTOSAVE_DEBOUNCE_MS)
    },
    [clearTimer, save],
  )

  /** input в contenteditable: нормализуем браузерный <br>-остаток после полного
   * удаления (иначе placeholder через :empty не покажется). */
  const handleInput = useCallback(() => {
    const el = editorRef.current
    if (!el) return
    let html = el.innerHTML
    if (html === '<br>' || html === '<div><br></div>') {
      html = ''
      el.innerHTML = ''
    }
    handleChange(html)
  }, [handleChange])

  /** Обновляет активные состояния кнопок панели в точке курсора/выделения. */
  const refreshCommandStates = useCallback(() => {
    const el = editorRef.current
    if (!el) return
    const sel = window.getSelection()
    if (!sel || sel.rangeCount === 0 || !el.contains(sel.anchorNode)) return
    const next: Record<string, boolean> = {}
    for (const cmd of STATE_COMMANDS) {
      try {
        next[cmd] = document.queryCommandState(cmd)
      } catch {
        next[cmd] = false
      }
    }
    setActiveCmds(next)
    let block = ''
    try {
      block = String(document.queryCommandValue('formatBlock') ?? '').toLowerCase()
    } catch {
      block = ''
    }
    setBlockTag(block)
  }, [])

  // selectionchange — панель отражает форматирование в точке курсора (печатание,
  // стрелки, мышь; guard по editorRef — клики вне редактора панель не трогают).
  useEffect(() => {
    const onChange = () => refreshCommandStates()
    document.addEventListener('selectionchange', onChange)
    return () => document.removeEventListener('selectionchange', onChange)
  }, [refreshCommandStates])

  /** Применяет команду форматирования (execCommand — деприкейтед, но стандарт
   * для класса WYSIWYG-редакторов; focus сохраняет выделение в редакторе). */
  const execFormat = useCallback(
    (command: string, value?: string) => {
      const el = editorRef.current
      if (!el) return
      el.focus()
      document.execCommand(command, false, value)
      refreshCommandStates()
    },
    [refreshCommandStates],
  )

  /** Сохраняет текущий выделение редактора (для команд, уводящих фокус: select/ссылка). */
  const saveSelection = useCallback(() => {
    const sel = window.getSelection()
    const el = editorRef.current
    savedRangeRef.current =
      el && sel && sel.rangeCount > 0 && el.contains(sel.anchorNode)
        ? sel.getRangeAt(0).cloneRange()
        : null
  }, [])

  /** Цитата: toggle blockquote ↔ обычный параграф. */
  const toggleQuote = useCallback(() => {
    execFormat('formatBlock', blockTag === 'blockquote' ? '<p>' : '<blockquote>')
  }, [execFormat, blockTag])

  const openLinkPrompt = useCallback(() => {
    // Выделение — в savedRangeRef до того, как input украдёт фокус.
    saveSelection()
    setLinkUrl('')
    setLinkOpen(true)
  }, [saveSelection])

  const closeLinkPrompt = useCallback(() => {
    setLinkOpen(false)
    setLinkUrl('')
    savedRangeRef.current = null
  }, [])

  /** Применяет ссылку: пустой URL — unlink в точке курсора; небезопасный
   * (javascript:/data:/…) — отклоняем (политика = санитайзеру). */
  const applyLink = useCallback(() => {
    const url = linkUrl.trim()
    const range = savedRangeRef.current
    savedRangeRef.current = null
    setLinkOpen(false)
    setLinkUrl('')
    const el = editorRef.current
    if (!el) return
    el.focus()
    if (range) {
      const sel = window.getSelection()
      sel?.removeAllRanges()
      sel?.addRange(range)
    }
    if (url === '') {
      document.execCommand('unlink')
    } else if (!isSafeHref(url)) {
      showToast(t('notes.linkUnsafe'), 'error')
      return
    } else {
      document.execCommand('createLink', false, url)
    }
    refreshCommandStates()
  }, [linkUrl, refreshCommandStates, t])

  /** Вставка из буфера/drop: HTML — через санитайзер; голый текст — экранированный
   * (переносы → <br>); разметка из буфера в заметки не попадает. */
  const insertClipboard = useCallback((html: string, plain: string) => {
    const el = editorRef.current
    if (!el) return
    el.focus()
    if (html !== '') {
      document.execCommand('insertHTML', false, sanitizeNotesHtml(html))
    } else if (plain !== '') {
      document.execCommand('insertHTML', false, textToHtml(plain))
    }
  }, [])

  const handlePaste = useCallback(
    (e: ClipboardEvent<HTMLDivElement>) => {
      e.preventDefault()
      insertClipboard(e.clipboardData.getData('text/html'), e.clipboardData.getData('text/plain'))
    },
    [insertClipboard],
  )

  const handleDrop = useCallback(
    (e: DragEvent<HTMLDivElement>) => {
      e.preventDefault()
      insertClipboard(e.dataTransfer.getData('text/html'), e.dataTransfer.getData('text/plain'))
    },
    [insertClipboard],
  )

  // Блок для select: если курсор в заголовке/цитате — показываем соответствующий
  // вариант (для blockquote — disabled-вариант, чтобы select не врал о текущем блоке).
  const blockSelectValue =
    blockTag === 'blockquote' || blockTag === 'h1' || blockTag === 'h2' || blockTag === 'h3'
      ? blockTag
      : 'p'

  if (!hasId) {
    return (
      <div className="notes-screen">
        <p className="notes-error">{t('notes.noTree')}</p>
      </div>
    )
  }
  if (load.status === 'loading') {
    return <div className="app-status">{t('notes.loading')}</div>
  }
  if (load.status === 'error') {
    return (
      <div className="notes-screen">
        <p className="notes-error">{load.message}</p>
      </div>
    )
  }

  return (
    <div className="notes-screen">
      <div className="notes-toolbar">
        <h1 className="notes-title">{t('notes.title')}</h1>
        <span className="notes-status" role="status">
          {saving
            ? t('notes.saving')
            : dirty
              ? t('notes.unsaved')
              : savedAt !== null
                ? t('notes.saved')
                : ''}
        </span>
        <button
          type="button"
          className="btn btn-black btn-sm"
          onClick={() => void save()}
          disabled={saving || !dirty}
        >
          {t('notes.save')}
        </button>
      </div>
      {/* Панель форматирования (WYSIWYG): mousedown с preventDefault — выделение
          и фокус сохраняются в редакторе, команда применяется в точке курсора. */}
      <div className="notes-format" role="toolbar" aria-label={t('notes.format')}>
        {INLINE_BUTTONS.map((b) => (
          <button
            key={b.cmd}
            type="button"
            className={'notes-fmt-btn' + (activeCmds[b.cmd] ? ' is-active' : '')}
            title={t(b.key)}
            aria-label={t(b.key)}
            aria-pressed={activeCmds[b.cmd] === true}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => execFormat(b.cmd)}
          >
            <span className={b.cls} aria-hidden="true">
              {b.glyph}
            </span>
          </button>
        ))}
        <span className="notes-fmt-sep" aria-hidden="true" />
        <button
          type="button"
          className={'notes-fmt-btn' + (activeCmds.insertUnorderedList ? ' is-active' : '')}
          title={t('notes.ul')}
          aria-label={t('notes.ul')}
          aria-pressed={activeCmds.insertUnorderedList === true}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => execFormat('insertUnorderedList')}
        >
          <span aria-hidden="true">•≡</span>
        </button>
        <button
          type="button"
          className={'notes-fmt-btn' + (activeCmds.insertOrderedList ? ' is-active' : '')}
          title={t('notes.ol')}
          aria-label={t('notes.ol')}
          aria-pressed={activeCmds.insertOrderedList === true}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => execFormat('insertOrderedList')}
        >
          <span aria-hidden="true">1≡</span>
        </button>
        <span className="notes-fmt-sep" aria-hidden="true" />
        {/* Уровень заголовка: select (formatBlock). mousedown БЕЗ preventDefault —
            иначе не откроется выпадающий список; выделение сохраняем в
            savedRangeRef и восстанавливаем перед командой. */}
        <select
          className="notes-block-select"
          value={blockSelectValue}
          aria-label={t('notes.heading')}
          title={t('notes.heading')}
          onMouseDown={saveSelection}
          onChange={(e) => {
            const range = savedRangeRef.current
            savedRangeRef.current = null
            if (range) {
              const sel = window.getSelection()
              sel?.removeAllRanges()
              sel?.addRange(range)
            }
            execFormat('formatBlock', '<' + e.target.value + '>')
          }}
        >
          {blockTag === 'blockquote' && (
            <option value="blockquote" disabled>
              {t('notes.quote')}
            </option>
          )}
          <option value="p">{t('notes.blockText')}</option>
          <option value="h1">{t('notes.blockH1')}</option>
          <option value="h2">{t('notes.blockH2')}</option>
          <option value="h3">{t('notes.blockH3')}</option>
        </select>
        <button
          type="button"
          className={'notes-fmt-btn' + (blockTag === 'blockquote' ? ' is-active' : '')}
          title={t('notes.quote')}
          aria-label={t('notes.quote')}
          aria-pressed={blockTag === 'blockquote'}
          onMouseDown={(e) => e.preventDefault()}
          onClick={toggleQuote}
        >
          <span aria-hidden="true">❝</span>
        </button>
        <button
          type="button"
          className="notes-fmt-btn"
          title={t('notes.link')}
          aria-label={t('notes.link')}
          onMouseDown={(e) => e.preventDefault()}
          onClick={openLinkPrompt}
        >
          <span aria-hidden="true">🔗</span>
        </button>
        {linkOpen && (
          <span className="notes-link-prompt">
            <input
              type="text"
              value={linkUrl}
              placeholder={t('notes.linkUrl')}
              aria-label={t('notes.linkUrl')}
              autoFocus
              onChange={(e) => setLinkUrl(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault()
                  applyLink()
                } else if (e.key === 'Escape') {
                  e.preventDefault()
                  closeLinkPrompt()
                }
              }}
            />
            <button type="button" className="btn btn-black btn-sm" onClick={applyLink}>
              {t('notes.linkApply')}
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={closeLinkPrompt}>
              {t('common.cancel')}
            </button>
          </span>
        )}
      </div>
      {/* Редактор — contenteditable (неконтролируемый): HTML ставится через
          dangerouslySetInnerHTML только при загрузке/смене дерева; во время
          печатания источник истины — DOM (handleInput → refs → debounce).
          box-sizing — в CSS (.notes-editor): рамка влезает при любом размере окна. */}
      <div
        ref={editorRef}
        className="notes-editor"
        contentEditable
        suppressContentEditableWarning
        role="textbox"
        aria-multiline="true"
        aria-label={t('notes.title')}
        data-placeholder={t('notes.placeholder')}
        spellCheck={false}
        onInput={handleInput}
        onPaste={handlePaste}
        onDrop={handleDrop}
        onDragOver={(e) => e.preventDefault()}
        dangerouslySetInnerHTML={{ __html: loadedHtml }}
      />
    </div>
  )
}
