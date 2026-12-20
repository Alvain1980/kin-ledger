// generations_test.mjs — поколенческие ряды (продуктовое требование:
// отрисовка по поколениям; родители обеих сторон пары — на одном ряду).
// Чистые пины computeGenerationRows из src/layout/generations.ts через
// node strip-types (образец side_test.mjs).
//
// СИД (демо-семья «Ивановы — Кузнецовы»): корневой union = Роман + Виктория
// (gen 0); их родители (Пётр+Ирина и Борис+Нина) = -1 (ОДИН ряд — требование:
// мать+отец и тёща+тесть на одном уровне); grandparents = -2 (Игорь+Анастасия,
// Иван+Зоя, Марфа); прадеды = -3 (Николаевы Артём+Мария); изолированный
// Смирнов Ф.И. = -3 (верхний ряд, minGen).

import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { deepStrictEqual } from 'node:assert';
import { computeGenerationRows } from '../src/layout/generations.ts';

const here = dirname(fileURLToPath(import.meta.url));
const seed = JSON.parse(readFileSync(join(here, 'fixtures', 'tree_seed.json'), 'utf8'));

let passed = 0;
function ok(name, cond) {
  if (!cond) {
    console.error(`  FAIL  ${name}`);
    process.exitCode = 1;
    return;
  }
  passed += 1;
  console.log(`  ok  ${name}`);
}
function same(a, b) {
  try {
    deepStrictEqual(a, b);
    return true;
  } catch {
    return false;
  }
}

const byName = (frag) => seed.people.find((p) => (p.name || '').includes(frag)).id;
const ID = {
  viktor: byName('Виктория Борисовна'),
  roman: byName('Роман Петрович'),
  nina: byName('Нина Игоревна'),
  boris: byName('Борис Станиславович'),
  igor: byName('Игорь Петрович'),
  anastasia: byName('Анастасия Артёмовна'),
  artem: byName('Артём Викторович'),
  maria: byName('Мария Романовна'),
  irina: byName('Ирина Романовна'),
  marfa: byName('Марфа'),
  petr: byName('Пётр Иванович'),
  ivan: byName('Иван Петрович'),
  zoya: byName('Зоя Матвеевна'),
  smirnov: byName('Фёдор Игнатьевич'),
};

console.log('T1 сид: таблица поколенческих рядов:');
{
  const { rows, warnings } = computeGenerationRows(seed.people, seed.parent_child, seed.families);
  ok('T1a корневой union gen 0', rows.get(ID.roman) === 0 && rows.get(ID.viktor) === 0);
  ok('T1b родители корневого union gen -1 (ОДИН ряд)',
    [ID.petr, ID.irina, ID.nina, ID.boris].every((id) => rows.get(id) === -1));
  ok('T1c grandparents gen -2',
    [ID.igor, ID.anastasia, ID.ivan, ID.zoya, ID.marfa].every((id) => rows.get(id) === -2));
  ok('T1d прадеды gen -3', rows.get(ID.artem) === -3 && rows.get(ID.maria) === -3);
  ok('T1e изолированный Смирнов gen -3 (верхний ряд, minGen — 12.12)', rows.get(ID.smirnov) === -3);
  ok('T1f предупреждений нет', warnings.length === 0);
}

console.log('T2 требование: мать+отец и тёща+тесть на одном уровне:');
{
  const { rows } = computeGenerationRows(seed.people, seed.parent_child, seed.families);
  ok('T2 gen(Пётр)=gen(Ирина)=gen(Нина)=gen(Борис)',
    rows.get(ID.petr) === rows.get(ID.irina) &&
    rows.get(ID.irina) === rows.get(ID.nina) &&
    rows.get(ID.nina) === rows.get(ID.boris));
}

console.log('T3 детерминизм и edge-кейсы:');
{
  const a = computeGenerationRows(seed.people, seed.parent_child, seed.families);
  const b = computeGenerationRows(seed.people, seed.parent_child, seed.families);
  ok('T3a два прогона → идентичные rows', same([...a.rows], [...b.rows]));
  ok('T3b пустой вход → пустые rows',
    computeGenerationRows([], undefined, undefined).rows.size === 0);
  ok('T3c одиночная персона → gen 0',
    computeGenerationRows([{ id: 'x' }], undefined, undefined).rows.get('x') === 0);
}

console.log('T4 цикл родитель↔ребёнок: конфликт-предупреждение, ряды детерминированы:');
{
  const people = [{ id: 'A' }, { id: 'B' }];
  const pc = [
    { parent_id: 'A', child_id: 'B' },
    { parent_id: 'B', child_id: 'A' },
  ];
  const sp = [{ a: 'A', b: 'B' }];
  const { rows, warnings } = computeGenerationRows(people, pc, sp);
  ok('T4a предупреждение generation_conflict', warnings.some((w) => w.type === 'generation_conflict'));
  ok('T4b ряды присвоены обеим персонам', rows.get('A') !== undefined && rows.get('B') !== undefined);
  const again = computeGenerationRows(people, pc, sp);
  ok('T4c повторный прогон идентичен', same([...rows], [...again.rows]));
}

console.log('T5 неодносвязная семья: свой якорь на gen 0, главный состав не меняется:');
{
  const base = computeGenerationRows(seed.people, seed.parent_child, seed.families);
  const extraPeople = [...seed.people, { id: 'D' }, { id: 'E' }, { id: 'F' }];
  const extraLinks = [...seed.parent_child, { parent_id: 'D', child_id: 'F' }, { parent_id: 'E', child_id: 'F' }];
  const extraFamilies = [...seed.families, { a: 'D', b: 'E' }];
  const next = computeGenerationRows(extraPeople, extraLinks, extraFamilies);
  ok('T5a новая семья: D+E gen 0, F gen 1',
    next.rows.get('D') === 0 && next.rows.get('E') === 0 && next.rows.get('F') === 1);
  ok('T5b главный состав поколений не изменился',
    seed.people.every((p) => next.rows.get(p.id) === base.rows.get(p.id)));
}

console.log(`\ngenerations_test: ${passed} проверок PASS${process.exitCode ? ' (ЕСТЬ FAIL)' : ''}`);