# Changelog

All notable changes to **Kin Ledger** («Родовое») are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Кнопка «+ Ребёнок» на карточке союза** (26.12.2026): в header-actions
  UnionCard (режим просмотра) создаёт ребёнка ЭТОГО союза — POST /api/people
  с `parent_ids=[a, b]` и `tree_id` текущего дерева; имя-заглушка
  «Новый родственник» — конвенция `drawerState.relativePayloads` (заглушки —
  данные, не локализация); после успеха карточка союза закрывается ДО
  перезапроса дерева (правило «одна правая панель»), дровер открывается на
  ребёнке, тост `unionCard.childAdded`; busy-guard — state (`disabled`) +
  синхронный ref (`pendingRef`): синхронный двойной диспатч в один тик больше
  не создаёт двух персон (qa 26.12 A3). Тот же ref-гард зеркален в
  PersonDrawer.handleAddRelative («+ Родитель/+ Супруг/+ Ребёнок» — там
  гарда не было вовсе).
- **Union side card from graph click + splitter** (26.12.2026): clicking a
  union (marriage) node in the family tree graph now opens a side card for
  that union (`frontend-react/src/components/UnionCard.tsx`) — spouse names
  (buttons opening the person drawer), marriage/end dates, end reason,
  per-spouse marriage order numbers and a note. Edit mode saves via PATCH
  `/api/families/{id}` with ONLY changed fields (the project's PATCH
  semantics); integer >= 1 validation for the order numbers toasts
  `drawer.marriageOrderInvalid`; the Save button stays disabled while values
  are equal. Re-clicking the same node closes the card, another node switches
  to it; the spouse/children highlight (20.12.2026) works as before. Between
  the graph and the card sits a draggable splitter (280–720 px, keyboard
  arrows ±16 px, width persisted in localStorage as
  `familytree.union-card-width`); when the card opens the graph refits to the
  new viewport (ResizeObserver → the existing fitView, gated so the
  PersonDrawer behaviour D2 is untouched). On mobile the card is a
  full-screen sheet (M2 pattern). Shared union helpers (`unionDraftFrom`,
  `unionDirty`, `orderDirty`, `parseMarriageOrder`, `END_REASONS`) moved to
  `drawerState.ts` and are covered by `drawer_test.mjs` (T12, 64/64 PASS);
  i18n keys `unionCard.title`/`unionCard.resize` added to ru/en. API
  unchanged; version NOT bumped.

- **Frontend auto-refresh on external changes** (26.12.2026): the UI no longer
  needs a manual page reload to see data changed through REST or MCP by another
  client. New endpoint `GET /api/revision` returns a monotonic integer signature
  of ALL database writes — a counter incremented inside the same transaction as
  the write (`db.bump_revision` in `get_db`; REST, MCP, seed and additive
  backup import all covered; `db.get_revision` reads it). The React frontend
  polls it (~every 5 s + a one-shot check on `window focus`): when the value
  changes it reloads the tree, the notes (only a clean editor — unsaved local
  text is kept; a refresh skipped while the editor is dirty is re-applied once
  the editor becomes clean) and the tree list. MCP parity: `get_revision` tool (proxied by
  the MCP supervisor). New frontend module `frontend-react/src/api/revision.ts`
  (+ `tests/revision_test.mjs`, pure comparison logic); backend tests in
  `tests/test_revision.py`. Version NOT bumped.

- **person_id badge with copy-to-clipboard** (26.12.2026): the person card
  header (PersonFeed) and the very top of the PersonDrawer panel now show the
  full person UUID in monospace with a copy button (shared `PersonIdBadge`).
  The clipboard receives exactly `"person_id": "<value>"` (double quotes
  around key and value, comma+space, no braces). Copying goes through
  `frontend-react/src/clipboard.ts` (navigator.clipboard.writeText with a
  textarea/execCommand fallback); the «Скопировано» feedback lasts ~1.5 s,
  its timer is cleared on unmount and the feedback resets when the selected
  person changes. New `tests/copyPersonId_test.mjs` asserts the exact buffer
  format; i18n keys `common.copy`/`common.copied` in ru/en.

- **Marriage editor: dates + per-person order numbers** (26.12.2026): the
  «Союзы и браки» section of PersonDrawer edits `marriage_date`/`end_date`
  (free text) and per-person marriage order numbers — `marriage_order_a` /
  `marriage_order_b` (integer >= 1 each; null/absent = unknown): the ordinal
  is set for EVERY person of the union separately — one spouse's 1st marriage,
  the other's 3rd. Backend: `families.marriage_order_a`/`_b` columns
  (idempotent migration `_ensure_family_marriage_orders`; an older single
  `marriage_order` column from previous builds is renamed to `_a`),
  `FamilyCreate`/`FamilyUpdate`/`FamilyPair` models, POST/PATCH families
  routes (explicit 0 or negative → 400 naming the field; unset/null in PATCH
  leaves each field untouched, independently), MCP parity
  (`add_family`/`update_family` + supervisor proxy). Frontend: `Family` type +
  drawer editor with TWO numeric inputs — own order and spouse's order (labels
  carry the person names from family data via the `{name}` placeholder) —
  wired to `PATCH /api/families/{id}`; i18n keys `drawer.marriageOrderFor`,
  `drawer.marriageOrderPh`, `drawer.marriageOrderInvalid` in ru/en. Tests:
  `tests/test_families_rest.py` (round-trip of both fields, unset/null
  behaviour per field, invalid 400 for each field) and
  `tests/test_families_mcp.py`.

- **F5 hotkey forces a frontend refresh** (26.12.2026): in the pywebview
  desktop window F5 is not bound to a native page reload, and direct SQL
  edits (outside the backend) do not bump the revision counter, so the
  auto-refresh never notices them. F5 now runs the same triplet as a polling
  hit — tree (graph), notes and tree list — with a confirmation toast
  (`app.refreshed` in ru/en); `preventDefault` replaces the browser's native
  reload with the in-app one (view and selection survive), while modifier
  combinations (Ctrl+F5 hard reload) stay native.

- **Ответы MCP-муитаций дополняются трейлером пост-чтения** (26.12.2026):
  успешные мутационные вызовы через supervisor (`familytree_mcp/mcp_supervisor.py`)
  получают в конец блок `--- post-read (revision N) ---`: пост-чтение изменённой
  сущности через существующие read-тулы (персоны → `get_person`, заметки дерева
  → `get_tree_notes`; семейным тулам честная пометка, что read-тулы семьи нет) и
  текущий счётчик ревизии — доказательство, что UI перерисуется поллингом за ≤5с.
  Формат ответа мутации не меняется; при ошибке мутации ответ возвращается как
  есть (пост-чтение и revision при провале НЕ вызываются), а сбой пост-чтения
  или revision ответ не ломает — только пометка в трейлере. Признак успеха
  структурный: isError=False плюс отсутствие JSON-ключа "error" (бэкенд
  логику ошибки отдаёт обычным ответом). Тесты:
  `tests/test_mcp_supervisor_trailer.py` (82 теста: формат, ветки ошибок,
  типо-зависимый маппинг связей (parent_child → ребёнок, spouse → партнёр),
  UUID из ответа мутации для person-тулов, ветки разбора revision).
  Трейлер покрывает ВСЕ 18 мутационных тулов (директива без исключений):
  bio-блоки — add/update пост-читают карточку персоны (person_id из
  аргументов/ответа), delete — честная пометка (ответ бэкенда не содержит
  person_id); `update_ui_settings` — пометка «post-read не нужен: ответ
  уже содержит полный набор настроек».

### Changed

- **Компактный вид years для death-only записей** (27.12.2026): у людей,
  у которых в `years` только дата смерти, префикс «ум.» на всех поверхностях
  отображения заменяется ведущим дефисом: «ум. 1936» → «-1936»,
  «ум. 2026 (осень)» → «-2026 (осень)». Покрыты: метка mermaid-узла (LR
  «Имя -1936», TD-строка «-1936», без скобок и «†» — раньше одна 4-значная
  группа годов давала «Имя (1936)» и год смерти выглядел годом рождения),
  aria-label и тултип узлов, результаты поиска, список DataScreen, шапка
  PersonFeed, view-режим PersonDrawer. Чистый модуль
  `frontend-react/src/yearsDisplay.ts` (`displayYears` + предикат
  `isDeathOnly` — единый источник истины) и `tests/yearsDisplay_test.mjs`
  (17 кейсов); поля редактирования и БД хранят исходную строку «ум. …».
  Диапазоны («1949 — 29.03.2005») и birth-only («род. 1939») не меняются.
  Version NOT bumped.
- **Single right-hand panel: person card and union card are mutually
  exclusive** (26.12.2026): clicking a union node in the graph now closes the
  person drawer, and clicking a person node closes the union card (the spouse
  button inside the union card closes it too): the right-hand side shows
  exactly one panel — the one of the active block (owner's rule 26.12).
  Accompanying ResizeObserver guard rule 4: the tail of the neighbouring
  column's width animation after a presence toggle (drawer exit, 280ms) no
  longer refits the graph — within the `ANIM_TAIL_MS` (400ms) window after a
  toggle the owner's zoom is preserved on person→union (qa 26.12: before the
  fix the zoom reset to fit on every animation frame).

### Fixed

- **Масштаб графа больше не слетает при data-перерисовках** (26.12.2026):
  render-эффект MermaidGraph звал безусловный `fitView()` после каждого
  `mermaid.render` — любой live-save PersonDrawer (debounce 500 мс), поллинг
  ревизии и F5 сбрасывали зум/пан владельца. Правило: fit принадлежит только
  первому рендеру, смене дерева (`viewEstablishedRef`/`lastTreeIdRef`),
  явной кнопке «Вписать» и layout-рефитам RO-гарда; любая пользовательская
  зум/пан-операция (колесо, +/−, пан-драг, «100%», прыжок поиска) помечает
  вид «своим» — он переживает live-save, поллинг и F5 бит-в-бит (qa 26.12:
  три правки поля, F5 и внешний POST при scale 0.500001).
- **NULL в TEXT-колонках people больше не роняет GET /api/tree** (26.12.2026):
  латентный баг — старая схема допускала NULL в колонках, которые pydantic-
  модель Person объявляет str, и один ряд с NULL давал 500 на всём дереве.
  Штатный путь бэкенда всегда пишет '', но прямой SQL/импорт NULL создать мог.
  Защита на уровне БД: NOT NULL в схеме + миграция `_ensure_people_not_null`
  (backfill NULL→'' и rebuild таблицы для старых БД); прямой INSERT/UPDATE с
  NULL в этих колонках теперь падает с IntegrityError. Строгий тест:
  tests/test_people_not_null.py.
- **stats.people_count включает изолированных людей** (26.12.2026, решение
  владельца): человек без рёбер всё равно человек дерева — его видят в ленте
  «Данные», и шапка «N чел.» больше не скрывает таких.
- **Parity MCP-supervisor'а: `update_media` принимает `rotation`**
  (26.12.2026): у бэкенд-тула есть параметр ручного поворота фото (кратные
  90; отрицательные нормализуются бэкендом в [0, 360)), в сигнатуре
  supervisor'а его не было — pre-existing расхождение REST↔MCP. Параметр
  проксируется в бэкенд (None — не трогать), тесты: проксирование rotation
  и «None-поля не попадают в args».

## [0.3.1] - 2026-12-25

### Added

- **Per-tree notes («Заметки»)**: the topbar view toggle gains a third mode —
  «Заметки»/«Notes» — a text editor for the current tree's notes. Notes are
  stored per tree in the `trees.notes` column (idempotent migration
  `_migrate_tree_notes`, following the `families.note` pattern) and exposed via
  `GET /api/trees/{id}/notes` and `PUT /api/trees/{id}/notes` (404 for an
  unknown tree; full replacement — an empty string is a legal state). The editor
  saves on button click and auto-saves after an 800 ms debounce; switching trees
  flushes unsaved text to the previous tree and reloads notes for the new one.
  The selected view persists in `localStorage` (`ft.view` now accepts `notes`).
  i18n: `app.viewNotes` + `notes.*` keys in ru/en.

- **WYSIWYG notes editing** (owner decision, 25.12.2026): the notes editor is now
  a rich-text editor — `contenteditable` + a formatting panel (bold, italic,
  underline, strikethrough, bulleted/numbered lists, headings H1–H3, links,
  blockquotes); buttons reflect the state at the cursor/selection point
  (`queryCommandState` on `selectionchange`). Notes are stored as HTML strings in
  `trees.notes`; the API contract is unchanged (GET/PUT still exchange a plain
  string). A client-side allowlist sanitizer (`frontend-react/src/notesHtml.ts`)
  guards loading, paste/drop and saving (script/style/iframe/object/embed/img,
  `on*` handlers, `javascript:`/`data:` URLs are stripped). Legacy plain-text
  notes migrate on load (escaping + `\n` → `<br>`). i18n: new `notes.*` keys in
  ru/en.

- **MCP notes tools**: `get_tree_notes` / `set_tree_notes` expose the per-tree
  notes to AI agents (parity with the REST `GET/PUT /api/trees/{id}/notes`);
  the MCP supervisor proxies them to the backend.

### Changed

- **CI runs the test suite** (review P2-5): `ci-smoke.yml` gains a `tests` job
  (pytest + `node --test tests/*.mjs` + `tsc --noEmit`) alongside the existing
  EXE build/smoke — previously CI only built and smoke-tested the executable.

- **MCP tree-aware tools** (owner directive, 25.12.2026): the tree-level tools
  (`tree_overview`, `list_people`, `get_tree_structure`, `add_person`,
  `get_tree_notes`, `set_tree_notes`) now accept an optional `tree_id`. Empty →
  the first tree; if the database has several trees, `tree_id` is required —
  omitting it returns an error listing the available trees (id + name) instead
  of guessing the first. People, generations, families and notes are scoped to
  one tree; `list_people` search (`query`) is scoped by `tree_id` at the SQL
  level. The MCP supervisor proxies `tree_id` through to the backend. Per-person
  tools are unchanged (a person id is globally unique).

### Fixed

- **Notes editor frame no longer overflows horizontally** (bug, 25.12.2026): the
  project had zero `box-sizing` declarations — the default content-box +
  `width: 100%` + padding/border made the editor wider than its container by the
  padding+border amount (~14px) at any window size. Added a global reset
  `*, *::before, *::after { box-sizing: border-box; }` (plus an explicit
  `box-sizing` on `.notes-editor`); other form fields now fit their containers
  too.

- **Backup inspection of corrupted archives**: `inspect_archive` now also catches
  `zlib.error` (a broken deflate stream inside `testzip()`), not just
  `zipfile.BadZipFile` — a corrupted `.kinbackup` returns a clean `BackupError`
  (400) instead of an unhandled 500. Found by `test_inspect_corrupted_zip` after
  the `trees.notes` column shifted the export layout.

- **MCP `add_person` validates the spouse pair** (review P1-1): a cross-tree or
  self spouse is rejected before `add_family` (parity with REST `create_person`
  and the sibling MCP tools); the just-created person is rolled back atomically
  (`ON DELETE CASCADE` removes any parent edges). Previously a cross-tree spouse
  was silently accepted. Two regression tests added.

- **Mermaid label escaping closes an XSS/structure hole** (review P1-3):
  `escapeLabel` escapes `& < > "` (as `#amp;`/`#lt;`/`#gt;`/`#quot;`) and turns
  control characters (C0/C1, incl. newlines) into spaces, so a person name can
  no longer inject markup or break the graph layout. `securityLevel` stays
  `loose` (mermaid 12 only wires node-click directives under it) — the fix is at
  the source.

- **Invalid `KINLEDGER_PORT` no longer crashes startup** (review P2-8): a
  non-numeric port falls back to the default `8770` with a logged warning
  instead of raising `ValueError` at import time.

- **README release links** point to `v0.3.0` instead of `v0.2.0` (review LOW-9).

- **Deleting a person or tree now removes their avatar files** (review P1-2):
  `collect_media_source_paths` gathered only `media.source_path`, so
  `people.photo`/`photo_alt` (avatar files written under `data/media/<pid>/` by
  `set_avatar`/uploads) were left orphaned on disk after `DELETE /api/people/{id}`,
  `DELETE /api/trees/{id}` and MCP `delete_person`. The collector now also picks up
  local photo/photo_alt paths — empty values and external http(s) URLs skipped,
  deduplicated against media sources; fixing this single collection point repairs
  all three deletion paths at once. Regression tests added.

- **Backup import rejects zip bombs** (review P2-6): `_safe_extract` checked
  zip-slip but placed no bound on decompressed size or entry count, so a
  malicious `.kinbackup` could exhaust disk/memory. Before `extractall` it now
  refuses archives with more than 50 000 entries, more than 2 GiB decompressed, or
  a compression ratio above 100x (ratio enforced only for archives ≥64 MiB, where
  it is not noisy); any breach raises `BackupError` → HTTP 400 without touching the
  destination. Legitimate backups (media already compressed) stay well under the
  limits. Regression tests added.

- **`compute_generations` no longer recurses** (review P2-7): generation depth
  equalled the chain length, so a tree deeper than ~1000 generations raised
  `RecursionError` → 500 on `GET /api/tree`. The recursive `gen()` is replaced by
  an explicit-stack DFS with memoization; semantics are unchanged (gen = 0 without
  parents, else 1 + max(parents); a parent already in progress — a cycle —
  contributes 0). Tests cover 1200-generation chains, cycles, self-loops, diamonds
  and a REST regression.

## [0.3.0] - 2026-12-25

### Added

- **App version shown in the UI**: the «О проекте» (About) section of the Settings
  drawer now displays the current version — served by `/api/meta` from
  `familytree.__version__` — and the EXE version resource is generated from the
  same source at build time, so the UI and the executable can no longer drift
  apart.

### Changed

- **Additive import** (branch `feat/import-as-new-tree`): importing a
  `.kinbackup` archive or an old-version folder now ADDS the source's trees
  to the current database as new trees — existing people/families/trees are
  never replaced or deleted (owner decision after an incident where a folder
  import overwrote the owner's test tree). ID collisions create copies with
  new ids and remap every reference (`parent_child`, `families`,
  `bio_blocks`, `media`, `people.tree_id`, `people.photo/photo_alt`,
  `media.source_path/url`); media files are copied under new names into
  `data/media/import-<uuid>/` (only files referenced by the source database);
  `meta` is not copied; treeless people land in a single orphan tree; the
  whole insert runs in one transaction (failure → full rollback). The import
  response is now `{trees, people, families, media, needs_restart}` with
  `needs_restart: false` (no restart required). The safety backup is kept as
  a precaution only. Version guard, zip-slip guard and read-only source are
  unchanged.
- **Desktop import confirmation**: path selection (`backup_pick_archive` /
  `backup_pick_folder`) and import (`backup_import_archive(path)` /
  `backup_import_folder(path)`) are separate js_api methods; the UI shows a
  confirmation dialog with the chosen source path before anything is written
  (previously the desktop import ran silently right after the native dialog).
- **Fixed**: `create_file_dialog` `file_types` are now strings in the
  `'desc (*.ext)'` format instead of tuples — pywebview 6.2.1 parses them
  with a string regex, and tuples crashed the native dialog with
  `TypeError: expected string or bytes-like object, got 'tuple'` (owner
  report on the 0.2.2 EXE: the Export button showed a red toast).

## [0.2.2] - 2026-12-24

### Fixed

- **Desktop launch**: renamed the `window` attribute of the pywebview
  JS-API bridge to `_window`. pywebview 6.2.1 recursively introspects
  public non-callable attributes of the js_api object; the public
  window reference led the traversal into WebView2 COM properties and
  produced a `RecursionError` flood in the console on every desktop
  launch (found by the v0.2.1 release EXE smoke; browser and server
  modes were unaffected). Added an introspection regression test.

## [0.2.1] - 2026-12-24

### Added

- **Backup service** (`familytree/backup.py`): export of all data to a
  `.kinbackup` zip archive (manifest.json + database snapshot + only the
  media files referenced by the database, missing files are recorded in
  `counts.media_missing`), archive inspection without full extraction
  (zip integrity + manifest for the UI preview), and import with a version
  guard — an archive from a newer app version is rejected. Import replaces
  the current database in place (sqlite backup API, safe while the server is
  running) after creating a safety backup
  (`backups/kinledger.db.pre-import-<ts>`); media is overlaid onto
  `data/media/` without deleting extra files. Additionally: import from a
  folder of an existing installation (v0.1.0–0.2.0, including the legacy
  `familytree.db` name) with the source kept strictly read-only.
- **Backup endpoints and desktop dialogs**: REST `GET /api/backup/export`
  (download of a `.kinbackup` archive), `POST /api/backup/import`
  (`mode: archive|folder`, same version guard and safety backup) and
  `POST /api/backup/inspect` (counts preview for the import confirmation)
  — all under the existing single bearer token; in desktop mode, native
  SAVE/OPEN/FOLDER dialogs via `window.pywebview.create_file_dialog`
  (`backup_export` / `backup_import_archive` / `backup_import_folder`
  js_api methods returning `{"ok": ...}` dicts).
- **Data section in Settings** (Web UI and desktop): export button
  (desktop: native SAVE dialog via `backup_export`; browser: `.kinbackup`
  download through `GET /api/backup/export`) and an import block with two
  entries — «From .kinbackup archive» and «From old version folder»
  (desktop: native OPEN/FOLDER dialogs; browser: path input with an
  inspect preview «now → in archive» via `GET /api/tree` and a confirmation
  dialog before `POST /api/backup/import`). Dialog cancellation is treated
  as a silent no-op, not an error; `needs_restart` shows a restart prompt;
  missing-on-disk media files are reported as a warning with their count.
  All strings go through the i18n system (ru/en).

### Changed

- **Database file renamed** `familytree.db` → `kinledger.db`. Existing
  installations (v0.1.0–0.2.0) upgrade automatically: on first start
  `init_db()` renames a legacy `familytree.db` to `kinledger.db` (data is
  preserved); if both files are present, `kinledger.db` is used and the legacy
  file is left untouched. Migration backups follow the current database name
  (`kinledger.db.pre-<migration>-<ts>`).

## [0.2.0] - 2026-12-24

A major release focused on **security hardening**, a **native desktop launcher**, and a
**production single-file Windows build** — plus a wave of lifecycle, fallback and
size/robustness fixes collected under waves W4–W10.

### Security

Security audit of 23.12 (P0/P1/P2), all addressed in this release:

- **P0 — path traversal closed:** media routes are now scoped strictly to `MEDIA_DIR`;
  requests can no longer escape the media root.
- **P0 — token protection:** deleting the auth token is forbidden while running in
  network mode.
- **P1 — input validation:** explicit `null` for `name` / `role` / `years` in
  `patch_person` is rejected; orphan-tree migration is scoped to `tree_id IS NULL`;
  shared `parent_child` edge validation is enforced consistently across REST and MCP.
- **P2 — upload & media lifecycle:** upload limits (photo 100 MB / video 500 MB),
  strict `delete_media`, bio write inside a transaction boundary, media lifecycle
  handling, a strict `db.media_file_for_source_path` resolver for MCP, unlink only
  after commit, no temp orphans on `os.replace` failure, and chunked
  `copy_local_file` with limits plus a 400 on empty files.

### Added

- **Native desktop window (exe_launcher):** a pywebview desktop window (1280×850,
  min 900×600) with persistent local storage and a server watchdog; the app now
  starts as a real desktop application instead of only a browser tab.
- **Single-instance guard:** a named mutex (`Local\KinLedger.SingleInstance`) prevents
  launching two copies of the app at once.
- **Browser fallback:** if the GUI path (pywebview) fails to start, the launcher
  automatically falls back to serving the backend and opening the default browser,
  so the app never dies on a broken GUI stack.
- **Desktop auto-login:** on first run the desktop window obtains the access token
  through an in-process `js_api` bridge (`get_token()`), so the user is logged in
  without typing the key; the token is never placed in a URL, the console, or
  `launcher.log`. If no token is available, the normal TokenGate is shown.
- **Smart TokenGate hints:** the access-key prompt now explains, per scenario, where
  the key comes from — network ("ask the server owner"), local file
  (`%APPDATA%\KinLedger\token`), or the `KINLEDGER_TOKEN` environment variable. The
  public `/api/meta` endpoint gained a `token_source` field to drive this (the token
  value itself is never exposed).
- **Production single-file build:** `KinLedger.spec` + `version_info.txt` + a
  `build_exe.py` orchestrator produce a one-file `KinLedger.exe` (frontend build →
  PyInstaller → dist check).
- **Strict CI smoke of the frozen EXE:** every push to `main` boots the packaged
  EXE and verifies the lifecycle marker, a post-ready kill check, and a final log
  scan (fail-closed).
- **Release history:** this `CHANGELOG.md`.

### Changed

- **Environment variables renamed** `FAMILYTREE_*` → `KINLEDGER_*`, with a legacy
  fallback so existing deployments and the v0.1.0 Dockerfile/compose/README keep
  working.
- **EXE size cut from 46.2 MB to 30.5 MB** by excluding ~15 MB of global-environment
  packages that the frozen app never imports (PyInstaller excludes).
- **README quick start restructured** (EXE → Docker → source) with a SmartScreen note.
- **README and docs synced with the current build:** v0.2.0 release links, the
  desktop-window EXE flow, the `/api/meta` `token_source` field and the desktop
  auto-login bridge (API_CONTRACT, PROJECT_KNOWLEDGE, frontend README).
- **Version bumped to 0.2.0** across the backend package, FastAPI app, frontend
  package, and the Windows EXE version resource.

### Fixed

- **Unicode-safe console logging:** `exe_launcher._log` no longer raises
  `UnicodeEncodeError` on cp1252 consoles (exception-safe print).
- **False "413 Request Entity Too Large"** on files exactly at the size limit — the
  early `Content-Length` check was removed in favour of counting actually-read bytes.
- **Graceful shutdown lifecycle:** `KeyboardInterrupt` / `SystemExit` are handled
  cleanly in the window, and a windowed exit confirmation dialog was added so the
  server always stops when the window closes.
- **Windowed uvicorn logging:** `log_config=None` prevents uvicorn from trying to
  reconfigure an already-detached logging setup in windowed mode.

## [0.1.0] - 2026-12-23

The first public release of **Kin Ledger** («Родовое») — a local-first family tree app.

### Added

- **Local-first family tree app:** FastAPI + SQLite backend with a React + mermaid
  graph UI, available in Russian and English.
- **MCP integration** for AI assistants (disabled by default, behind a fail-closed gate).
- **Bearer-token security layer** for network access, with access-key generation in
  the settings drawer.
- **Docker deployment** and asynchronous SQLite access off the event loop.
- **Single-file Windows EXE packaging** and a CI release workflow that builds the EXE
  and attaches it to a GitHub Release on tag.

[0.2.0]: https://github.com/Alvain1980/kin-ledger/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Alvain1980/kin-ledger/releases/tag/v0.1.0
