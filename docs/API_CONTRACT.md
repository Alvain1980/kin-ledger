# FamilyTree («Родовое») — API CONTRACT

> **Единый источник истины** по REST API.
> Стек: Python 3.14 + FastAPI + SQLite (метаданные). Порт **8770** (env `KINLEDGER_PORT`, legacy `FAMILYTREE_PORT`), host `127.0.0.1`.
>
> **Имя env-переменных (23.12.2026):** приоритет — `KINLEDGER_*`; старые имена `FAMILYTREE_*` (DATA_DIR/PORT/HOST/TOKEN/PROJECT_DIR) поддержаны как legacy-алиасы с тем же поведением. Все таблицы и примеры ниже используют `KINLEDGER_*`.

## Объекты

### Person
```json
{
  "id": "uuid-строка",
  "name": "str (может быть пустой) — display-строка «Фамилия Имя Отчество (note)», вычисляемая из last_name/first_name/middle_name/name_note (см. «ФИО — дельта 20.12.2026»)",
  "last_name": "str ('' если неизвестна) — фамилия (источник истины)",
  "first_name": "str ('' если неизвестно) — имя (источник истины)",
  "middle_name": "str ('' если неизвестно) — отчество (источник истины)",
  "name_note": "str ('' если нет) — хвостовые пояснения в скобках: «(урожд. Мельникова)», «(фамилия неизвестна)»; девичья фамилия из «(урожд. X)» НЕ является last_name",
  "role": "str",
  "years": "str (например, \"1932 — 2008\")",
  "bio": "str — DEPRECATED (15.12.2026): после миграции всегда \"\"; биография хранится блоками (см. «Блоки биографии»)",
  "gender": "m" | "f" | null,
  "photo": "относительный путь под data/ — с ведущим слэшем («/media/<pid>/x.jpg», форма ответа upload) или без («media/<pid>/x.jpg», форма сида/MCP) — ИЛИ полный http(s) URL ИЛИ null; фронт приводит обе формы в resolveMediaUrl",
  "photo_alt": "str",
  "created_at": "ISO-8601 UTC (…Z)",
  "updated_at": "ISO-8601 UTC (…Z)"
}
```

### Media
```json
{
  "id": "uuid-строка",
  "person_id": "uuid-строка" | null,
  "kind": "photo" | "video" | "text" | "doc" | "link",
  "title": "str",
  "description": "str",
  "url": "готовый: \"/media/…\" либо внешний http(s)",
  "source_path": "путь под data/ (напр. \"media/<pid>/file.jpg\") либо null для внешних ссылок",
  "rotation": "int, градусы ручного поворота (кратные 90: 0/90/180/270); 0 — без поворота",
  "created_at": "ISO-8601 UTC (…Z)"
}
```

### Media в дереве
В `GET /api/tree` каждый элемент `people` — это Person **с дополнительным полем**
`"media": [Media, …]` (пустой список, если медиа нет).

### Tree (макро-уровень «дерево»)
Одна БД → много деревьев (таблицы `trees` + `people.tree_id`). Дерево объединяет
людей; `family_name` в `GET /api/tree` = имя выбранного дерева.
```json
{
  "id": "uuid-строка",
  "name": "str",
  "created_at": "ISO-8601 UTC (…Z)" | null
}
```
- В `GET /api/trees` каждый элемент дополнительно несёт `people_count` — число
  людей этого дерева.

## Эндпоинты

### `GET /api/health`
```json
{"status": "ok", "people_count": 8}
```

### `GET /api/revision`
Дельта 26.12.2026 — автообновление фронта при внешних изменениях.
```json
{"revision": 12}
```
- Монотонная «сигнатура изменений» БД: ЦЕЛОЕ число — счётчик ВСЕХ записей
  (REST, MCP, сид, additive-импорт бэкапа; инкремент в той же транзакции,
  что и запись — `db.bump_revision`). 0, если записей не было. Формат
  зафиксирован в докстринге `db.get_revision` (int; НЕ MAX(updated_at) —
  таймстемпы секундные и немонотонны при удалении строк).
- Маршрут закрыт bearer-токеном (НЕ публичный — публичный только
  `GET /api/meta`; см. «Авторизация»).
- Фронт опрашивает значение (~раз в 5 секунд + одноразово на `window focus`):
  значение изменилось → перезагружает дерево, заметки и список деревьев.
- Паритет MCP: тул `get_revision` (см. раздел «MCP»).

### `GET /api/tree`
Query-параметр (опциональный): `tree_id` — id дерева, которое нужно отдать.
Без `tree_id` → первое дерево (backward-compat).
```json
{
  "family_name": "Семья Волковых",
  "tree_id": "uuid-строка" | null,
  "people": [ Person+media ],
  "isolated": [ Person ],
  "parent_child": [{"parent_id": "…", "child_id": "…"}],
  "families": [ Family ],
  "stats": {"people_count": 8, "generations": 4}
}
```
- `family_name` = имя выбранного дерева (не `meta.family_name`); `tree_id` — id этого дерева.
- Люди и рёбра скоуплены по дереву: в ответ входят только люди `tree_id`, ребро —
  только если оба его конца в этом дереве.
- `families[]` — объекты Family (см. секцию «Семьи (Family)» ниже): id, партнёры
  `a < b` (пара нормализована), период брака, note.
- `stats.generations` = max(gen)+1, где gen выводится из графа родитель→ребёнок
  (gen(p)=0 если родителей нет, иначе 1+max(gen родителей)); цикл в графе не ломает расчёт.
- Порядок `people`: по поколению, затем по имени (стабильно).
- `isolated` — люди БД с нулём рёбер (ни parent_child, ни families). В визуальное
  дерево НЕ входят (решение 12.12.2026: `people` их не содержит), но возвращаются
  отдельно по запросу 13.12.2026 — нужны фронту в списках кандидатов «Мать»/«Отец»
  (пример демо-сида: Смирнов Фёдор Игнатьевич). Структура — PersonWithMedia
  (Person + media[], наравне с `people`, фикс 15.12.2026); порядок тот же,
  что у `people` (поколение, затем имя). Рёбра изолированных не касаются.
  `stats.people_count` включает изолированных (решение владельца 26.12.2026):
  равно полному числу людей дерева = len(people) + len(isolated); паритет с
  COUNT(*) в GET /api/trees и с tree_overview MCP.

### `GET /api/people/{id}`
```json
{
  "person": { Person, "media": [Media] },
  "parents": [ Person ],
  "families": [ Family ],
  "children": [ Person ]
}
```
404, если человека нет.

### `POST /api/people` → 201
Body (JSON):
```json
{
  "name": "str?",
  "last_name": "str?", "first_name": "str?", "middle_name": "str?", "name_note": "str?",
  "role": "str?", "years": "str?", "bio": "str? (DEPRECATED-шорткат: создаёт один блок category=\"legacy\")",
  "gender": "m"|"f"|null?, "photo": "str"|null?, "photo_alt": "str?",
  "parent_ids": ["id", …],
  "child_ids": ["id", …],
  "spouse_id": "id",
  "tree_id": "str?"
}
```
- Необязательные связи (все три — опциональны, по умолчанию отсутствуют):
  - `parent_ids` — каждый указанный id становится **родителем** создаваемого человека
    (строки `parent_child` с `parent_id=указанный`, `child_id=новый`);
  - `child_ids` — создаваемый человек становится **родителем** каждого указанного id
    (строки `parent_child` с `parent_id=новый`, `child_id=указанный`);
  - `spouse_id` — создаёт семью (пара a<b) без дат; даты — через
    `POST /api/people/{id}/families` и `PATCH /api/families/{id}`.
- **Валидация атомарно:** все указанные в `parent_ids`/`child_ids`/`spouse_id` id должны
  существовать, иначе **400** `{"error": "unknown person id: …"}` и человек **НЕ создаётся**
  (связки создаются в той же транзакции, что и человек).
- Дубликаты id в списках игнорируются.
- **Пересечение `parent_ids`/`child_ids` (P1-5, 23.12.2026):** один и тот же id в обоих
  списках → **400** `{"error": "person id in both parent_ids and child_ids: …"}` и человек
  НЕ создаётся (встречные рёбра — цикл в графе).
- `tree_id` — дерево, в которое попадает человек; по умолчанию **первое** дерево.
  Неизвестный `tree_id` → **400**. Связывать людей из разных деревьев нельзя: если
  `parent_ids`/`child_ids`/`spouse_id` указывают на людей из другого дерева —
  **400**, и человек НЕ создаётся.
- **ФИО (дельта 20.12.2026):** валидация — хотя бы одно из (`name`, `last_name`,
  `first_name`) непустое, иначе **422** `{"error": …}`. `name` вместе с любым
  ФИО-полем → **422** (взаимоисключающие, решение ревью 20.12.2026). При передаче
  любого из `last_name`/`first_name`/`middle_name`/`name_note` — merge с
  существующими и пересборка `name` формулой `join_person_name`
  («Фамилия Имя Отчество» + note); при передаче только `name` — legacy-режим:
  `name` сохраняется как передан (порядок слов НЕ нормализуется), поля
  заполняются парсером `familytree/name_parser.py`.
- Ответ — созданный Person.

### `PATCH /api/people/{id}`
Body — произвольный набор полей Person (`name`, `role`, `years`, `bio`, `gender`,
`photo`, `photo_alt`, а также ФИО-поля `last_name`, `first_name`, `middle_name`,
`name_note`; каждое `str`/`"m"|"f"|null`). Ответ — обновлённый Person.
- ФИО (дельта 20.12.2026): при передаче `last_name`/`first_name`/`middle_name`/
  `name_note` — merge с текущими полями и пересборка `name`; при передаче только
  `name` — legacy-режим (name как есть, поля из парсера). Явный `null` в
  ФИО-полях → `""` (очистка поля; прецедент `photo_alt`). `name` вместе с любым
  ФИО-полем → **422** (взаимоисключающие).
- Явный `null` в `name`/`role`/`years` → **422** (P1-3, 23.12.2026): NULL в
  этих колонках ломал сериализацию `GET /api/tree`; отсутствие поля — не null (no-op).
- `bio` DEPRECATED (15.12.2026): если у человека есть блоки → **400**
  `{"error": "bio is deprecated: use bio block endpoints"}`; если блоков нет —
  создаётся один блок category=`legacy`.
404, если человека нет. Пустой body `{}` — no-op, возвращает текущий Person.

### `DELETE /api/people/{id}` → `{"ok": true}`
- Связи (`parent_child`, `families`) и строки `media` удаляются **каскадом**.
- **Файлы медиа удаляются с диска** (P2-10: пути собираются до удаления записи,
  файлы удаляются после коммита транзакции — как в коде `delete_person`).
- 404, если человека нет.

### `POST /api/people/{child_id}/parents` → `{"ok": true}`
Привязывает **существующего** человека как родителя **существующего** человека
(ребро `parent_child`).
Body (JSON):
```json
{"parent_id": "id"}
```
- Валидация (по порядку):
  - `child_id` не существует → **404**;
  - `parent_id` не существует → **400** `{"error": "unknown person id: …"}`;
  - `parent_id == child_id` → **400** `{"error": "cannot be own parent"}`;
  - **цикл**: `parent_id` является потомком `child_id` (обход графа родитель→ребёнок
    вниз от `child_id` через детей) → **400** `{"error": "cycle detected: parent is a descendant"}`.
  - **cross-tree**: родитель и ребёнок в разных деревьях → **400** `{"error": "cross-tree link not allowed: …"}`.
  - Все проверки — общий валидатор `db.validate_parent_child`; **паритет (P1-5,
    23.12.2026):** MCP `add_relationship(type='parent_child')` выполняет те же
    проверки (до этого MCP создавал self-loop/циклы/cross-tree рёбра молча).
- Если ребро `parent_child(parent_id, child_id)` уже есть — идемпотентный no-op,
  ответ `{"ok": true}`.
- Иначе ребро создаётся; ответ `{"ok": true, "parent_id": "…", "child_id": "…"}`.

### `DELETE /api/people/{child_id}/parents/{parent_id}` → `{"ok": true}`
Снимает ребро родитель↔ребёнок.
- `child_id` не существует → **404**; `parent_id` не существует → **404**.
- Ребра нет — идемпотентный no-op: ответ `{"ok": true}` (не 404).

### `POST /api/people/{person_id}/families` → Family
Создаёт семью (брачный союз) с периодом — дельта контракта 18.12.2026.
Паритет с MCP `add_family`: REST/UI может женить двух существующих и сразу
задать период. Body (JSON):
```json
{"person_b": "id", "marriage_date": "str?", "end_date": "str?", "end_reason": "''|'divorce'|'death'|'other'?", "note": "str?", "marriage_order_a": "int?", "marriage_order_b": "int?"}
```
- Валидация (по порядку, по образцу прежних spouses-роутов):
  - `person_id` не существует → **404**;
  - `person_b` не существует → **400** `{"error": "unknown person id: …"}`;
  - `person_b == person_id` → **400** `{"error": "cannot be own spouse"}`;
  - **cross-tree**: супруг в другом дереве → **400** `{"error": "cross-tree link not allowed: …"}`;
  - **marriage_order_a** / **marriage_order_b** передано и < 1 (0, отрицательное) → **400** `{"error": "marriage_order_a must be >= 1 (null means unknown), got: …"}` — сообщение упоминает конкретное поле (a или b).
- Идемпотентно по паре: если семья уже есть — возвращается как есть (даты и номер не затираются).
- Даты — свободный текст как есть: `marriage_date` — заключение брака; `end_date` —
  развод или смерть одного из супругов (по `end_reason`). `note` — пометки
  («год предварительный», годовщина и пр.).
- `marriage_order_a` / `marriage_order_b` — ПЕРСОННЫЕ порядковые номера брака
  (целое ≥ 1): номер задаётся для КАЖДОГО человека связи раздельно — у
  супругов может различаться (для одного 1-й брак, для другого 3-й);
  отсутствует/null — неизвестен (NULL). Номера привязаны к нормализованной
  паре (person_a / person_b, a < b).
- Ответ — созданный/существующий Family.

### `PATCH /api/families/{family_id}` → Family
Body — произвольный набор полей Family (`marriage_date`, `end_date`, `end_reason`,
`note` — строки; `marriage_order_a`/`marriage_order_b` — целое ≥ 1 при явной
передаче, иначе 400 с упоминанием конкретного поля).
Частичное обновление: неуказанные поля не трогаются; явный
`marriage_order_a: null` (или `marriage_order_b: null`) поле также не трогает
(None-семантика PATCH; сброс в «неизвестен» не поддерживается). Поля
НЕЗАВИСИМЫ: null у одного не влияет на другой. 404, если семьи нет.

### `DELETE /api/families/{family_id}` → `{"ok": true}`
Удаляет семью. 404, если семьи нет.

### Роуты spouses — УДАЛЕНЫ (18.12.2026)
`POST /api/people/{id}/spouses` и `DELETE /api/people/{id}/spouses/{spouse_id}`
заменены families-роутами. MCP-алиасы `add_relationship(type='spouse')` /
`remove_relationship(type='spouse')` сохранены, но работают без дат — период
задаётся только family-тулами/family-роутами.

### `POST /api/people/{id}/media` → 201 (multipart/form-data)
- Поле `file` — файл (обязательное).
- Поля формы (опциональные): `title`, `description`, `kind`.
- `kind` авто-определяется по расширению файла, если не передан явно:
  `jpg/jpeg/png/webp/gif → photo`, `mp4/webm/mov → video`, `txt/md → text`, прочее → `doc`.
- Файл сохраняется в `data/media/<person_id>/<uuid>_<имя>`.
- В БД — только `source_path` (относительный путь под `data/`) и готовый `url` `"/media/…"`.
- **`person.photo` не трогается.**
- 404, если человека нет; 400, если файл пустой.

### `POST /api/people/{id}/media/link` → 201
Body (JSON):
```json
{"url_or_path": "str", "kind": "str?", "title": "str?", "description": "str?"}
```
- `url_or_path` — локальный путь (файл **копируется** в `data/media/<person_id>/`)
  либо URL `http(s)://…` (сохраняется **как есть**, `source_path=null`,
  `kind` по умолчанию `"link"`).
- Ответ — созданный Media. 404 — человек не найден; 400 — файл не найден / строка пуста.

### `DELETE /api/media/{id}` → `{"ok": true}`
- Удаляет строку из `media`; если `source_path` указывает на файл под `data/` —
  **файл удаляется с диска**. Внешние URL не трогаются.
- 404, если медиа нет.

### `PATCH /api/media/{id}` → Media
Body (JSON):
```json
{"kind": "str?", "title": "str?", "description": "str?", "rotation": "int?"}
```
- Частичное обновление метаданных; None-поля не трогаются. Файл не меняется
  (`source_path`/`url` неизменны).
- Невалидный `kind` — 422 (валидация `MediaPatch`); 404 — строки нет.
- `rotation` — ручной поворот в градусах, кратные 90; не кратное 90 — 422.
  Отрицательные значения допустимы и нормализуются в `[0, 360)`
  (напр. `-90` → 270). В БД хранится нормализованное значение.

### `PATCH /api/family`
```json
{"family_name": "str"}   →   {"family_name": "str"}
```
Сохраняет имя семьи в `meta` И переименовывает **первое** дерево (backward-compat:
старый контракт писал только `meta.family_name`). Переименование конкретного
дерева — `PATCH /api/trees/{id}`.

### Деревья (макро-уровень)
#### `GET /api/trees`
Список всех деревьев (порядок — по creation).
```json
{
  "trees": [
    {"id": "…", "name": "Ивановы — Кузнецовы", "created_at": "…Z", "people_count": 14}
  ]
}
```
#### `POST /api/trees` → 201
Body (JSON): `{"name": "str"}`. Пустое имя → **400**. Ответ — созданное дерево `Tree`.
#### `PATCH /api/trees/{id}`
Body (JSON): `{"name": "str"}`. Переименовывает дерево; ответ — обновлённое `Tree`.
404, если дерева нет.
#### `DELETE /api/trees/{id}` → `{"ok": true}`
Удаляет дерево **вместе со всеми людьми этого дерева** (и их связями, и media-строками;
families числятся явно — у них нет FK-каскада). 404, если дерева нет.

#### `GET /api/trees/{id}/notes` → `{"notes": "str"}` и `PUT /api/trees/{id}/notes`
Заметки дерева (фича «Заметки», 25.12.2026): per-tree заметки, у каждого дерева свои
заметки; хранение — колонка `trees.notes` (идемпотентная миграция `_migrate_tree_notes`,
образец — `families.note`). С 25.12.2026 заметки — **HTML** (WYSIWYG-редактор):
сервер хранит и возвращает непрозрачную строку, политика доверия контента —
полностью на клиенте.
- `GET` — HTML-строка заметок дерева (`""`, если заметок нет). 404, если дерева нет.
- `PUT` body (JSON): `{"notes": "str"}` — полная замена HTML-строки (пустая строка —
  легальное состояние «заметок нет»). Ответ — `{"notes": "str"}` (принятая строка).
  404, если дерева нет; 422 — `notes` отсутствует или не строка.
- Санитизация (allowlist тегов/атрибутов, `frontend-react/src/notesHtml.ts`) — на
  клиенте: при загрузке (legacy-миграция обычного текста → HTML), при вставке/drop
  из буфера и защитно при сохранении. Legacy-заметки из обычного текста мигрируют
  на клиенте при загрузке в редактор (эскейп + переводы строк → `<br>`).

### `GET /api/ui/settings` и `PATCH /api/ui/settings`
Настройки интерфейса, хранятся в `meta` (ключ `ui.settings`), всегда полный объект:
```json
{"theme": "dark|light", "circle_size": 124, "font_size": 14, "texture_opacity": 1.0,
 "font_family": "sans", "mcp_enabled": false}
```
- `theme` — палитра: `dark` (тёмная, по умолчанию) / `light`.
- `circle_size` — диаметр кружка, px (80–200); от него же масштабируются зазоры layout.
- `font_size` — размер подписей узлов, px (12–20).
- `texture_opacity` — сила процедурной текстуры фона (0–1).
- `font_family` — UI-шрифт: `sans` (по умолчанию) / `serif` / `round`; применяется
  фронтендом через CSS-переменную `--font-ui` (входит в FRONTEND_APPLIED).
- `mcp_enabled` — рубильник MCP (по умолчанию `false`, включается явно); **не** CSS-настройка, в
  FRONTEND_APPLIED не входит. Гейт живёт в `_McpMount.__call__` и читает настройку
  на **каждый запрос** без кеша: при `false` точный `/mcp` и все подпути `/mcp/...`
  отвечают **403** с телом `{"detail": "MCP отключён в настройках интерфейса"}` —
  единственное исключение из контракта `{"error": …}` (сырой ASGI-ответ в обход
  хендлеров); websocket закрывается без accept, код **1008**. Переключение работает
  на лету, без рестарта; уже открытый SSE-стрим доживёт до реконнекта.
- PATCH — частичный: любое подмножество ключей. Неизвестный ключ → **400**,
  значение вне диапазона/недопустимое → **422**.

### `GET /media/{path:path}`
Раздача файлов из `data/media/` (mime по расширению, Range не обязателен).
404 — файла нет (или путь вне `data/` — защита от traversal).

### Корень `GET /`
- Отдаёт `frontend-react/dist/index.html` (сборка React+Vite+mermaid раздаётся FastAPI).
- Если dist нет — JSON-заглушка: `{"app": "familytree-api", "status": "ok"}`.

## Ошибки
Все ошибки — JSON `{"error": "…"}`:
- **404** — человек/медиа/файл/дерево не найдены, неизвестный маршрут.
- **400** — неизвестный id в связях, пустой файл, несуществующий локальный путь,
  попытка сделать человека собственным родителем или его потомком (цикл);
  неизвестный `tree_id`; попытка связать людей из разных деревьев.
- **422** — неверное тело запроса (валидация): `{"error": "поле: сообщение; …"}`.
- Исключение: гейт `mcp_enabled=false` на `/mcp` отдаёт **403** с `{"detail": …}`
  (см. «Настройки интерфейса») — это не REST-ошибка, а отказ самого MCP-монта.

## MCP
MCP-сервер «familytree» (FastMCP, mcp SDK) смонтирован в этом же приложении на
**`/mcp`** (streamable HTTP). Инструменты (26):
`tree_overview(tree_id?)`, `list_people(query?, tree_id?)`, `get_person(id_or_name)` (в карточке — поля
`blocks`, `families`), `get_tree_structure(tree_id?)`,
`add_person(name?, role?, years?, bio?, gender?, parent_ids?[], spouse_id?, last_name?, first_name?, middle_name?, name_note?, tree_id?)` — нужно хотя бы одно из name/last_name/first_name (иначе в ответе `{"error": …}`, человек не создаётся),
`add_family(person_id, person_b, marriage_date?, end_date?, end_reason?, note?, marriage_order_a?, marriage_order_b?)`,
`update_family(family_id, marriage_date?, end_date?, end_reason?, note?, marriage_order_a?, marriage_order_b?)`,
`remove_family(family_id)`,
`update_person(id, …поля, включая last_name/first_name/middle_name/name_note)`, `delete_person(id)`, `add_relationship(a_id, b_id, type)`,
`remove_relationship(a_id, b_id, type)`, `attach_media(person_id, source, kind?, title?, description?)`,
`list_media(person_id)`, `delete_media(person_id, media_id)`, `update_media(media_id, kind?, title?, description?, rotation?)`,
`set_avatar(person_id, source)`,
`set_family_name(name)`,
`get_tree_notes(tree_id?)`, `set_tree_notes(notes, tree_id?)`,
`get_ui_settings()`, `update_ui_settings(patch_json)`,
`add_bio_block(id_or_name, category, text, ord?)`, `update_bio_block(block_id, category?, text?, ord?)`,
`delete_bio_block(block_id)`,
`get_revision()` — монотонная сигнатура изменений БД (целое число — счётчик
всех записей; паритет REST `GET /api/revision`, дельта 26.12.2026); фронтовое
автообновление.
`type` связи: `"parent_child"` (a=родитель, b=ребёнок) или `"spouse"` (алиас
`add_family`/`remove_family` без дат).
`source` медиа/аватара — локальный путь (копируется в `data/media/<pid>/`) или URL.
Инструменты возвращают структурированный JSON-текст.

**`tree_id` (директива владельца 25.12.2026):** tree-уровневые тулы
(`tree_overview`, `list_people`, `get_tree_structure`, `add_person`,
`get_tree_notes`, `set_tree_notes`) принимают необязательный `tree_id`. Пусто →
берётся первое дерево; если в БД НЕСКОЛЬКО деревьев — `tree_id` обязателен:
пропуск возвращает ошибку со списком деревьев (id + имя), первое дерево НЕ
угадывается. Люди, поколения, семьи и заметки скоупятся по одному дереву;
поиск `list_people(query)` фильтруется по `tree_id` на уровне SQL. Per-person
тулы (`get_person`/`update_person`/`delete_person`, медиа, био, семьи, связи)
`tree_id` не требуют — id человека глобально уникален.

## Данные
- `data/kinledger.db` — SQLite (WAL), только метаданные; BLOB нет.
- Имя файла БД переименовано 24.12.2026: `familytree.db` → `kinledger.db`.
  Установки v0.1.0–0.2.0: при первой инициализации старый файл автоматически
  переименовывается (данные сохраняются); если лежат оба — используется
  `kinledger.db`, старый не трогается и не удаляется.
- Таблицы: `people` (с `tree_id`), `trees`, `parent_child`, `families`, `media`, `meta`.
  Таблица `spouse` удалена 18.12.2026 (идемпотентная миграция spouse→families
  с бэкапом в `data/backups/`).
  Одна БД → много деревьев; человек принадлежит одному дереву (`people.tree_id`).
- `data/media/<person_id>/` — файлы медиа.
- Авто-сид демо-семьи «Ивановы — Кузнецовы» (14 человек) при первом
  запуске на пустой БД; сид создаёт дефолтное дерево и сажает в него людей.
  Пересев: `python -m familytree.seed --reset`.
- Полный бэкап древа (экспорт/импорт `.kinbackup`) — см. раздел
  «Бэкап (.kinbackup)» в конце файла; инварианты механизма —
  PROJECT_KNOWLEDGE §4 (пп. 17–24).

## Блоки биографии (BioBlock) — дельта 15.12.2026

Биография больше не одно поле `bio`, а упорядоченный набор блоков.
Правило (директива пользователя 15.12.2026): первой (верхней) частью всегда
краткая выжимка; ниже — блоки подробного рассказа, сгруппированные по категориям.
Мотив: правка поля целиком (`update_person`/`PATCH`) рискует потерять всё при
пересборке длинного текста; блочная правка задевает одну строку.

### BioBlock
```json
{
  "id": "uuid-строка",
  "person_id": "uuid-строка",
  "category": "str",
  "ord": "int",
  "text": "str",
  "created_at": "ISO-8601 UTC (…Z)",
  "updated_at": "ISO-8601 UTC (…Z)"
}
```
- `category` — свободная непустая строка. Рекомендуемая таксономия:
  `summary` (выжимка, всегда первая), `life` (факты из жизни), `war` (фронт и
  награды), `stories` (случаи и семейные предания), `documents` (документы и
  источники), `questions` (открытые вопросы и расхождения), `legacy`
  (временная: перенесённый при миграции bio-текст).
- Сортировка: по `ord` возрастанию, затем `created_at`.
- `text` непустой после strip (REST: 422; MCP: ошибка в тексте ответа).
- Каскад: `DELETE /api/people/{id}` удаляет блоки человека.

### Эндпоинты
- `GET /api/people/{id}` — объект Person дополнен полем `"blocks": [BioBlock]`
  (отсортирован). Поле `bio` в ответе сохраняется, но всегда `""`.
- `POST /api/people/{id}/blocks` → 201 BioBlock.
  Body: `{"text": "str" (обязательное), "category": "str?" (default "life"), "ord": "int?" (default max+1)}`.
  404, если человека нет.
- `PATCH /api/blocks/{block_id}` → BioBlock. Body — подмножество
  `{"category"?, "text"?, "ord"?}`. 404, если блока нет; пустой text → 422.
- `DELETE /api/blocks/{block_id}` → `{"ok": true}`; 404, если блока нет.
- `GET /api/tree` блоки НЕ включает (payload остаётся лёгким); карточка UI
  берёт блоки через `GET /api/people/{id}`.

### Миграция (идемпотентная, при инициализации БД)
При инициализации БД: создаётся таблица `bio_blocks`; для каждого человека с
`bio != ''` и нулём блоков создаётся блок `category=legacy, ord=0, text=<bio
дословно>`, затем `people.bio` обнуляется. До первого мигрирующего запуска
копия `data/kinledger.db` сохраняется в `data/backups/kinledger.db.pre-bioblocks-<ts>`.
Повторные запуски — no-op.

### Паритет
Все операции над блоками доступны через REST, MCP-инструменты и UI карточки
(правка category/text/ord, добавление, удаление, переупорядочивание) —
директива 14.12.2026.

## Семьи (Family) — дельта 18.12.2026

Брак — не ребро, а отдельная сущность с периодом и пометкой (решение:
для семей заводить отдельный объект (линк), в котором можно задавать даты).

### Family
```json
{
  "id": "uuid-строка",
  "a": "uuid-строка", "b": "uuid-строка",
  "marriage_date": "str (свободный текст, '' если неизвестна)",
  "end_date": "str ('' если союз не завершён)",
  "end_reason": "''|'divorce'|'death'|'other'",
  "note": "str (напр. «год предварительный»)",
  "marriage_order_a": "int | null (персонный номер брака для person_a, ≥ 1; null — неизвестен)",
  "marriage_order_b": "int | null (персонный номер брака для person_b, ≥ 1; null — неизвестен)",
  "tree_id": "uuid-строка",
  "created_at": "ISO-8601 UTC (…Z)",
  "updated_at": "ISO-8601 UTC (…Z)"
}
```
- `a < b` (пара нормализована). `marriage_date` — заключение брака; `end_date` —
  развод или смерть одного из супругов (по `end_reason`). Даты — свободный текст
  как есть; правило: дата заполняется только при источнике, год без
  источника не выдумывать (пометка «предварительно» — в `note`).
- `note` — пометки (предварительность даты, годовщина и пр.); в графе не рендерится.
- `marriage_order_a` / `marriage_order_b` — ПЕРСОННЫЕ порядковые номера брака
  (целое ≥ 1; NULL/пусто = неизвестен; 0 и отрицательные не валидны как
  ordinal — 400): номер для person_a и person_b задаётся РАЗДЕЛЬНО — у
  супругов может различаться (требование владельца 26.12.2026).
- Миграция spouse→families (идемпотентная, при инициализации БД): пары переносятся
  с пустыми датами, до мигрирующего запуска копия БД — в `data/backups/`; таблица
  `spouse` удаляется в той же транзакции.
- Атрибуция детей в графе (решение 18.12.2026): ребро ребёнка от узла семьи
  проводится только если ОБА партнёра семьи входят в родительский набор ребёнка;
  иначе — прямые рёбра от каждого родителя.
- Паритет: REST (`POST /api/people/{id}/families`, `PATCH/DELETE /api/families/{id}`),
  MCP (`add_family`/`update_family`/`remove_family`; алиасы `add_relationship`/
  `remove_relationship(type='spouse')` без дат) и UI (секция «Союзы и браки» в
  карточке — редактирование дат, note и порядкового номера брака) — единые данные.

## ФИО (полное имя) — дельта 20.12.2026

Решение владельца (20.12.2026, вариант A): раньше всё ФИО хранилось одним полем
`name` строкой в непостоянном порядке слов (была путаница «Фёдор Игнатьевич
Смирнов» вместо канонического «Смирнов Фёдор Игнатьевич»). Теперь
**источник истины — три поля** `last_name` / `first_name` / `middle_name` плюс
`name_note` (хвостовые пояснения в скобках). Колонка `name` **остаётся** и
содержит вычисляемую display-строку:

```
base = " ".join(stripped-непустые части [last_name, first_name, middle_name])
name = " ".join(непустые из (base, name_note))
```

(реализация — `familytree/name_parser.py:join_person_name`: части stripped,
без ведущих/хвостовых пробелов; если база пуста, а note есть — name = сама
note («(урожд. Мельникова)»), legacy-строка не сохраняется. name пересобирается
при каждой записи, в которой передавались ФИО-поля).

### Правила
- `name_note` — скобочные хвосты: «(урожд. Мельникова)», «(фамилия неизвестна)»,
  «(дочь Елены)». Девичья фамилия из «(урожд. X)» **НЕ** равна `last_name`
  — она живёт в `name_note`.
- **Сортировка** (`ORDER BY name` в `/api/tree`, MCP, списках) — по display-name
  (канон «Фамилия Имя Отчество»); правило не менять.
- **Поиск** (`search_people_rows`, `list_people`, `GET /api/tree?q`): подстрочное
  вхождение в `name` ИЛИ в любое из ФИО-полей, включая `name_note`
  (регистронезависимо, Python-матчинг — LIKE не работает для кириллицы).
- **Миграция** (`_migrate_people_names`, идемпотентная, при `init_db`): ALTER
  TABLE ADD COLUMN под проверкой PRAGMA table_info + parse-backfill строк с
  `name != ''` и пустыми полями. Миграция **НЕ нормализует** порядок слов в
  существующих `name` — только заполняет поля; ambiguous-разборы логируются,
  строки не падают.
- **Парсер** (`familytree/name_parser.py:parse_person_name`): канон «Фамилия
  Имя Отчество»; аномалии порядка слов (отчество не на 3-й позиции) —
  middle = отчество, surname-like слово → last, остаток → first; тех-строки
  (инициалы «А А», «Новый человек», скобки/цифры внутри, generic-заглушки) —
  все поля пустые, вызывающий поля записи не трогает.
- **Legacy-вход** (seed, smoke-тесты, MCP/REST только с `name`): `name`
  сохраняется как передан, поля заполняются парсером. Пересборка `name`
  (нормализация порядка) — **только при явной передаче ФИО-полей**; миграция
  `name` не пересчитывает (только backfill полей из name).
- **Смешанный payload запрещён** (решение ревью 20.12.2026): `name` вместе
  с любым из ФИО-полей в одном запросе → **422** (REST) / `{"error": …}`
  (MCP) — явная ошибка вместо молчаливой потери переданного `name`.
- **Явный null** в PATCH ФИО-полях нормализуется в `""` (прецедент
  `photo_alt`): NULL не уходит в SQL.

### Паритет
REST: `POST/PATCH /api/people` (поля прокидываются через `model_dump(exclude_unset)`;
POST — валидация «хотя бы одно из name/last_name/first_name», иначе 422).
MCP: `add_person` (name стал optional + 4 kwargs, валидация в ответе;
`name` вместе с ФИО-полями → ошибка), `update_person` (+4 kwargs, то же),
`tree_overview` — `by_generation` сохраняет СТАРУЮ форму (поколение →
list[str] имён; ломающее изменение недопустимо, решение ревью 20.12.2026),
плюс новое поле `people_by_generation` (поколение → list[dict] с ФИО-полями);
`get_tree_structure`/`_person_card` отдают новые поля. stdio-прокси
`familytree_mcp/mcp_supervisor.py` — синхронные сигнатуры (директива паритета
14.12.2026). UI (frontend-react) — дельта ФИО сделана: `PersonFeed.tsx` displayName —
в режиме просмотра серверный `person.name` (источник истины display-строки), в режиме
правки — предпросмотр `joinNameFields(fields)` из черновика (`drawerState.ts`, паритет
с `join_person_name`); заголовок `PersonDrawer.tsx` — так же. Тесты расширены:
drawer_test (T1h/T1i — ФИО-дифф и joinNameFields), search_test/graphSearch_test
(T7 — матч по отдельным ФИО-полям, а не только по display-строке name).

---

## Авторизация (security-слой 21.12.2026; дельта 22.12.2026)

Единый bearer-токен на всё: Web UI (REST `/api/*`), раздача медиа (`/media/*`) и MCP (`/mcp`).

### Источник токена

| Сценарий | Токен |
|---|---|
| задан env `KINLEDGER_TOKEN` | env-токен (приоритетный) |
| файл `<DATA_DIR>/token` существует (ручной, сетевой автоген или генерация через настройки) | токен из файла |
| network-режим (HOST не `127.0.0.1`/`localhost`/`::1`), env и файл пусты | автогенерация при старте (`secrets.token_urlsafe(24)`), сохраняется в `<DATA_DIR>/token`; при перезапуске переиспользуется |

Хост задаётся env `KINLEDGER_HOST` (дефолт `127.0.0.1`).

**Presence токена = auth на всех поверхностях, включая localhost** (решение владельца
22.12): задан env ЛИБО существует файл — сервер закрыт везде; ни того, ни другого —
localhost открыт без трения (dev-дефолт). Актуальный токен определяется на каждый
запрос (`config.TokenProvider`, кэш по mtime+size): генерация/ротация/удаление ключа
через настройки или файлом действуют сразу, без рестарта.

### Форма запроса

Для всех закрытых путей заголовок:

```
Authorization: Bearer <token>
```

При отсутствии/неверном токене — **401** и JSON-тело:

```json
{"detail": "auth required"}
```

### Публичные эндпоинты

- **`GET /api/meta`** — без токена. Ответ: `{"network_mode": bool, "auth_required": bool, "token_source": "env"|"file"|null, "version": str}`; auth_required — ЖИВОЙ статус провайдера (env или файл на текущий момент), token_source (W10, 24.12.2026) — источник актуального токена для честных хинтов TokenGate (значение токена НЕ раскрывается — маршрут публичный), version (24.12.2026) — версия приложения из `familytree.__version__` (ЕДИНСТВЕННЫЙ источник версии для UI, блок «О проекте»); фронт использует для TokenGate, network-баннера и отображения версии.
- Статика фронта (`/`, ассеты) — без токена (сам UI не секрет; доступ к данным закрывает auth).

### Управление ключом (дельта 22.12.2026)

Блок «Ключ доступа» в настройках UI (секция «Интеграция») и те же операции по REST:

- **`GET /api/auth/token`** — статус ключа: `{"token": string|null, "source": "env"|"file"|null, "auth_required": bool}`. Закрыт как остальные `/api/*` при включённом auth (вызывающий уже аутентифицирован); при auth-выключенном сервере открыт.
- **`POST /api/auth/token`** — генерация/ротация: `secrets.token_urlsafe(24)` → запись в `<DATA_DIR>/token` → печать в консоль в стиле автогена. Действует live, без рестарта. При заданном env `KINLEDGER_TOKEN` — **409** (env в приоритете, файл игнорируется).
- **`DELETE /api/auth/token`** — удаление файла ключа; env-токен не трогается (статус вернётся с `source: "env"` и значением env-ключа). Возвращает новый статус (форма GET). **В сетевом режиме — 409** («Удаление ключа запрещено в сетевом режиме; используйте ротацию»): инвариант P0-2 (23.12.2026) — открытый режим через Web UI/REST в network-режиме недостижим, только ротация. В localhost-режиме — как прежде: ни env, ни файла — сервер снова открыт.

POST/DELETE защищены тем же auth: при presence токена требуют Bearer, при auth-выключенном
(localhost без токена) открыты — достучаться может только локальный процесс.

### Порядок гейтов /mcp

1. **auth** — нет валидного токена → 401 (ASGI-обёртка `wrap_auth` в `familytree/app.py`, до роутинга).
2. **mcp_enabled** — MCP выключен в настройках UI → 403 `{"detail": "MCP отключён в настройках интерфейса"}` (`_McpMount`).

Порядок зафиксирован: 401 раньше 403.

### Медиа: `?token=`

`<img>`/`<iframe>`/`<video>`/`<a>` не несут заголовок Authorization — для same-origin URL `/media/…` токен передаётся query-параметром `?token=<token>` (принимается `familytree/auth.py`). Для внешних http(s)-URL и `data:` — не передаётся.

### Desktop EXE: автологин через js_api (W10, 24.12.2026)

EXE-режим (`exe_launcher.py`) открывает pywebview-окно на порту **8888**
(`KinLedger.ini` в `%APPDATA%\KinLedger`). Его localStorage-профиль
(`storage_path=DATA_DIR`) отделён от профиля системного браузера, поэтому
токен, введённый в браузере, в окне отсутствует. Чтобы не показывать TokenGate
при первом запуске, фронт запрашивает ключ у launcher'а через in-process мост
pywebview **js_api** — не по HTTP: `GET /api/auth/token` при включённом auth
закрыт protected-декiderом и без токена недостижим (401).

- **Бэкенд-мост:** `exe_launcher._DesktopJsApi.get_token()` →
  `config.TokenProvider().current()[0]`; значение токена не пишется ни в URL,
  ни в консоль, ни в launcher.log; любая ошибка гасится → `null`.
- **Фронт** (`frontend-react/src/desktop.ts`, `getDesktopToken`): 3-канальный
  паттерн готовности — fast path (`window.pywebview.api` уже инжекчен) →
  событие `pywebviewready` → polling `window.pywebview.api` (50 мс); grace
  1500 мс (нет `window.pywebview` = это браузер → `null`), hard-таймаут
  5000 мс; промис всегда резолвится (никогда не реджектится).
- **Сценарий:** токен получен → `setToken` и обычная загрузка; нет токена /
  401 → обычный TokenGate с честным хинтом (`tokenHint.ts`, приоритет
  network > file > env; источник — `token_source` из `/api/meta`).

## Бэкап (.kinbackup) — дельта 24.12.2026

Полный бэкап древа: сервис `familytree/backup.py` (эндпоинты `familytree/api.py`,
десктопный мост `exe_launcher.py`). Формат `.kinbackup` — zip-контейнер:
`manifest.json` (`app_version`, `exported_at`, `counts {people, families,
media_files, media_missing}`, `schema_marker`) + снимок базы (`kinledger.db`)
+ каталог `media/` (относительные пути `media/<person_id>/…`). Медиа попадают
в архив ТОЛЬКО по ссылкам из БД (`media.source_path`, `people.photo`/`photo_alt`;
внешние http(s)-URL отфильтрованы); файлов, отсутствующих на диске, фиксируется
в `counts.media_missing` — экспорт при этом не падает.

### `GET /api/backup/export` → download `.kinbackup`

Ответ — zip-архив с заголовком
`Content-Disposition: attachment; filename="KinLedger-backup-<версия>-<дата>.kinbackup"`.
Снимок БД консистентный (sqlite backup API из свежего соединения — сервер во
время экспорта может работать, запрос не блокируется). Ошибки: 409
`{"error": "database is not initialized yet"}` — БД не инициализирована;
401 без токена.

### `POST /api/backup/import` → добавление деревьев (additive)

Тело: `{"mode": "archive" | "folder", "path": "<путь>"}`.

**Импорт НЕ ЗАМЕНЯЕТ и НЕ удаляет существующие данные** (решение владельца
24.12.2026, ветка feat/import-as-new-tree): деревья источника добавляются в
текущую БД НОВЫМИ деревьями; существующие people/families/trees остаются на
месте. Коллизии ID решаются КОПИЕЙ с новым ID (remap всех ссылок).

- `archive` — `.kinbackup`: version guard (архив новее приложения → 400 с
  сообщением «обновите приложение»; некорректный/пустой `app_version` → 400)
  → распаковка с zip-slip guard (абсолютные пути/буквы дисков/`..` → 400)
  → additive-вставка в СУЩЕСТВУЮЩУЮ схему цели (свежая установка — схема
  инициализируется сама).
- `folder` — папка существующей установки (v0.1.0–0.2.0 или новее): БД ищется
  по порядку `<path>/kinledger.db`, `<path>/data/kinledger.db`,
  `<path>/familytree.db`, `<path>/data/familytree.db` (legacy-имена); источник
  строго READ-ONLY (открывается только копия БД+спутников `-wal`/`-shm` в temp —
  даже read-only открытие WAL-БД создало бы файлы в каталоге источника).

Additive-вставка (обе mode):

- каждое дерево источника становится ОТДЕЛЬНЫМ новым деревом цели; люди без
  `tree_id` (legacy-источник до появления trees) — в одно дерево-сироту;
  `meta` НЕ копируется (глобальные настройки цели);
- коллизия ID (trees/people/families/bio_blocks/media/parent_child) → копия
  записи с НОВЫМ id; все ссылки remap'ятся на новые id
  (`parent_child.parent_id/child_id`, `families.person_a/person_b`,
  `bio_blocks.person_id`, `media.person_id`, `people.tree_id`, `people.photo/
  photo_alt`, `media.source_path/url`); уникальные ограничения
  (`families.UNIQUE(person_a,person_b)`) перепроверяются в цели;
- медиафайлы копируются в `data/media/import-<uuid>/` под НОВЫМИ именами
  (пер-импортный каталог + sanitised basename); копируются ТОЛЬКО файлы, на
  которые есть ссылки из БД источника (тот же инвариант, что у экспорта);
  исходный источник не изменяется;
- safety-бэкап `data/backups/kinledger.db.pre-import-<timestamp>` создаётся
  как предостережение (импорт больше не удаляет данные, бэкап не required);
- вся вставка — в одной транзакции цели: сбой → полный откат, цель остаётся
  как была.

Ответ 200: `{"trees": N, "people": M, "families": K, "media": L,
"needs_restart": false}` — сколько деревьев/людей/семей/медиа-записей
ДОБАВИЛОСЬ. Перезапуск НЕ требуется (аддитивная вставка в существующую
схему; миграции цели не трогаются). Ошибки: 400 `{"error": "…"}` (BackupError,
невалидный mode, пустой path, архив новее версии, невалидный источник);
401 без токена. `KinLedger.ini`, файл токена и config НЕ трогаются.

### `POST /api/backup/inspect` → превью без распаковки

Тело: `{"path": "<путь к .kinbackup>"}`. Ответ 200:
`{"manifest": {…}, "zip_ok": true, "archive": "<путь>"}` — манифест + проверка
целостности zip (`testzip`, CRC всех файлов) БЕЗ полной распаковки; для превью
«сейчас N → добавится M» в UI (текущие counts берутся из `GET /api/tree`:
люди = `people` + `isolated`, семьи = `families`). Ошибки: 400 (файл не найден,
не zip, нет `manifest.json`, битый JSON/нет `counts`); 401 без токена.

### Desktop js_api (exe_launcher) — нативные диалоги + подтверждение

EXE-режим: те же операции через `window.pywebview.create_file_dialog`
(pywebview 6.2.1: SAVE_DIALOG / OPEN_DIALOG / FOLDER_DIALOG; `file_types` —
список СТРОК формата `'desc (*.ext)'`, НЕ кортежи — `parse_file_type` парсит
regex'ом строку). Методы `_DesktopJsApi` доступны фронту как
`window.pywebview.api.*`:

- `backup_export()` — SAVE-диалог (`*.kinbackup`, `save_filename` =
  `KinLedger-backup-<версия>-<дата>.kinbackup`) → `build_export` в выбранный
  путь → `{"ok": true, "path": "…", "manifest": {…}}`;
- `backup_pick_archive()` — OPEN-диалог `*.kinbackup` →
  `{"ok": true, "path": "…"}` (только ВЫБОР пути);
- `backup_pick_folder()` — FOLDER-диалог → `{"ok": true, "path": "…"}`;
- `backup_import_archive(path)` / `backup_import_folder(path)` — ADDITIVE-
  импорт по ГОТОВОМУ пути (выбор пути и импорт РАЗДЕЛЕНЫ: ConfirmDialog
  показывает путь источника до записи в БД) →
  `{"ok": true, "trees": N, "people": M, "families": K, "media": L,
  "needs_restart": false}`.

Ошибки: `{"ok": false, "error": "…"}`; ОТМЕНА ДИАЛОГА —
`{"ok": false, "cancelled": true}` (НЕ ошибка; UI трактует тихо, без тоста).
Методы не бросают наружу (контракт `_DesktopJsApi`: ошибки логируются и
возвращаются dict'ом). `needs_restart` передаётся фронту как есть (теперь
всегда false — сообщение о перезапуске не показывается).
