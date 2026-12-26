# Changelog

All notable changes to **Kin Ledger** («Родовое») are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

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
