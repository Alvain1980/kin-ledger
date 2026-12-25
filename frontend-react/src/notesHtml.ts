// notesHtml.ts — HTML заметок: санитизация и legacy-миграция (WYSIWYG-фича, 25.12.2026).
//
// Заметки хранятся HTML-строкой (колонка trees.notes; GET/PUT /api/trees/{id}/notes).
// Сервер хранит непрозрачную строку; вся политика доверия — на клиенте:
//   (a) загрузка — legacy-миграция (обычный текст → HTML) + санитизация сохранённого HTML;
//   (b) вставка из буфера/drop — санитизация содержимого;
//   (c) сохранение — защитная санитизация контента редактора.
//
// Санитайзер — ручной HTML-токенизатор (НЕ регулярные замены): разбирает теги и атрибуты,
// перестраивает вывод по allowlist (ALLOWED_TAGS/ALLOWED_ATTRS), всё остальное отбрасывает.
// Уровень — «примитивный» (не DOMPurify), но тривиально не обходится: вложенные трюки
// (<scr<script>ipt>), контрабанда сущностей (jav&#x09;ascript:), управляющие символы в URL
// (java\tscript:) и регистр (JaVaScRiPt:) нейтрализованы; script/style/iframe/object/embed/img
// и on*-обработчики вырезаются; текстовое содержимое неизвестных тегов сохраняется (unwrap).
//
// Текст уходит в вывод как есть: вход — сериализованный HTML (как innerHTML), где текст
// уже экранирован браузером; повторное экранирование задвоило бы сущности при цикле
// сохранение→загрузка. Буквальные '<' в тексте всегда за не-буквой (иначе это был бы тег) —
// браузер перепарсит их как текст, вывод безопасен.
//
// Самодостаточный модуль: без импортов — импортируем из node --test (Node ≥23.6, type
// stripping; синтаксис — только erasable: типы/интерфейсы, без enum). Тесты —
// tests/notesHtml_test.mjs.

/** Теги, разрешённые в заметках (allowlist). Теги вне списка отбрасываются, их текст сохраняется. */
const ALLOWED_TAGS: ReadonlySet<string> = new Set([
  'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'del',
  'ul', 'ol', 'li',
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
  'blockquote', 'p', 'div', 'br', 'a',
])

/** Void-теги — без закрывающего (в вывод идут как <br>). */
const VOID_TAGS: ReadonlySet<string> = new Set(['br'])

/** Теги с полным вырезанием содержимого (script/style): контент отбрасывается до закрывающего. */
const DROP_CONTENT_TAGS: ReadonlySet<string> = new Set(['script', 'style'])

/** Разрешённые атрибуты по тегам: всё остальное (on*, class, style, target, …) вырезается. */
const ALLOWED_ATTRS: Readonly<Record<string, ReadonlySet<string>>> = {
  a: new Set(['href', 'title']),
}

/** Схемы URL, разрешённые в href (всё прочее — javascript:, data:, vbscript:, file: — отбрасывается). */
const SAFE_SCHEMES: ReadonlySet<string> = new Set(['http', 'https', 'mailto'])

/** Именованные сущности, декодируемые перед проверкой href (защита от entity-контрабанды). */
const NAMED_ENTITIES: Readonly<Record<string, string>> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: '\u00a0',
}

/** Эвристика «похоже на HTML»: тег <name...> / </name> (буква после < или </).
 * Обычный текст «a < b», «5<6», «x = y > z» под маску не подходит — уходят как текст (эскейп). */
const HTML_LIKE_RE = /<\/?[a-zA-Z][a-zA-Z0-9]*(?:\s[^<>]*)?\/?>/

/** Экранирование для вывода в текст/атрибуты (& < > "). */
export function escapeHtml(text: string): string {
  return text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

/** Декодирует именованные и числовые сущности (&#106;, &#x6a;, &amp;, …). Неизвестные — остаются как есть. */
function decodeEntities(value: string): string {
  return value.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (whole: string, body: string) => {
    const b = body.toLowerCase()
    if (b.startsWith('#x')) {
      const code = Number.parseInt(body.slice(2), 16)
      return Number.isFinite(code) && code >= 0 && code <= 0x10ffff
        ? String.fromCodePoint(code)
        : whole
    }
    if (b.startsWith('#')) {
      const code = Number.parseInt(body.slice(1), 10)
      return Number.isFinite(code) && code >= 0 && code <= 0x10ffff
        ? String.fromCodePoint(code)
        : whole
    }
    const named = NAMED_ENTITIES[b]
    return named !== undefined ? named : whole
  })
}

/** Нормализует href для проверки: декодирует сущности, срезает управляющие/пробельные символы
 * (C0-управление, пробел по краям, tab/newline — как URL-парсер браузера).
 * Возвращает нормализованное значение (его и пишем в вывод) либо null — unsafe. */
function normalizeHref(href: string): string | null {
  let v = decodeEntities(href)
  v = v.replace(/^[\u0000-\u0020\u007f]+/, '').replace(/[\u0000-\u0020\u007f]+$/, '')
  v = v.replace(/[\u0009\u000a\u000d]/g, '')
  if (v === '') return ''
  const colon = v.indexOf(':')
  if (colon === -1) return v // двоеточия нет — относительный URL (безопасен)
  // Двоеточие после / ? # — это двоеточие в пути, не отделитель схемы.
  for (let i = 0; i < colon; i += 1) {
    const ch = v[i]
    if (ch === '/' || ch === '?' || ch === '#') return v
  }
  const scheme = v.slice(0, colon).toLowerCase()
  if (!/^[a-z][a-z0-9+.-]*$/.test(scheme)) return null // схема не из букв/цифр — подозрительно
  return SAFE_SCHEMES.has(scheme) ? v : null
}

/** Безопасен ли URL для href (панель ссылок: политика createLink = политика санитайзера). */
export function isSafeHref(href: string): boolean {
  return normalizeHref(href) !== null
}

interface OpenTag {
  name: string
  selfClosing: boolean
  attrs: Array<[string, string | null]>
  end: number
}

function isAsciiLetter(ch: string): boolean {
  return (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z')
}

function isWs(ch: string): boolean {
  return ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r' || ch === '\f' || ch === '\v'
}

/** Читает открывающий тег из src[start] ('<', далее буква). null — битый тег до конца строки
 * (вызывающий экранирует остаток как текст). */
function readOpenTag(src: string, start: number): OpenTag | null {
  let i = start + 1
  let name = ''
  while (i < src.length && /[a-zA-Z0-9]/.test(src[i])) {
    name += src[i]
    i += 1
  }
  name = name.toLowerCase()
  const attrs: Array<[string, string | null]> = []
  let selfClosing = false

  for (;;) {
    while (i < src.length && isWs(src[i])) i += 1
    if (i >= src.length) return null // EOF внутри тега — битый
    const ch = src[i]
    if (ch === '>') {
      i += 1
      break
    }
    if (ch === '/') {
      if (src[i + 1] === '>') {
        selfClosing = true
        i += 2
        break
      }
      i += 1 // одиночный '/' — пропустить
      continue
    }
    // Имя атрибута (до '=', пробела, '/', '>').
    let attrName = ''
    while (i < src.length && !isWs(src[i]) && src[i] !== '=' && src[i] !== '/' && src[i] !== '>') {
      attrName += src[i]
      i += 1
    }
    if (attrName === '') {
      i += 1 // защита от зацикливания на мусоре
      continue
    }
    attrName = attrName.toLowerCase()
    // Значение после '=' (в кавычках или без).
    let j = i
    while (j < src.length && isWs(src[j])) j += 1
    let value: string | null = null
    if (src[j] === '=') {
      j += 1
      while (j < src.length && isWs(src[j])) j += 1
      if (j >= src.length) return null
      const q = src[j]
      if (q === '"' || q === "'") {
        j += 1
        let val = ''
        while (j < src.length && src[j] !== q) {
          val += src[j]
          j += 1
        }
        if (j >= src.length) return null // незакрытая кавычка — битый тег
        i = j + 1
        value = val
      } else {
        let val = ''
        while (i < src.length && !isWs(src[i]) && src[i] !== '>') {
          val += src[i]
          i += 1
        }
        value = val
      }
    }
    attrs.push([attrName, value])
  }
  return { name, selfClosing, attrs, end: i }
}

/** Ищет конец содержимого вырезаемого тега: </name…> (имя без учёта регистра; после имени —
 * пробел/'/'/'>' либо EOF). Возвращает индекс ПОСЛЕ '>' либо -1 (закрывающего нет — отбрасываем остаток). */
function findDropEnd(src: string, from: number, name: string): number {
  const n = src.length
  for (let i = from; i < n; i += 1) {
    if (src[i] !== '<' || src[i + 1] !== '/') continue
    let j = i + 2
    let cname = ''
    while (j < n && /[a-zA-Z0-9]/.test(src[j])) {
      cname += src[j]
      j += 1
    }
    if (cname.toLowerCase() !== name) continue
    const after = src[j]
    if (after !== undefined && !isWs(after) && after !== '/' && after !== '>') continue // не end-tag
    let k = j
    while (k < n && isWs(src[k])) k += 1
    if (k < n && src[k] === '>') return k + 1
    return n // end-tag без '>' — отбросить остаток консервативно
  }
  return -1
}

/** Санитизирует HTML заметок: перестроение по allowlist. Уровень и ограничения — в шапке файла. */
export function sanitizeNotesHtml(html: string): string {
  const src = html ?? ''
  const n = src.length
  let out = ''
  const stack: string[] = []
  let i = 0

  while (i < n) {
    const lt = src.indexOf('<', i)
    if (lt === -1) {
      out += src.slice(i) // текст — как есть (вход сериализован, текст уже экранирован)
      break
    }
    if (lt > i) out += src.slice(i, lt)
    const next = src[lt + 1]
    if (next === undefined) {
      out += '<' // '<' в самом конце — литерал
      i = lt + 1
      continue
    }
    if (next === '!') {
      // Комментарий или doctype — отбрасываем целиком.
      if (src.startsWith('<!--', lt)) {
        const end = src.indexOf('-->', lt + 4)
        i = end === -1 ? n : end + 3
      } else {
        const end = src.indexOf('>', lt)
        i = end === -1 ? n : end + 1
      }
      continue
    }
    if (next === '?') {
      // Processing instruction — отбрасываем.
      const end = src.indexOf('>', lt)
      i = end === -1 ? n : end + 1
      continue
    }
    if (next === '/') {
      // Закрывающий тег </name>: валидный — закрываем до него; мусор — скип до '>'.
      let j = lt + 2
      let cname = ''
      while (j < n && /[a-zA-Z0-9]/.test(src[j])) {
        cname += src[j]
        j += 1
      }
      let k = j
      while (k < n && isWs(src[k])) k += 1
      if (cname !== '' && k < n && src[k] === '>') {
        i = k + 1
        const name = cname.toLowerCase()
        if (ALLOWED_TAGS.has(name) && !VOID_TAGS.has(name)) {
          // Закрываем незакрытые вложенные до этого тега включительно;
          // затерянный </b> (открывающего нет) — игнорируем.
          let idx = -1
          for (let s = stack.length - 1; s >= 0; s -= 1) {
            if (stack[s] === name) {
              idx = s
              break
            }
          }
          if (idx !== -1) {
            while (stack.length > idx) {
              out += '</' + stack.pop() + '>'
            }
          }
        }
      } else {
        const end = src.indexOf('>', lt)
        i = end === -1 ? n : end + 1
      }
      continue
    }
    if (!isAsciiLetter(next)) {
      // '<' + не-буква — литеральный текст (<3, 5<6, a < b).
      out += '<'
      i = lt + 1
      continue
    }
    const tag = readOpenTag(src, lt)
    if (tag === null) {
      // Битый тег до EOF — экранируем остаток как текст.
      out += escapeHtml(src.slice(lt))
      break
    }
    i = tag.end
    const name = tag.name
    if (DROP_CONTENT_TAGS.has(name)) {
      // script/style: содержимое до закрывающего отбрасываем; нет закрывающего — остаток.
      const end = findDropEnd(src, i, name)
      i = end === -1 ? n : end
      continue
    }
    if (!ALLOWED_TAGS.has(name)) {
      continue // unwrap: тег отбрасываем, содержимое сохраняем
    }
    if (VOID_TAGS.has(name)) {
      out += '<br>'
      continue
    }
    // Разрешённый не-void тег: фильтруем атрибуты, печатаем, кладём в стек.
    const allowedAttrs = ALLOWED_ATTRS[name]
    let attrStr = ''
    if (allowedAttrs !== undefined) {
      for (const [aname, avalue] of tag.attrs) {
        if (!allowedAttrs.has(aname) || avalue === null) continue
        if (aname === 'href') {
          const safe = normalizeHref(avalue)
          if (safe === null) continue // javascript:/data:/… — атрибут отбрасываем
          attrStr += ' href="' + escapeHtml(safe) + '"'
        } else {
          // title: декод сущностей → ре-эскейп (нормализация — идемпотентный вывод)
          attrStr += ' ' + aname + '="' + escapeHtml(decodeEntities(avalue)) + '"'
        }
      }
    }
    out += '<' + name + attrStr + '>'
    // Самозакрытие '<div/>' HTML-парсер трактует как открывающий — делаем так же.
    stack.push(name)
  }

  // Закрываем все оставшиеся открытые теги.
  while (stack.length > 0) {
    out += '</' + stack.pop() + '>'
  }
  return out
}

/** Похоже ли на HTML (эвристика legacy-миграции). */
export function looksLikeHtml(text: string): boolean {
  return HTML_LIKE_RE.test(text)
}

/** Обычный текст → HTML: экранирование + переводы строк (<br>). */
export function textToHtml(text: string): string {
  return escapeHtml(text).replace(/\r\n?|\n/g, '<br>')
}

/** Сохранённая заметка → HTML редактора (при загрузке):
 *  - пусто/пробелы → '';
 *  - похоже на HTML → санитизация (allowlist);
 *  - обычный текст (legacy) → экранирование + \n → <br>. */
export function notesHtmlFromStored(raw: string): string {
  const text = raw ?? ''
  if (text.trim() === '') return ''
  if (looksLikeHtml(text)) return sanitizeNotesHtml(text)
  return textToHtml(text)
}
