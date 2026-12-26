# Kin Ledger

**a family tree under your control** — a local-first family tree app.

Русский → [README.ru.md](README.ru.md)

![Kin Ledger — demo family graph in dark theme](docs/img/graph-demo.png)

*The demo family in the dark theme. Top bar: «Ивановы — Кузнецовы · 13 people ·
4 generations · 6 unions» (the seeded demo data uses Russian names).*

Kin Ledger keeps your family history on your own machine: a FastAPI + SQLite
backend, a React interface that renders the tree as a mermaid graph, and an
MCP endpoint so an AI agent can read and edit the tree through dialogue.
No cloud, no telemetry — one process, one database, your data stays with you.

- **Family tree graph** — generations layout, pan/zoom, path search between people.
- **Data & media archive** — people, families, biographies, photos, video and documents.
- **Per-tree notes** — a rich-text editor for the current tree's notes, auto-saved.
- **Themes & two languages** — dark/light themes, Russian and English.
- **AI via MCP** — connect an AI agent (Model Context Protocol) to read and edit
  the tree through dialogue; a settings toggle turns it on (off by default).

## Quick start

Three ways to run Kin Ledger — from the easiest to the most involved.

### ① Windows EXE — the easiest way

Download **KinLedger.exe** (~30 MB) from the
[v0.3.0 release page](https://github.com/Alvain1980/kin-ledger/releases/tag/v0.3.0)
and double-click it. The server starts and the app opens in its own desktop
window at **http://localhost:8888** (if the desktop window fails to start, your
browser opens instead).

On the first run a synthetic demo family — the Ivanovs and the Kuznetsovs — is
seeded automatically. Your data is stored in `%APPDATA%\KinLedger`. To stop the
server, close the app window.

> **If Windows shows a warning.** SmartScreen is Windows' built-in protection
> against programs it doesn't recognize. Kin Ledger is a small independent
> project, and its EXE is not signed with a paid certificate — so the system
> simply says "I don't know this program". That is not a virus detection and
> nothing is broken; the warning appears only on the first launch of the
> downloaded file.
>
> To continue: click **See more** → **Run anyway**, and the program starts as
> usual. You can also check the code yourself: the project is fully open under
> the MIT license at [github.com/Alvain1980/kin-ledger](https://github.com/Alvain1980/kin-ledger),
> and the app works completely locally — no cloud, no telemetry, your family
> data never leaves your machine.

### ② Docker — one command

Only Docker is required (compose v2). From the repository root:

```bash
docker compose up -d --build
```

Open in a browser: **http://localhost:8770**. On the first run the database
and the family tree are created automatically, and the server generates an
access token (network mode): retrieve it with
`docker compose exec familytree cat /data/token` and paste it into the form
on the page.

The database, media and token live in the `familytree-data` volume and survive
container recreation (`docker compose down` → `docker compose up -d`). To
remove all data entirely: `docker compose down -v`. If port 8770 is busy,
change the mapping in `docker-compose.yml` (e.g. `"8771:8770"`).

### ③ From source

Requirements: **Python 3.14** and **Node.js ≥ 22** with npm.

```bash
git clone https://github.com/Alvain1980/kin-ledger.git
cd kin-ledger
pip install -r requirements.txt

cd frontend-react
npm ci
npm run build        # REQUIRED: the backend serves frontend-react/dist
cd ..

python run.py        # → http://127.0.0.1:8770
```

> **Warning:** the backend serves the UI from `frontend-react/dist` via
> StaticFiles. If you skip `npm run build`, the root `/` answers with a JSON
> stub (`{"app": "familytree-api", "status": "ok"}`) instead of the interface.
> Build the frontend first — the order of the commands above matters.

On the first run, migrations create an empty database and seed a synthetic
demo family — the Ivanovs and the Kuznetsovs: 14 people, 6 unions, 4
generations (the graph shows 13 of them — one isolated person has no edges).
Every name, date and biography is fictional. There is nothing to seed
manually; to re-seed later: `python -m familytree.seed --reset`.

## Features

- **Graph** — mermaid rendering with a generations layout, pan/zoom, anchor on
  the current person, family and relationship highlighting, and path search
  between two people; clicking a marriage (union) node opens a side card for
  the union (spouse names link to the person drawer; a splitter between the
  graph and the card resizes it).
- **Data** — feeds of people and families/unions; each person has a biography
  of categorized blocks, relatives, and a media archive (photos, video,
  document scans) with rotation and fullscreen viewing.
- **Notes** — a rich-text (WYSIWYG) editor for the current tree's notes:
  bold/italic/underline/strikethrough, bulleted and numbered lists, headings,
  links and blockquotes; stored per tree as HTML, saves on an explicit button
  and auto-saves after an 800 ms debounce; pasted content is sanitized
  client-side.
- **Themes and settings** — dark (Night, the default) and light (Day) themes,
  font choice, font size, node (circle) size and background texture — all in
  the settings drawer: Appearance / Language / Integration / Data / About.
- **Backup and restore** — full-tree export to a single `.kinbackup` archive
  and ADDITIVE import from an archive or an old-version folder (Settings →
  Data): the source's trees are added as new trees, existing data is never
  replaced; a safety backup of the current database is created automatically
  before any import (see [Backup and restore](#backup-and-restore)).
- **Two languages out of the box** — Russian by default, English included;
  new languages are plain resource files (see [Adding a language](#adding-a-language)).
- **AI integration** — an MCP server on `/mcp` (streamable HTTP) with 25 tools
  for the whole tree; a settings toggle turns it off (then the server answers 403).
- **No cloud** — your data: a single SQLite database (WAL), a single process,
  zero telemetry.

## What's inside

- **Backend** — Python, FastAPI + SQLite (WAL): REST under `/api/*`, MCP under
  `/mcp`, migrations and demo seed on an empty DB, UI settings stored under
  the `ui.settings` meta key. Port 8770 (env `KINLEDGER_PORT`).
- **Frontend** — React 19 + Vite + TypeScript; the graph is mermaid 12 with a
  generations layout; an i18n layer with resource locales; dark theme by default.
- **MCP** — FastMCP tools are at parity with REST; a stdio supervisor proxy
  (`familytree_mcp/mcp_supervisor.py`) serves MCP clients that speak stdio.

```
kin-ledger/
  run.py                    # entry point: python run.py → http://127.0.0.1:8770
  exe_launcher.py           # Windows EXE entry: desktop window (pywebview, :8888) + browser fallback
  build_exe.py              # EXE build: frontend dist + PyInstaller bundle
  KinLedger.spec            # PyInstaller spec (slim excludes)
  version_info.txt          # EXE version resource
  CHANGELOG.md              # release history
  familytree/               # FastAPI backend
    app.py                  # app assembly: REST + /mcp + static frontend
    api.py                  # REST /api/* routes
    auth.py                 # bearer-token ASGI wrapper (wrap_auth)
    mcp_server.py           # 25 FastMCP tools (streamable HTTP)
    db.py / models.py       # schema and migrations (SQLite, WAL)
    seed.py                 # synthetic demo family (auto-seed on empty DB)
    ui_settings.py          # UI settings (meta key ui.settings)
    config.py               # paths and port (default 8770)
    backup.py               # .kinbackup export/import service (wave feat/data-backup)
  familytree_mcp/
    mcp_supervisor.py       # stdio supervisor proxy for MCP clients
  frontend-react/
    src/
      App.tsx               # top bar, Data ↔ Graph ↔ Notes switch, toasts
      mermaidGraph.ts       # tree graph construction in mermaid
      desktop.ts            # pywebview js_api bridge: desktop token auto-login (W10) + backup dialogs
      backupClient.ts       # backup HTTP layer (export/import/inspect) + pure helpers
      tokenHint.ts          # TokenGate hint scenarios (network/file/env)
      layout/               # generation rows (couples on one level)
      components/           # MermaidGraph, PersonFeed, drawers, dialogs
      screens/              # DataScreen, NotesScreen + person filter
      i18n/                 # ru/en locales + plurals (auto-discovery)
      styles/app.css        # themes (light/dark/print)
    tests/                  # headless unit tests + Playwright QA
  scripts/
    ci_smoke.py             # EXE smoke gate (server mode: HTTP + lifecycle)
  docs/                     # API contract, project knowledge
```

Stack versions, build notes and testing: [frontend-react/README.md](frontend-react/README.md).

## AI integration (MCP)

The app exposes its data over MCP: endpoint `/mcp`, streamable HTTP transport
(requires the `Accept: text/event-stream` header). **25 tools** cover the whole
tree — people, unions, relationships, biography blocks, media, tree notes and UI settings —
at parity with the REST API.

**MCP is off by default.** On a first run the integration is inactive — a
request to `/mcp` receives **403**. Turn it on in the settings
(**Settings → Integration → MCP**) or with
`PATCH /api/ui/settings {"mcp_enabled": true}`; the setting is read on each
request, so flipping it takes effect immediately, without a restart.

### Connecting

The recommended way is the stdio proxy `familytree_mcp/mcp_supervisor.py`:
besides the tree tools it adds a backend lifecycle (`backend_start()` /
`backend_status()` / `backend_stop()`). An opencode configuration example
(where `<repo>` is the path to the cloned repository):

```jsonc
{
  "mcp": {
    "familytree": {
      "type": "local",
      "command": ["python", "<repo>/familytree_mcp/mcp_supervisor.py"],
      "environment": {
        "KINLEDGER_TOKEN": "<key from settings: Settings → Integration → Access key → Generate>"
      },
      "enabled": true
    }
  }
}
```

**Token (presence-auth).** If a token is set on the server, a connection
without the key receives **401** on `/mcp`. The key is generated in the
settings (**Settings → Integration → Access key → Generate**) and goes into
the `environment` block: the proxy reads env only at import time, so after a
token rotation the MCP process in opencode must be restarted. For a direct
HTTP connection the key is sent as the `Authorization: Bearer <token>` header.

As an alternative, you can connect straight to the backend's HTTP MCP (then
you manage the process yourself, `python run.py` in the project root). With a
token enabled, requests to `/mcp` require the `Authorization: Bearer <token>`
header; the `?token=` query works only for `/media/*` (see Security).

## Documentation

- [docs/API_CONTRACT.md](docs/API_CONTRACT.md) — the REST API contract, the
  single source of truth for `/api/*`.
- [docs/PROJECT_KNOWLEDGE.md](docs/PROJECT_KNOWLEDGE.md) — architecture, data
  model, layout engine, invariants and known pitfalls.
- [docs/LAYOUT_REFERENCES.md](docs/LAYOUT_REFERENCES.md) — bibliography on
  graph and tree layout: hierarchical drawing, crossing minimization, genealogy visualization.

## Updating

Updating is `git pull` + restart (EXE users: download the new release): then
proceed as on first run (`python run.py`). User data is not affected by updates.

- **Data is preserved**: the database (`data/kinledger.db`) and media
  (`data/`) live outside git; updates do not touch them. With a custom
  `KINLEDGER_DATA_DIR` — the same rule applies. Installations from
  v0.1.0–0.2.0 upgrade automatically: a legacy `data/familytree.db` is
  renamed to `kinledger.db` on first start (data preserved); if both files
  exist, `kinledger.db` is used and the old file is left untouched.
- **Migrations are applied automatically**: on every start `init_db()` checks
  the schema and applies migrations (new fields, new tables); on an
  already-migrated database it is a no-op. No manual SQL required.
- **Dependencies**: if `requirements.txt` changed after `git pull`, run
  `pip install -r requirements.txt`.
- **Backups**: migrations that move data copy the database to
  `data/backups/` (`kinledger.db.pre-<migration-name>-<timestamp>`) before
  making changes (e.g., bio → bio_blocks, spouse → families). Additive
  migrations (new columns with DEFAULT) do not create backups — they do not
  destroy data.
- **Downgrade-safe**: all migrations are additive; an older version of the app
  ignores new columns and keeps working on the same database.

## Backup and restore

- **Format** — a single `.kinbackup` zip archive: `manifest.json`
  (`app_version`, `exported_at`, counts of people/families/media files and
  the `media_missing` list), a consistent database snapshot and the `media/`
  folder. Only media files referenced by the database are included; files
  missing on disk are recorded in `counts.media_missing` (they are not added
  to the archive, and the export does not fail).
- **Export** — Settings → Data → Export: the Web UI downloads
  `KinLedger-backup-<version>-<date>.kinbackup`; the desktop app offers a
  native SAVE dialog. The export never blocks the running server — the
  database is snapshotted through the sqlite backup API.
- **Import** — two sources: a `.kinbackup` archive, or a folder of an older
  version (the database is searched as `kinledger.db` / legacy
  `familytree.db` in the folder and in its `data/` subfolder; the source is
  kept strictly read-only). Import is **additive**: the source's trees are
  added to the current database as NEW trees — existing people/families/trees
  are never replaced or deleted (owner decision 24.12.2026). On ID collisions
  a copy with a NEW id is created and every reference is remapped; media files
  are copied under new names into `data/media/import-<uuid>/` (only files
  referenced by the source database). A safety backup of the current database
  in `data/backups/kinledger.db.pre-import-<timestamp>` is still created as a
  precaution. Version guard: an archive from a newer app version is rejected
  with a clear message; the same or an older version imports. No restart is
  required after import. Extra media files in the target are kept.
- **Desktop** — the same operations through native SAVE/OPEN/FOLDER dialogs
  (pywebview js_api). Path selection and import are separate steps: the
  confirmation dialog shows the chosen source path before anything is written.
  Cancelling a dialog is a silent no-op, not an error.

## Security

Single bearer token for the whole app — Web UI, REST `/api/*`, media `/media/*`
and MCP `/mcp` (added 21.12.2026; presence semantics since 22.12 — the key can
be generated in Settings → Integration, block "Access key").
Project env variables are `KINLEDGER_*`; the old `FAMILYTREE_*` names are
supported as legacy aliases (since 23.12.2026).

- **Token present** (`KINLEDGER_TOKEN` env or the `<DATA_DIR>/token` file) —
  auth is required everywhere, including localhost. The token is resolved per
  request: generating/rotating/deleting it takes effect immediately, no restart.
- **No token** — localhost is open without friction (dev default). In network
  mode (`KINLEDGER_HOST` not `127.0.0.1`/`localhost`/`::1`) with an empty env —
  the token is auto-generated at startup, saved to `data/token` and reused
  across restarts; the path is printed to the console.
- The UI keeps the token in localStorage (`familytree:token`) and sends every
  request with `Authorization: Bearer`; on 401 a full-screen key entry appears
  (TokenGate), and when the server is reachable on the network a warning banner
  is shown. In the desktop EXE the key reaches the window automatically through
  an in-process bridge — no manual entry on first launch. The startup console
  also prints the LAN addresses the server is reachable at.
- Protected: `/api/*` (except public `GET /api/meta`, which also reports
  `network_mode` and `token_source` for the TokenGate hints), `/mcp`, `/media/*`
  (media also accepts the token via `?token=`). Details — in
  [docs/API_CONTRACT.md](docs/API_CONTRACT.md), section «Авторизация».

## Adding a language

1. Copy `frontend-react/src/i18n/locales/en.json` to
   `frontend-react/src/i18n/locales/<lang>.json` and translate the values —
   keep the keys as they are, set `__name` to the language's endonym.
2. Done: locales are auto-discovered (`import.meta.glob`), so the language
   appears in the globe popover and the Language settings segment by itself.
   No component code changes.
3. Custom pluralization rules (if any): one branch in
   `frontend-react/src/i18n/plurals.ts`.

## Support the project

The project is open source (MIT). If Kin Ledger helps you keep your family
memory, support its development with a donation (works with Russian payment
systems only): <https://pay.cloudtips.ru/p/70e82f0b>

Stars, issues and forks help the project find people.

## License

[MIT](LICENSE) © 2026 Alvain1980