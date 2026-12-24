# Changelog

All notable changes to **Kin Ledger** («Родовое») are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
