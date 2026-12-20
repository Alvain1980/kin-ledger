// plurals.ts — правила выбора плюральной формы по числу (per-locale).
//
// Правило ru — существующая pluralRu-логика (src/plural.ts: одна/два-четыре/
// пять-двадцать…); прочие локали получают простую схему one/other. Кастомное
// правило для новой локали добавляется здесь (одна ветка), компоненты не
// меняются. Модуль чистый (без React/импортов рантайма) — импортируется
// юнит-тестами напрямую (node type-stripping), по образцу src/plural.ts.

import { pluralRu } from '../plural.ts'

/** Плюральные формы ключа сообщения (в locale-ресурсе). */
export interface PluralForms {
  /** Одно (1, 21, 31… для en-схемы — единственное число). */
  one: string
  /** Два-четыре (ru-схема); для one/other-локалей опционально. */
  few?: string
  /** Пять-двадцать (ru-схема); для one/other-локалей опционально. */
  many?: string
  /** Прочее (one/other-схема). */
  other?: string
}

/**
 * Выбирает форму по числу n для локали lang:
 * - 'ru' — три формы (one/few/many) через существующий pluralForm;
 * - прочие локали — simple-схема one/other (n === 1 → one, иначе other).
 * Недостаток формы в ресурсе → соседняя (few → one, many → one, other → one).
 */
export function pluralPick(forms: PluralForms, n: number, lang: string): string {
  if (lang === 'ru') {
    return pluralRu(n, [
      forms.one,
      forms.few ?? forms.one,
      forms.many ?? forms.one,
    ])
  }
  return n === 1 ? (forms.one ?? forms.other ?? '') : (forms.other ?? forms.one ?? '')
}