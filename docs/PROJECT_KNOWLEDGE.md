# FamilyTree «Родовое» — свод знаний по проекту

> **Назначение:** единая точка входа для агентов и разработчиков: архитектура, модель
> данных, layout-движок, инварианты и грабли, тесты, открытые хвосты.
> **Дата составления:** 13.12.2026; **актуализировано 20.12.2026** (коммиты `d3c5a6c`, `2962e02`,
> `4e48ce4` — ELK-финал, клик по узлу семьи, удаление осиротевших families; см. §7).
> Составлено по реальному коду и докам репозитория (см. §7 «Источники»). Всё, что не удалось
> подтвердить кодом, помечено «требует уточнения».
>
> ⚠️ **Статус 20.12.2026:** граф рендерится **mermaid** (полная замена React Flow — решение
> пользователя 15.12.2026, шапка `App.tsx`); таблица `spouse` мигрировала в `families`
> (18.12.2026). Разделы, описывающие эпоху React Flow (пайплайн §1.3, раскладка §3.1–3.2,
> часть граблей §4), сохранены как исторические — состояние на 13.12.2026.
>
> **Зона ответственности этого файла:** только `docs/`. Код `frontend-react/src/`, `tests/`,
> `api.py`, БД и серверы на момент написания правил не менялись (read-only).

---

## Оглавление

1. [Архитектура](#1-архитектура)
2. [Модель данных](#2-модель-данных)
3. [Layout-движок](#3-layout-движок)
4. [Инварианты и грабли](#4-инварианты-и-грабли)
5. [Тесты и QA](#5-тесты-и-qa)
6. [Известные открытые хвосты](#6-известные-открытые-хвосты)
7. [Источники](#7-источники)

---

## 1. Архитектура

### 1.1. Компоненты

| Компонент | Каталог / файл | Роль |
|-----------|----------------|------|
| Бэкенд | `familytree/` (`app.py`, `config.py`, `db.py`, `models.py`, `api.py`, `auth.py`, `mcp_server.py`, `seed.py`, `backup.py`), точка входа `run.py` | FastAPI + uvicorn, REST API, SQLite, роздача статики |
| MCP-сервер | `familytree/mcp_server.py` | FastMCP, 25 инструмента; монтируется в приложение на `/mcp` (streamable HTTP) |
| MCP-прокси | `familytree_mcp/mcp_supervisor.py` | stdio-supervisor для opencode: lifecycle `backend_start/status/stop` + прокси инструментов |
| Desktop EXE | `exe_launcher.py`, `build_exe.py`, `KinLedger.spec`, `version_info.txt` | PyInstaller EXE (порт 8888 из `KINLEDGER.ini`): pywebview-окно + browser-fallback при сбое GUI (W8) + graceful exit (W9); single-instance мьютекс (W5); приёмочный гейт `scripts/ci_smoke.py` (CI: `.github/workflows/ci-smoke.yml`) |
| Фронт (текущий) | `frontend-react/` | React 19, Vite, TypeScript; граф — **mermaid** |
| Данные | `data/` (`kinledger.db`, `media/<person_id>/`) | создаётся при первом запуске; в git не попадает; legacy `familytree.db` переименовывается в `kinledger.db` при инициализации |
| Тесты | `tests/` (бэкенд pytest + smoke), `frontend-react/tests/` (юнит), `frontend-react/tests/qa/` и `tests/qa/` (QA-гейты) | см. §5 |

**Фиксированный стек**:
Python 3.14, FastAPI + uvicorn, SQLite, FastMCP, порт **8770** (override `KINLEDGER_PORT`, legacy `FAMILYTREE_PORT`; EXE-режим — **8888** из `KINLEDGER.ini`),
host `127.0.0.1`. Медиа — только файлы на диске, в БД — пути/URL (никаких blob'ов, никакого Postgres).

### 1.2. Как связаны

```
opencode ──stdio──> familytree_mcp/mcp_supervisor.py ──> familytree/mcp_server.py (FastMCP)
                                                              │  (прокси инструментов + lifecycle)
                                                              ▼
браузер / frontend-react ──HTTP──> familytree/app.py (FastAPI, :8770)
   (vite-dev [::1]:5173,                  │
    прокси /api /media -> :8770)          ├──> familytree/db.py (SQLite data/kinledger.db)
                                          └──> data/media/<person_id>/ (файлы)
```

- Бэкенд и фронт **не зависят друг от друга на этапе сборки**: бэкенд работает и без `frontend/`.
- MCP-инструменты принимают вместо UUID точное имя (name-фолбэк, `_resolve` в `mcp_server.py`).
- `frontend-react` в dev-режиме ходит на бэкенд через vite-прокси (`/api`, `/media` → `:8770`),
  только GET на этапе прототипа; на cutover (этап 4) `dist/` раздаёт FastAPI.

### 1.3. Поток данных от `/api/tree` до рендера

> **Исторический раздел (эпоха React Flow, состояние на 13.12.2026).** Актуальный пайплайн —
> в шапке `App.tsx` (сверено 20.12): GET settings + tree → тема (`data-theme`) → переключатель
> вида `'graph' | 'data'`: `<MermaidGraph>` (клик по узлу человека → карточка, тот же путь, что
> и раньше) или `<DataScreen>`. Раскладка полностью делегирована mermaid + ELK (см. §3.3);
> слой ручных позиций/drag, FitOnLoad и фоновые оси супружеских пар удалены вместе с RF.

Пайплайн эпохи RF зафиксирован в шапке `frontend-react/src/App.tsx`:

1. **GET** `/api/ui/settings` + **GET** `/api/tree` (через vite-прокси на `:8770`).
   Настройки грузятся **независимо** от дерева (P-03): любая ошибка → `DEFAULT_SETTINGS`
   (`theme: dark`, `circle_size: 124`, `font_size: 14`, `texture_opacity: 1`), дерево не падает.
2. Настройки накладываются на CSS-переменные (применение при boot).
3. `computeLayout` (встроен в graph-adapter) → `positions` / `gens` / `sides` / `layoutWarnings`.
4. `buildGraph` (`graph/adapter.ts`) → React Flow `{ nodes, edges }`.
5. `applyPlacement` (`graph/place.ts`) → placement-оптимизатор, финальные позиции.
6. `<ReactFlow nodeOrigin={[0.5, 0.5]}>` рендерит `PersonNode` / `UnionNode` и рёбра
   (`PlateAnchorEdge`, spouse-линия через `spouseCornerLine`), `UnionAxes` рисует вертикальные оси.

Ключевые следствия пайплайна:

- **graph-adapter — ЕДИНАЯ точка** построения view-графа из `/api/tree`: компоненты **не** формируют ID и рёбра сами.
  `PersonNode.id` = UUID персоны, `Union`-id = `union:` + `pairKey(a, b)`.
- **Union — производный view-объект**: не перехватывается курсором (draggable/selectable/focusable=false,
  pointer-events:none), всегда пересчитывается из финальных позиций супругов.
- **Drag** (итерация A-01): свободный drag ТОЛЬКО Person-узлов; атомарный drag пары отвергнут;
  ручные позиции живут только в памяти (этапы 0–3, без REST/localStorage); первый drag
  переводит раскладку в `manualDirty`; drag НЕ запускает `computeLayout`/`applyPlacement`.
- **Fit** — по per-node visual boxes из адаптера (кружок 2R + плита подписи), а не по measured box'ам.

---

## 2. Модель данных

### 2.1. Сущности (таблицы SQLite)

Схема — `familytree/db.py` (константа `CREATE TABLE ...`). ID людей — UUID-строки.
Поколение (gen) **не хранится вручную**, выводится из графа родитель→ребёнок.

| Таблица | Поля | Примечание |
|---------|------|------------|
| `people` | `id` TEXT PK (UUID), `name`, `last_name`, `first_name`, `middle_name`, `name_note` (ФИО-дельта 20.12.2026), `role`, `years`, `bio`, `gender` (m/f/NULL), `photo`, `photo_alt`, `created_at`, `updated_at`, `tree_id` | основная сущность |
| `parent_child` | `id` INTEGER PK, `parent_id` TEXT **NOT NULL → people(id) ON DELETE CASCADE**, `child_id` TEXT **NOT NULL → people(id) ON DELETE CASCADE**, `UNIQUE(parent_id, child_id)` | родитель→ребёнок |
| `families` | `id` TEXT PK, `person_a` TEXT NOT NULL, `person_b` TEXT NOT NULL, `marriage_date`, `end_date`, `end_reason` CHECK(''/'divorce'/'death'/'other'), `note`, `tree_id`, `UNIQUE(person_a, person_b)` | семья = объект (дельта 18.12.2026; миграция `spouse`→`families`); **БЕЗ FK** (см. §2.3) |
| `media` | `id` TEXT PK, `person_id` TEXT → people(id) ON DELETE CASCADE (nullable), `kind` CHECK(photo/video/text/doc/link), `title`, `description`, `source_path`, `url`, `created_at` | медиа-индекс |
| `meta` | `key` PK, `value` | настройки UI (`family_name`, тема и т.п.) |

Pydantic-схемы (`familytree/models.py`): `Gender = Literal["m","f"]`,
`MediaKind = Literal["photo","video","text","doc","link"]`, `Person`, `Media`, `PersonWithMedia`
(Person + `media`, используется в `GET /api/tree`), `PersonCreate`, `PersonPatch`, `MediaLinkCreate`.

ФИО-дельта 20.12.2026 (решение владельца, вариант A): `Person` содержит
`last_name`/`first_name`/`middle_name`/`name_note` (str = ""; **источник
истины**); `name` — вычисляемая display-строка «Фамилия Имя Отчество (note)»,
пересобираемая при записи. Парсер — `familytree/name_parser.py`
(`parse_person_name` / `join_person_name`); идемпотентная миграция
`_migrate_people_names` в `db.py` (ALTER TABLE ADD COLUMN + parse-backfill,
порядок слов существующих `name` не нормализуется). Подробности —
`docs/API_CONTRACT.md`, секция «ФИО (полное имя) — дельта 20.12.2026».

### 2.2. Связи и ограничения

- **Каскады:** `parent_child` и `media` ссылаются на `people(id)` с `ON DELETE CASCADE` —
  при удалении человека эти строки чистятся автоматически.
- **`families` (бывш. `spouse`) — таблица пар без FK.** Дельта 18.12.2026 (семья = объект):
  миграция `spouse`→`families` в `db.py` `_migrate_families` (идемпотентна, работает только если
  `spouse` ещё существует; пары переносятся с нормализацией `person_a < person_b`, затем `spouse`
  удаляется). Uniqueness через `UNIQUE(person_a, person_b)`. При удалении человека строки families
  чистятся **явно** в `delete_person_row` (`DELETE FROM families WHERE person_a = ? OR person_b = ?`,
  `db.py` L553–555).
- Строки семей возвращаются в `/api/tree` ключом `families` (`db.list_families` → FamilyPair DTO:
  `id`, `a`, `b`, `marriage_date`, `end_date`, `end_reason`, `note`; `_family_dto` в `api.py` L147–157).

### 2.3. «Сиротские» spouse-строки

**Что это.** Строка в `spouse`, ссылающаяся на человека, которого **нет** в множестве персон
дерева (например, после `DELETE /api/people/{id}` или когда второй член пары не попал в дерево).

**Почему возникают.** `delete_person_row` (`db.py`) выполняет только `DELETE FROM people WHERE id = ?`.
`parent_child`/`media` чистятся каскадом (FK), а `spouse` — **нет** (FK отсутствует), поэтому строки
супружеских связей остаются «висеть». Комментарий в `api.py` (`delete_person`):
«связи и строки media чистятся каскадом» — **неточен в части `spouse`**.

**Почему фронт их терпит.** `graph/adapter.ts` при построении графа пропускает пару, если хоть один
член отсутствует в множестве ID персон:
`if (!pair || !ids.has(pair.a) || !ids.has(pair.b) || pair.a === pair.b) continue`
(аналогично для parent-child ссылок). Сиротская пара молча игнорируется, а реально существующий
человек раскладывается как одиночка. Регресс-кейс — «сиротские хвосты перед валидной парой»:
лишних union нет, прежние персоны стабильны.

**Статус решения — НЕ принято** (открытый хвост, см. §6). Возможные пути: добавить FK
`ON DELETE CASCADE` в `spouse`, либо явная зачистка в `delete_person_row`, либо фильтрация сиротских
пар в `get_tree`, либо оставить терпимость на фронте. Требуется решение.

> **Не путать** с «фильтром сирот» в `/api/tree` (§2.4) — это другое: там скрываются *изолированные
> люди*, а здесь — *висячие строки таблицы `spouse`*.

> **Отметка 20.12.2026.** Раздел описывает эпоху таблицы `spouse` (состояние на 13.12): она
> мигрировала в `families` (18.12.2026, `_migrate_families` в `db.py`), и `delete_person_row`
> теперь чистит families-ссылки удалённого человека явно (§2.2). Отдельный факт того же периода:
> **20.12 по решению владельца удалены 3 осиротевшие записи `families`** (битые ссылки
> person_a/person_b, `tree_id=None`, созданы пакетной операцией 17.12.2026 22:05:31; families
> 13→10; бэкап — `data/familytree_backup_20261220_201221_pre_orphan_cleanup.db`). Источник
> осиротения — пакетная операция, а не `delete_person`, т.е. это НЕ та же проблема; подробности — §6.2.

### 2.4. Фильтр изолированных («сирот») в `/api/tree`

Дизайн-решение: люди с **нулём связей** (ни
родителей, ни детей, ни супруга) в визуальное дерево **не попадают**, но остаются в БД.

- Точка среза — `get_tree()` в `api.py`: множество «связанных» `person_id` строится по обоим концам
  parent-child рёбер и обоим супругам; `people` фильтруется по нему; `payload_people` — по
  отфильтрованному списку; `stats.people_count` считает ВСЕХ (решение владельца 26.12.2026:
  изолированный виден в ленте «Данные», шапка «N чел.» не скрывает его). Рёбра и gens не тронуты.
- `/api/people/{id}`, MCP-сервер и seed не тронуты — сирота там остаётся доступен.
- **Сид:** в БД 14 человек, в массиве `people` **13** (изолирован Смирнов Фёдор Игнатьевич).
  Расхождение «массив 13 / БД 14» — **штатное, не баг**, и теперь оно же в `stats.people_count == 14`
  (паритет с `/api/health` и GET /api/trees). `/api/health` отдаёт `people_count == 14` (из БД).
- Подтверждение — `tests/smoke_test.py`: `tree_seeded_family` ждёт `len(people) == 13` и
  `stats.people_count == 14`, `tree_isolated_excluded` (Фёдора в дереве нет), health — 14.

**Форма ответа `GET /api/tree`** (`api.py`, `TreeResponse`):

```jsonc
{
  "family_name": "…",
  "tree_id": "…",
  "people": [ /* PersonWithMedia: Person + media[] */ ],
  "isolated": [ /* изолированные несут media наравне с people (фикс 15.12) */ ],
  "parent_child": [ { "parent_id": "…", "child_id": "…" }, … ],
  "families": [ /* FamilyPair: { id, a, b, marriage_date, end_date, end_reason, note } */ ],
  "stats": { "people_count": 14, "generations": 4 }
}
```

<!-- Форма ответа сверена с api.py get_tree (L245–253) на 20.12.2026: ключ `spouses` заменён на
`families` (дельта 18.12), добавлены `tree_id` и `isolated`. Числа people_count/generations — сид 12.12;
people_count с 26.12.2026 включает isolated (решение владельца), поэтому сид-пример даёт 14. -->

---

## 3. Layout-движок

Раскладка живёт в `frontend-react/src/layout/` (`layout.js`, `sides.ts`, `generations.ts`) и
`frontend-react/src/graph/` (`place.ts`, `flowGeometry.ts`, `adapter.ts`).

> **Историческая справка (сверено 20.12.2026):** разделы 3.1–3.2 — эпоха React Flow (13.12).
> Файлов `layout.js`/`sides.ts` и каталога `graph/` уже нет (от `layout/` остался `generations.ts`);
> раскладка делегирована mermaid + ELK — актуальная конфигурация в §3.3.

### 3.1. Этапы раскладки

1. **Поколенческие ряды** — `generations.ts` `computeGenerationRows`: знаковые поколения.
   Якорь — root union (gen 0); BFS: ребёнок +1, родитель −1, супруг 0; изолированные → `minGen`.
   (Продуктовое требование: «мать и отец [родители корневого union] и родители
   супруга — на одном уровне».)
2. **Стороны ветвей** — `sides.ts` `computeSides` (B-06, решение 12.12): **рекурсивная ось**.
   «Между матерью и отцом — невидимая линия, делящая дерево на 2 половины, и так на каждом уровне».
   Субъект = мужчина корневого union (`gender 'm'`), фолбэк — первый член пары. Результат — стороны `L/R/C/OUT_R`.
3. **Юниты ряда** = человек + супруг того же ряда. Порядок внутри юнита — `compareCouple`:
   **мужчина слева, женщина справа** (rank m=0, f=1, неизвестный пол=2), tie — по имени, затем по id
   (детерминизм).
4. **Классы и блоки юнитов** — `unitClass`: все члены одной стороны `L/R/OUT_R` → тот класс;
   разные стороны → `C`. Блоки идут в порядке **L → C → R → OUT_R** (пустые пропускаются).
   Между соседними непустыми блоками — **gutter G = 2×NODE_GAP**; внутри блока — NODE_GAP.
   Ряд центрируется в `x=0`; `y = индекс ряда × GEN_GAP`.
   - `NODE_GAP = circleSize + 156` (при 124 → **280**).
   - `SPOUSE_GAP = captionPlateWidth(circleSize) + 50` (B-01; при 124 → **308**).
5. **Якорная коррекция** — два прохода по рядам (решение 12.12): основной проход ставит якорь по
   родителям; **второй** проход (`descendantAnchor`) доворачивает юниты без якоря по родителям
   (предок «обрывается»), используя карту `childrenX` из первого прохода. Плюс **B-08**: вертикальные
   оси (середины супружеских пар) не должны проходить через чужие узлы; позиционная коррекция
   «осиротевших» одиночек (поисковый запрос вида «имя над моей мамой» + сужение до одиночек).
6. **Placement-оптимизатор** — `place.ts` `runPlacementOptimizer`: вход = **снимок ТЕКУЩИХ позиций**
   (не исходная grid-сетка). Кандидаты: spread-push / shrink / вертикальные сдвиги; оставляются только
   **строго улучшающие** (min-gap). В grid-режиме юниты двигаются **только по X** (инвариант Y, §4).
   Gutter — **не** нарушение (`neighbor_gap`).
7. **Применение** — `applyPlacement` → `applyAdaptiveRows` → финальные позиции.
8. **Геометрия рёбер/вертикалей** — `flowGeometry.ts` (единый модуль производной геометрии: radius,
   `unionPosition`, `spouseCornerLine`, `captionPlateWidth`, `personVisualBox`, `plateBottomCenter`;
   компоненты **не** содержат собственных поправок width/2/height/2/radius), `place.ts`
   (`bezierControlPoints`, `sampleBezier`, `bezierPathD`, аудит), рендер: ребро `plateAnchorBezier`
   (`edges/PlateAnchorEdge.tsx`, A-02: source-якорь на низах плит подписи), spouse-линия через
   `spouseCornerLine`, вертикальные оси — `components/UnionAxes.tsx` (B-07).

### 3.2. Ключевые инварианты layout

- **Y-инвариант рядов:** в grid-режиме оптимизатор двигает юниты только по X; Y фиксируется после
  `applyAdaptiveRows` (коммит `ad533c4`). Вертикальные кандидаты выполняются только при
  `rowMode !== 'grid'`; ручной режим (keep/drag) вертикальную свободу сохраняет.
- **Порядок пары:** мужчина слева, женщина справа (`compareCouple`).
- **Стороны:** L/R — ветви по брачной цепи к корневому subject; C — центр (смешанные стороны);
  OUT_R — правый «внешний» край (нет стороны / неизвестный пол / дегенеративный супруг).
- **Единая геометрия:** вся производная геометрия — в `flowGeometry.ts`; `nodeOrigin=[0.5,0.5]` +
  строгий measured box (`PersonNode` = circleSize×circleSize), смещений нет.
- **Стабильность ссылок:** `nodeTypes.ts` / `edgeTypes.ts` объявлены на уровне модуля, чтобы React
  Flow не пересоздавал узлы/рёбра при обновлении состояния.

### 3.3. Mermaid + ELK (актуально с 20.12.2026)

Граф рендерится mermaid (`components/MermaidGraph.tsx`, генератор текста — `src/mermaidGraph.ts`);
раскладка глобальная — ELK. Финальная конфигурация `ELK_CONFIG` (`MermaidGraph.tsx` L95) — ровно
два ключа (решение владельца 20.12, коммит `2962e02`):

```ts
const ELK_CONFIG = { nodePlacementStrategy: 'LINEAR_SEGMENTS', considerModelOrder: 'PREFER_NODES' } as const
```

- **Выбор — по итогам read-only эксперимента фазы 2** (свип 8 конфигов: 4 значения
  considerModelOrder × порядок объявления узлов, граф 37 персон, замеры через
  `__ftLayoutOverrides` без пересборки).
- **Единственный вариант с нулём пересечений рёбер:** cross=0; альтернативы — NONE=1,
  NODES_AND_EDGES=3, PREFER_EDGES=4.
- Σ длин рёбер 6607 против 6632 у NONE (чуть короче), ценой полной перестановки графа:
  холст 2558×1414 (до финала 2321×1434).
- Рычаг «перестановка порядка объявления узлов» **мёртв** при любом значении
  considerModelOrder (вывод эксперимента фазы 2).
- История: победитель фазы 1 — G1 = SIMPLE/NONE (коммит `71172bf`: пересечения 4→2, Борис
  сдвинут на −891 px); фаза 2 дала финал. При откате — вернуть строку L95.
- elk-секция — верхний уровень mermaid-конфига (сиблинг `flowchart`); `mermaid.initialize`
  мержит её глубоко с дефолтами (assignWithDepth, depth=2), поэтому частичный elk не затирает
  остальные elk-дефолты. Конфиг подставляется во всех трёх `mermaid.initialize` (L360, L468, L486).
- **Рантайм-хук `window.__ftLayoutOverrides`** (`withLayoutOverrides`, `MermaidGraph.tsx`
  L97–107): значение set'ится через playwright `addInitScript` ДО загрузки страницы и
  **полностью подменяет elk-секцию** — read-only замеры альтернативных ELK-конфигураций без
  правки исходников. Переопределение обязано нести **оба ключа ELK_CONFIG** (секция не мержится
  с `ELK_CONFIG`, а заменяется целиком). Без override — no-op в проде.

---

## 4. Инварианты и грабли

Самое ценное для будущих агентов — то, на чём уже можно споткнуться.

| # | Грабля / инвариант | Суть | Где проверять |
|---|--------------------|------|---------------|
| 1 | **Y-инвариант рядов** | grid-оптимизатор двигает юниты только по X; Y — инвариант после `applyAdaptiveRows`. Вертикальные last-resort кандидаты (±32/64/128px) в grid-режиме уводили пару по Y и рвали gen-ряды (регрессия 0 → −96). | коммит `ad533c4`; `frontend-react/tests/layout_test.mjs` T1a–T4b |
| 2 | **Порядок пары «женщина справа»** | `compareCouple`: мужчина слева (m=0), женщина справа (f=1), неизвестный пол (2) — последний; tie по имени/id. | `layout.js` `compareCouple`; решение 12.12 |
| 3 | **Стороны L/R/C/OUT_R** | L/R — ветви к корневому subject; C — смешанные стороны; OUT_R — нет стороны/неизвестный пол/дегенеративный супруг. | `sides.ts`; коммит `cf8a81f` (B-06) |
| 4 | **Дегенеративный spouse-only юнит** | Супруг без пола (`gender=null`) → OUT_R; не искажает существующее дерево (gen и стороны прежних персон неизменны, `layoutWarnings` пуст). | коммит `9b35a9e`; `degenerate_layout_test.mjs` D1 |
| 5 | **Mixed-caption геометрия** | У супруга без плиты подписи — **виртуальная плита** для spouse-линии (`spouseCornerLine`), чтобы линия не была диагональной; если плит нет у **обоих** — прежний circle-bottom fallback. Пустая плита у пустого супруга **не** создаётся. | `flowGeometry.ts` `spouseCornerLine`; `degenerate_layout_test.mjs` D3 (B-01) |
| 6 | **Пересечения линий = дефект** | Аудит в `place.ts` сэмплирует кривые и сверяет с препятствиями; пересечения = `violations`. Gutter — **не** нарушение (`neighbor_gap`). T9 ждёт 0 нарушений на чистом сиде. | `place.ts` (аудит, `sampleBezier`) |
| 7 | **Консольная кириллица CP866** | Консоль Windows (cp866) **теряет кириллицу**: русские detail-поля в отчётах и вывод пробников приходят в кракозябрах, числа читаемы. QA-скрипты печатают **ASCII-only** (`ascii()` replace, «Консоль — ASCII (cp866-safe)»). За кириллицей — перечитывать источник в UTF-8. | QA-скрипты (`ascii`) |
| 8 | **Node ESM `file:///` импорты на Windows** | Скрипты под `node --experimental-strip-types`: абсолютные импорты только вида `file:///D:/...`; схема с диск-буквой (`d:`) отклоняется. | Node.js |
| 9 | **Зашитые числа в QA-гейтах** | QA-скрипты хардкодят сид 14/6/11, узлы 20/12, «6 пар на одном y», per-node 14, `SPOUSE_GAP=308` (probe), `TOL=2`, `SAMPLE_STEP=8`, `ANCHOR_EX=24`, viewport 1440×900. Любая правка сида/раскладки/фильтра требует **перепинки чисел сразу в нескольких местах**. Конкретный пример — §6. | §6 |
| 10 | **Drag не пересчитывает layout** | Ручной drag НЕ запускает `computeLayout`/`applyPlacement`; позиции только в памяти; первый drag → `manualDirty`. Пересчёт с `rowMode 'keep'` — отдельная итерация. | `App.tsx` шапка (итерация A-01) |
| 11 | **Настройки не роняют дерево** | `/api/ui/settings` грузится независимо; ошибка → `DEFAULT_SETTINGS`. | `App.tsx` `loadSettings` (P-03) |
| 12 | **Атрибуция детей семьи — два места править вместе** | Чистая функция `familyKinOf(tree, unionId)` (`mermaidGraph.ts` L339–361) и рёбра узел→ребёнок в `buildMermaid` используют ОДНО правило атрибуции (решение 18.12): ребёнок принадлежит семье, только если ОБА партнёра пары входят в parent set ребёнка (`parentSet.has(a) && parentSet.has(b)`); дети с одним родителем из пары — вне круга. Инвариант: состав детей буквально совпадает с рёбрами union→ребёнок. При изменении атрибуции править **оба места**. Регрессия — T15 в `tests/mermaidGraph_test.mjs` (сравнивает как множества: порядок parent_child и рёбер может расходиться). | `mermaidGraph.ts` L330–361; `mermaidGraph_test.mjs` T15 |
| 13 | **Клик по узлу семьи (коммит `4e48ce4`, 20.12)** | Интерактив — DOM-слушатель в `decorate()` по `[data-ft-union]`, НЕ click-директивы mermaid (текст графа покрыт счётчиками wave1). Union-узел получает nid `U${i}`, i — индекс в массиве `families`. Подсветка: супруги `ftKinSpouse`, дети `ftKinChild`, рёбра spouse↔union и union↔child `ftEdgeKin`, сам узел — якорь `ftCurrent`. Повторный клик снимает выделение; клик после drag-жеста не считается (`suppressClickRef`, `MermaidGraph.tsx` L147/L238). Состояние выбора сбрасывается при смене дерева по **`tree_id`** (не по объекту tree — иначе теряется на reloadTree после мутации внутри дерева, L650–657). A11y: семья выбирается только мышью (mouse-toggle, без Tab/Escape) — by-design по спеке владельца; drawer для семьи не открывается. | `MermaidGraph.tsx` L233–235, L422, L510–648, L650–657; `mermaidGraph.ts` L204 |
| 14 | **Специфичность CSS состояний union-узла** | Любое динамическое состояние union-узла требует правила `.mermaid-wrap .node.ftUnion.<state> rect` специфичности (0,4,1): базовое `.mermaid-wrap .node.ftUnion rect` (0,3,1, `app.css` L464) стоит ПОСЛЕ общих правил состояний (`ftCurrent` L416, `ftKin*` L432–452) при той же специфичности (0,3,1) — каскад иначе не даёт состоянию проявиться. Правило `.ftUnion.ftCurrent rect` (L482, якорь выбранной семьи) добавлено фикс-раундом №2; `.ftUnion.ftKin rect` — L472. | `styles/app.css` L416, L464–485 |
| 15 | **Security-слой: где живёт проверка (21.12.2026)** | Единый bearer-токен (env `KINLEDGER_TOKEN` приоритетен; network-режим + пустой env → автоген в `<DATA_DIR>/token`, переиспользуется; localhost без env → auth выключен). Проверка — `familytree/auth.py`: ASGI-обёртка `wrap_auth` (app.py) стоит СНАРУЖИ FastAPI, 401 вычисляется до роутинга и раньше гейта `mcp_enabled` (403) в `_McpMount` — порядок на /mcp: auth → mcp_gate. **Публичны:** `GET /api/meta` (`{"network_mode", "auth_required", "token_source"}`; token_source — 'env'/'file'/null, источник актуального токена для хинтов TokenGate, значение токена не раскрывается) и статика фронта. **Закрыты:** `/api/*`, `/mcp`, `/media/*`; для медиа токен также через `?token=` (`<img>`/`<iframe>` не несут headers). Фронт: токен в localStorage `familytree:token`, все запросы через `authFetch` (api/token.ts), 401 → TokenGate; `resolveMediaUrl` добавляет `?token=`. Desktop EXE (W10): автологин через js_api-мост (`desktop.ts getDesktopToken` → `_DesktopJsApi.get_token()`), сценарный хинт TokenGate (`tokenHint.ts`: network > file > env). | `familytree/auth.py`, `app.py` (`wrap_auth`, `_make_protected_decider`); `tests/test_auth.py`; `frontend-react/src/api/token.ts`, `src/desktop.ts`, `src/tokenHint.ts` |
| 16 | **pywebview js_api: гонка готовности + отдельный профиль EXE (W10, 24.12)** | `storage_path=DATA_DIR` → у EXE-окна свой localStorage (токен из браузера недоступен → TokenGate на первом запуске). Готовность js_api: событие `pywebviewready` может выстрелить до подписки фронта, а api инжектится позже → надёжны только fast path + событие + polling `window.pywebview.api` (50 мс); grace 1500 мс (нет `window.pywebview` = браузер), hard-таймаут 5000 мс; промис всегда резолвится. Токен — только in-process (не URL, не консоль, не launcher.log). | `exe_launcher.py` (`_DesktopJsApi`); `frontend-react/src/desktop.ts`; `desktopAuth_test.mjs` |
| 17 | **Version guard — ДО любых записей в цель (feat/data-backup, 24.12; additive — feat/import-as-new-tree)** | Импорт архива с `app_version` новее текущей версии отклоняется ДО того, как задеты данные: ни бэкап, ни запись не выполняются. Некорректный/пустой `app_version` в манифесте → reject. Архив той же или более ранней версии → additive-импорт (добавление деревьев; перезапуск не нужен). | `backup.py` `_check_version_guard` (вызывается в `import_from_archive` до `_import_common`); `test_backup.py` |
| 18 | **zip-slip guard при распаковке** | Записи архива с абсолютными путями, буквами дисков или `..` отклоняются (BackupError) ДО распаковки — на диске ничего не появляется. | `backup.py` `_safe_extract`; `test_backup.py` |
| 19 | **Снимок БД — только через sqlite3 backup API** | Живой сервер держит `kinledger.db` открытым (Windows-локи): снимок (safety-бэкап, проверка источника) берётся из свежего соединения `source.backup(target)`. `os.replace`/rename упал бы с PermissionError — in-place的操作 не воюет с локами. ADDITIVE-импорт (feat/import-as-new-tree) запись в цель ведёт в ОТКРЫТОЕ соединение `db.get_db()` (timeout=10) — замена БД на месте больше не выполняется. | `backup.py` `_snapshot_db`, `_safety_backup`; тесты `test_backup.py` |
| 20 | **Журнал снимка нормализуется в DELETE** | Снимок WAL-БД сохраняет WAL-флаг в заголовке; потребитель без `-wal` хрупкий — после снимка выполняется `PRAGMA journal_mode=DELETE` на снимке. | `backup.py` `_snapshot_db` |
| 21 | **Read-only источник — только через копию** | Даже read-only открытие WAL-БД создаёт `-wal`/`-shm` в каталоге источника; folder-import копирует БД+спутники в temp и открывает только копию — каталог источника остаётся байт-в-байт целым (проверяется снапшотом в тестах). | `backup.py` (folder import); `test_backup_api.py` (WAL-источник) |
| 22 | **Пути — только через модульные атрибуты db** | `backup.py` читает `db.DB_PATH`/`db.DATA_DIR`/`db.MEDIA_DIR` в рантайме (не from-import копии): фикстура `temp_db` патчит именно эти атрибуты модуля `db` — иначе тесты не изолируются. Правило действует для всего кода, работающего с путями БД. | `backup.py`; `tests/conftest.py` (`temp_db`) |
| 23 | **Медиа в архив/импорт — только по ссылкам БД** | Включаются лишь файлы, на которые есть ссылки: `media.source_path` + `people.photo`/`photo_alt` (внешние http(s)-URL отфильтрованы); строгий резолв внутри `db.MEDIA_DIR`. Файлов нет на диске → в `counts.media_missing`, экспорт НЕ падает. ADDITIVE-импорт копирует только такие файлы источника под НОВЫМИ именами (`media/import-<uuid>/`), лишние файлы цели не троает. | `backup.py` `_media_references`, `_copy_source_media`, `_resolve_source_media` |
| 24 | **Схема-маркер архива — отпечаток sqlite_master, не user_version** | `db.py` не ставит `user_version` (всегда 0), миграции аддитивные — маркером служит отпечаток списка таблиц и колонок people/families/media (`sqlite_master` + `PRAGMA table_info`). При импорте маркер информационный; additive-импорт работает в схеме ЦЕЛИ (свежая установка — `init_db` до вставки). | `backup.py` `_schema_marker`, `_additive_copy` |
| 25 | **ADDITIVE-импорт: добавление, не замена (feat/import-as-new-tree, 24.12)** | Решение владельца после инцидента «импорт затёр тестовое дерево»: импорт из архива/папки создаёт НОВЫЕ деревья, существующие people/families/trees НЕ трогаются. Коллизия ID → копия записи с новым ID + remap ВСЕХ ссылок (`parent_child`, `families.person_a/b`, `bio_blocks.person_id`, `media.person_id`, `people.tree_id`, `people.photo/photo_alt`, `media.source_path/url`); уникальные ограничения (`families.UNIQUE(person_a,person_b)`) перепроверяются в цели; `meta` не копируется; люди без `tree_id` → одно дерево-сирота; вся вставка — одна транзакция (сбой → откат). Ответ: `{trees, people, families, media, needs_restart: false}`. Desktop: выбор пути (`backup_pick_*`) и импорт (`backup_import_*(path)`) РАЗДЕЛЕНЫ — ConfirmDialog показывает путь до записи. Safety-бэкап — предостережение, не обязателен. | `backup.py` `_additive_copy`, `_copy_source_media`, `_new_id`; `exe_launcher.py` `_DesktopJsApi`; `SettingsDrawer.tsx`; `test_backup.py`, `test_backup_api.py`, `backup_test.mjs` |

---

## 5. Тесты и QA

### 5.1. Юнит-тесты (без сервера и браузера)

Лежат в `frontend-react/tests/*_test.mjs` — **15 файлов**. Запуск (Node ≥ 23.6 — type stripping
для .ts; в `package.json` скрипта `test` нет):

```bash
cd frontend-react
node --test tests/*_test.mjs     # все файлы разом; на 24.12.2026 — 15/15 зелёные
node tests/<name>.mjs            # либо по одному файлу
```

| Файл | Что проверяет |
|------|---------------|
| `mermaidGraph_test.mjs` | генератор mermaid-текста графа (`mermaidGraph.ts`) — **16 проверок**, включая T15 (`familyKinOf`, §4 п.12) |
| `drawer_test.mjs` | чистые хелперы PersonDrawer (`drawerState.ts`), вкл. свойство пола |
| `generations_test.mjs` | поколенческие ряды |
| `graphPath_test.mjs` | BFS-путь между персонами (`graphPath.ts`) |
| `graphSearch_test.mjs` | поиск людей для тулбара графа (`graphSearch.ts`) |
| `mediaNav_test.mjs` | просмотр медиа (`mediaNav.ts`): wrap-around навигация, инлайн-подсписок PDF, «просмотренное» |
| `mediaRotation_test.mjs` | логика ручного поворота фото (`mediaNav.ts`, дельта 20.12.2026) |
| `bioCategories_test.mjs` | таксономия категорий биографии (`bioCategories.ts`) |
| `plural_test.mjs` | русская плюрализация (`plural.ts`) |
| `search_test.mjs` | фильтр списка людей по ФИО (`personFilter.ts`) |
| `viewPrefs_test.mjs` | запоминание вида (`viewPrefs.ts`): round-trip, битые/неизвестные значения, падающее хранилище |
| `token_test.mjs` | security-слой фронта (`api/token.ts` + `resolveMediaUrl`/`isInlinePdf` из `api/media.ts`): Bearer-заголовок, 401 → clearToken + событие, один ретрай при гонке ротации, `?token=` для медиа (дельта 21.12–22.12) |
| `desktopAuth_test.mjs` | мост desktop-автологина (`desktop.ts`): fast path, null/throw, гонка `pywebviewready`, grace/hard-таймауты, пустая строка, Node без window (W10) |
| `tokenHint_test.mjs` | сценарный хинт TokenGate (`tokenHint.ts` + i18n ru/en): приоритет network > file > env > нейтральный, честность про env (W10) |
| `backup_test.mjs` | клиент бэкапа (`backupClient.ts`): парсинг имени из Content-Disposition, treeCounts (people+isolated), desktop-детект backup-методов (`desktop.ts`), i18n-ключи settings.data* (ru/en, паритет плейсхолдеров), wiring секции «Данные» (feat/data-backup, 24.12) |

Тесты эпохи React Flow (`side_test`, `layout_test`, `adapter_test`, `degenerate_layout_test`,
`place_test` во `frontend-react/tests/` и legacy `tests/layout_test.mjs`) удалены вместе с RF
(сверено 20.12.2026).

Бэкенд-юнит (pytest, `tests/`): `test_names_migration.py` — регрессии ФИО-дельты 20.12 (включая
note-only legacy-имя «(урожд. X)» без тела: парсер сохраняет хвост в `name_note`, фикс-раунд №2;
в живой БД note-only записей нет), `test_families_migration.py`, `test_families_rest.py`,
`test_families_mcp.py`, `test_media_rotation.py`; волна feat/data-backup (24.12): `test_db_rename.py`
(legacy-переименование БД), `test_backup.py` (сервис экспорта/импорта, version guard, zip-slip,
safety-бэкап), `test_backup_api.py` (HTTP-эндпоинты /api/backup/*, auth-401, read-only источник).

### 5.2. Smoke-тест бэкенда

`tests/smoke_test.py` — REST-контракт + MCP round-trip (headless, без браузера). Поднимает сервер на
`127.0.0.1:8791` с изолированным временным data-каталогом (`KINLEDGER_DATA_DIR`).

```bash
python tests/smoke_test.py
```

Ждёт: tree — массив people 13 (фильтр сирот), stats.people_count 14 (включая сироту),
health — 14 (БД), `tree_isolated_excluded`.

EXE-гейт: `scripts/ci_smoke.py` (W7) — приёмка собранного `KinLedger.exe` в сервер-режиме
(`KINLEDGER_NO_BROWSER=1`): single-instance пре-чек, изолированный DATA_DIR (прод
`%APPDATA%\KinLedger` не затрагивается), HTTP 200 `/api/meta`, lifecycle-маркер в
launcher.log, чистое убийство PID и освобождение порта. Запускается в CI
(`.github/workflows/ci-smoke.yml`) и локально против `dist/KinLedger.exe`.

### 5.3. QA-гейты (нужны ЖИВЫЕ серверы + браузер)

Гейты лежат в двух папках: `tests/qa/` (playwright 1.65.2, системный Edge headless) и
`frontend-react/tests/qa/` (гейты React-фронта). **Требуют запущенные** vite
(`http://[::1]:5173`, только IPv6; прокси `/api` `/media` → бэкенд `:8770`) и бэкенд.

| Файл | Назначение |
|------|------------|
| `frontend-react/tests/qa/graph_ux_wave1_qa.mjs` | гейт UX графа: связность, дистанции, геометрия пары. Зонд по конструктиву **НЕ мутирует данные**; кейс «пара без пути» BLOCKED by design (демо-дерево связно: создание разобщённой пары = мутация, запрещена зондом) |
| `frontend-react/tests/qa/wave2_p0_qa.mjs` | P0-приёмка UI: desktop/mobile, drawer, ConfirmDialog, печать. Зонд по конструктиву **НЕ мутирует данные**: «Удалить» не жмётся, PATCH только `/api/ui/settings`, правки формы дискардятся, мутации отслеживаются перехватом same-origin запросов |

Прочие QA-гейты (раскладка, зум, тултипы, персистентность вида) — в том же каталоге.

Запуск (нужны живой бэкенд + vite): `cd frontend-react/tests/qa && npm ci && node graph_ux_wave1_qa.mjs`.
Exit 0 — все проверки passed, иначе 1.

---

## 6. Известные открытые хвосты

### 6.1. T9 в `place_test.mjs` (предсуществующий)

**Симптом (проверено прогоном 13.12.2026):** `place_test` — 14/15, **T9 FAIL**:
`buildGraph(124,14) + createPlacementState + runPlacementOptimizer` даёт `before=2`, а тест ждёт
`before=0, after=0, no-op`. Остальные наборы (side/generations/layout/adapter/drawer/degenerate) — зелёные.

**Причина:** B-08 пост-проход (обход вертикальных осей) сидит **внутри `computeLayout`**, а T9 ожидает
чистую равномерную grid-сетку без нарушений. B-08 должен жить в `applyPlacement`
**после** `runPlacementOptimizer`; перенос — отдельная задача (в рамках этого документарного прогона не чинить).
Контекст: коммиты `b491a70` (WIP B-08), `b486eee` (перепин V7 под B-06).

> **Отметка 20.12.2026:** хвост фактически закрыт удалением — `place_test.mjs` (и весь набор RF-эпохи)
> удалён вместе с React Flow при миграции на mermaid (сверено 20.12, см. §5.1); перезапускать T9 не на чем.

### 6.2. Сиротские spouse-строки (решение НЕ принято)

Строки `spouse` без FK переживают удаление человека (§2.3). Фронт их терпит (адаптер пропускает),
но в БД накапливается мусор. **Решение не принято:** добавить FK `ON DELETE CASCADE` / явная зачистка
в `delete_person_row` / фильтрация в `get_tree` / оставить как есть. Требует решения.
Комментарий «связи … чистятся каскадом» в `api.py` неточен для `spouse` — кандидат на правку.

### 6.3. Каскад зашитых чисел в QA-гейтах (+ латентное расхождение 13 vs 14)

QA-скрипты хардкодят много чисел (см. §4 п.9). **Известное латентное расхождение:**
фильтр сирот (§2.4) сократил `/api/tree` до **13** человек (подтверждено `smoke_test`: tree=13),
а часть QA-гейтов всё ещё ждёт **14** (счётчики сида). При прогоне таких гейтов против
отфильтрованного бэкенда они должны **упасть** — это и есть «каскад зашитых чисел».
Перепинка чисел (13/6/11? и узлы/рёбра) — отдельная задача.

---

## 7. Источники

**Код (read-only):**
`familytree/{config,db,models,api,mcp_server,name_parser,ui_settings,seed}.py`, `run.py`,
`familytree_mcp/mcp_supervisor.py`, `frontend-react/src/**`, `frontend-react/package.json`,
`tests/*.py`, `frontend-react/tests/*.mjs`.

**Доки:** `docs/API_CONTRACT.md`, `docs/LAYOUT_REFERENCES.md`.

**Сверка кодом:** `App.tsx` (шапка пайплайна), `components/MermaidGraph.tsx` (ELK_CONFIG,
`__ftLayoutOverrides`, DOM-слушатели union), `src/mermaidGraph.ts` (`familyKinOf`), `styles/app.css`
(специфичность ftUnion/ftCurrent/ftKin), `familytree/db.py` (`families`, `_migrate_families`,
`delete_person_row`), `familytree/api.py` (`get_tree`, `_family_dto`), `familytree/name_parser.py`,
`tests/test_names_migration.py`, `frontend-react/tests/`, `frontend-react/tests/qa/`.

---

*Файл поддерживается в актуальном состоянии; при изменении кода/решений — обновить
соответствующий раздел. Факты без подтверждения кодом помечены «требует уточнения».*