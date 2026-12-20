// plural.ts — русские формы множественного числа для счётчиков (план T1,
// дизайн-ревью 20.12.2026). Стандартное правило: n%100 в диапазоне
// 11..14 → форма «много»; иначе n%10: 1 → «один», 2–4 → «пара», остальное →
// «много». Пример: pluralRu(10, ['союз', 'союза', 'союзов']) → 'союзов'.
//
// Чистая функция без DOM/React — юнит-тесты (tests/plural_test.mjs) импортируют
// её напрямую через type stripping Node ≥ 23.6.

export type PluralForms = [one: string, few: string, many: string]

export function pluralRu(n: number, forms: PluralForms): string {
  const mod100 = Math.abs(n) % 100
  const mod10 = mod100 % 10
  if (mod100 >= 11 && mod100 <= 14) return forms[2]
  if (mod10 === 1) return forms[0]
  if (mod10 >= 2 && mod10 <= 4) return forms[1]
  return forms[2]
}