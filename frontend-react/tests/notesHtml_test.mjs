// notesHtml_test.mjs — ЮНИТ-ТЕСТЫ санитайзера и legacy-миграции (src/notesHtml.ts,
// WYSIWYG-фича «Заметки», 25.12.2026). Чистые функции — импорт напрямую из исходника
// (Node ≥23.6, type stripping; модуль самодостаточен: без импортов). Запуск:
// node --test tests/*.mjs
//
// По образцу viewPrefs_test.mjs: t() + счётчик, итог «notesHtml_test: N/N PASS»,
// exit 1 при провалах.
//
// Покрытие: allowlist-теги/атрибуты, вырезание script/style/iframe/object/embed/img,
// on*-обработчики, URL-политика (javascript:/data:/entity-контрабанда/управляющие
// символы/регистр), битая и вложенная разметка, идемпотентность, legacy-миграция
// (обычный текст → HTML), эвристика looksLikeHtml, цикл сохранение→загрузка.

import assert from 'node:assert/strict'
import {
  escapeHtml,
  isSafeHref,
  looksLikeHtml,
  notesHtmlFromStored,
  sanitizeNotesHtml,
  textToHtml,
} from '../src/notesHtml.ts'

let passed = 0
let failed = 0
function t(name, fn) {
  try {
    fn()
    passed += 1
    console.log('  ok ' + name)
  } catch (e) {
    failed += 1
    console.log('  FAIL ' + name + ': ' + e.message)
  }
}

// ---------- sanitizeNotesHtml: [вход, ожидаемый выход] ----------

const SANITIZE_CASES = [
  // Allowlist — проходит как есть.
  ['<p>текст</p>', '<p>текст</p>'],
  ['<b>ж</b><i>к</i><u>ч</u><s>з</s>', '<b>ж</b><i>к</i><u>ч</u><s>з</s>'],
  ['<strong>s</strong><em>e</em><del>d</del><strike>st</strike>', '<strong>s</strong><em>e</em><del>d</del><strike>st</strike>'],
  ['<ul><li>а</li><li>б</li></ul>', '<ul><li>а</li><li>б</li></ul>'],
  ['<ol><li>1</li></ol>', '<ol><li>1</li></ol>'],
  ['<h1>1</h1><h2>2</h2><h3>3</h3><h4>4</h4><h5>5</h5><h6>6</h6>', '<h1>1</h1><h2>2</h2><h3>3</h3><h4>4</h4><h5>5</h5><h6>6</h6>'],
  ['<blockquote>ц</blockquote>', '<blockquote>ц</blockquote>'],
  ['a<br>b', 'a<br>b'],
  ['<a href="https://x.ru" title="т">ссылка</a>', '<a href="https://x.ru" title="т">ссылка</a>'],
  ['<a href="/relative">р</a>', '<a href="/relative">р</a>'],
  ['<div>д</div>', '<div>д</div>'],
  // Исполняемое/медийное — вырезается вместе с содержимым или тегом.
  ['<script>alert(1)</script>текст', 'текст'],
  ['<script type="text/javascript">x</script>', ''],
  ['<STYLE>body{color:red}</STYLE>д', 'д'],
  ['<iframe src="x"></iframe>д', 'д'],
  ['<object data="x"></object>д', 'д'],
  ['<embed src="x">', ''],
  ['<img src="x" onerror="alert(1)">д', 'д'],
  // Атрибуты: только href/title у <a>; on*/class/style/target — вырезаны.
  ['<p onclick="alert(1)" class="x">т</p>', '<p>т</p>'],
  ['<a href="https://ok" onclick="alert(1)" target="_blank" style="color:red">т</a>', '<a href="https://ok">т</a>'],
  // URL-политика: небезопасные схемы — атрибут отбрасывается, текст остаётся.
  ['<a href="javascript:alert(1)">ж</a>', '<a>ж</a>'],
  ['<a href="jav&#x09;ascript:alert(1)">ж</a>', '<a>ж</a>'],
  ['<a href="java\tscript:alert(1)">ж</a>', '<a>ж</a>'],
  ['<a href="JaVaScRiPt:alert(1)">ж</a>', '<a>ж</a>'],
  ['<a href="data:text/html,x">ж</a>', '<a>ж</a>'],
  ['<a href="vbscript:x">ж</a>', '<a>ж</a>'],
  ['<a href="file:///c:/x">ж</a>', '<a>ж</a>'],
  // Битая/вложенная разметка: unwrap, автозакрытие, затерянные закрывающие.
  ['<b><script>alert(1)</script>ж</b>', '<b>ж</b>'],
  ['<span style="color:red">привет</span>', 'привет'],
  ['<font size="3">ф</font>', 'ф'],
  ['<!--x-->д', 'д'],
  ['<!--x', ''],
  ['<!doctype html><p>д</p>', '<p>д</p>'],
  ['a < b', 'a < b'],
  ['a & b', 'a & b'],
  ['<b>ж', '<b>ж</b>'],
  ['ж</b>', 'ж'],
  ['<b><i>ж</b>к</i>', '<b><i>ж</i></b>к'],
  ['<div/>д</div>', '<div>д</div>'],
  ['a<br/>b', 'a<br>b'],
  ['<P>Т</P>', '<p>Т</p>'],
  ['<A HREF="https://x">с</A>', '<a href="https://x">с</a>'],
  ['', ''],
  ['привет мир', 'привет мир'],
  // Вложенный трюк «<scr<script>ipt>»: внутренний <script> съедается как атрибут
  // битого тега, остаток — безопасный текст (исполнения нет).
  ['<scr<script>ipt>alert(1)</script>', 'ipt>alert(1)'],
]

for (const [input, expected] of SANITIZE_CASES) {
  t('sanitize ' + JSON.stringify(input), () => {
    assert.equal(sanitizeNotesHtml(input), expected)
  })
}

t('идемпотентность: sanitize(sanitize(x)) === sanitize(x)', () => {
  const samples = ['<p>текст</p>', '<a href="https://x" title="т">с</a>', '<ul><li>а</li></ul>', 'a < b & c', '<b>ж</b>']
  for (const s of samples) {
    assert.equal(sanitizeNotesHtml(sanitizeNotesHtml(s)), sanitizeNotesHtml(s), 'не идемпотентно: ' + s)
  }
})

// ---------- looksLikeHtml: эвристика legacy-миграции ----------

const LOOKS_CASES = [
  ['<p>д</p>', true],
  ['a\nb', false],
  ['a < b', false],
  ['5<6', false],
  ['жирный <b>текст</b>', true],
  ['<br>', true],
  ['x = y > z', false],
  ['a<b', false],
]
for (const [input, expected] of LOOKS_CASES) {
  t('looksLikeHtml ' + JSON.stringify(input) + ' → ' + expected, () => {
    assert.equal(looksLikeHtml(input), expected)
  })
}

// ---------- textToHtml: экранирование + переносы ----------

t('textToHtml: \n → <br>, & и < экранированы', () => {
  assert.equal(textToHtml('a\nb'), 'a<br>b')
  assert.equal(textToHtml('a\r\nb'), 'a<br>b')
  assert.equal(textToHtml('a & b < c'), 'a &amp; b &lt; c')
})

// ---------- notesHtmlFromStored: legacy-миграция при загрузке ----------

const STORED_CASES = [
  ['', ''],
  ['   ', ''],
  ['привет\nмир', 'привет<br>мир'],
  ['<p>ж</p>', '<p>ж</p>'],
  ['<script>x</script>ж', 'ж'],
  ['a < b', 'a &lt; b'],
  ['a & b', 'a &amp; b'],
]
for (const [input, expected] of STORED_CASES) {
  t('notesHtmlFromStored ' + JSON.stringify(input) + ' → ' + JSON.stringify(expected), () => {
    assert.equal(notesHtmlFromStored(input), expected)
  })
}

t('цикл: набранный текст → HTML (сохранение) → загрузка без искажений', () => {
  const typed = 'привет\nмир'
  const saved = textToHtml(typed)
  assert.equal(notesHtmlFromStored(saved), saved)
})

// ---------- isSafeHref: политика ссылок (панель createLink) ----------

t('isSafeHref: разрешённые схемы и относительные URL', () => {
  for (const url of ['https://x.ru', 'http://x', 'mailto:a@b.c', '/rel', '#anchor', '?q=1', 'page.html', '', 'HTTPS://X.RU']) {
    assert.equal(isSafeHref(url), true, 'должен быть безопасен: ' + url)
  }
})

t('isSafeHref: небезопасные схемы отклоняются', () => {
  for (const url of ['javascript:alert(1)', 'JaVaScRiPt:x', 'java\tscript:x', 'data:text/html,x', 'vbscript:x', 'file:///c:', ' javascript:x', 'jav&#x09;ascript:x', 'ftp://x']) {
    assert.equal(isSafeHref(url), false, 'должен быть отклонён: ' + url)
  }
})

// ---------- escapeHtml ----------

t('escapeHtml: & < > "', () => {
  assert.equal(escapeHtml('a & b'), 'a &amp; b')
  assert.equal(escapeHtml('<x>'), '&lt;x&gt;')
  assert.equal(escapeHtml('q"q'), 'q&quot;q')
})

console.log('notesHtml_test: ' + passed + '/' + (passed + failed) + ' PASS')
if (failed > 0) process.exit(1)
