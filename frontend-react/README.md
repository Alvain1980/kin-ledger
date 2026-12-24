# Kin Ledger — frontend-react

React-фронтенд «Родового»: экраны «Данные» (лента людей) и «Граф»
(mermaid-рендер семейного древа), редактирование, медиа, i18n RU/EN.
Стек: **React 19 + Vite + TypeScript**, граф — **mermaid**.

Контракт API: [`../docs/API_CONTRACT.md`](../docs/API_CONTRACT.md),
литература о раскладке графов и деревьев: [`../docs/LAYOUT_REFERENCES.md`](../docs/LAYOUT_REFERENCES.md).

## Стек

| Пакет | Версия |
|---|---|
| `react` / `react-dom` | 19.3.1 |
| `mermaid` | ^12.4.1 |
| `d3-transition` | ^3.0.2 |
| `typescript` | 6.0.3 |
| `vite` | 8.4.2 |
| `@vitejs/plugin-react` | 6.3.1 |

`package-lock.json` — источник истины по транзитивным зависимостям.

## Запуск

Требования: Node.js ≥ 22 и npm. Установка строго через lockfile:

```bash
cd frontend-react
npm ci             # чистая установка из lockfile
npm run dev        # dev-сервер Vite, порт 5173 (прокси /api и /media → http://127.0.0.1:8770)
npm run build      # tsc --noEmit + vite build → dist/
npm run preview    # предпросмотр собранного dist/
```

Для dev-режима нужен живой бэкенд на :8770 (`python run.py` в корне репозитория):
`/api` — REST (дерево, люди, настройки UI), `/media` — раздача `data/media`
(фото/видео). Демо-данные создаются автоматически при первом запуске бэкенда.

Особенности сборки:

- `base: './'` в `vite.config.ts` — относительные пути к ассетам, чтобы
  `dist/` можно было раздавать FastAPI статикой без изменения путей.
- `dist/` в `.gitignore`: артефакт сборки, не исходник. Для раздачи
  FastAPI нужен локальный `npm run build`.

## Карта каталогов

```
frontend-react/
  index.html            # точка входа Vite
  vite.config.ts        # base './', outDir dist/, proxy /api + /media → :8770
  tsconfig.json         # strict, noEmit; allowImportingTsExtensions
  src/
    main.tsx            # рендер
    App.tsx             # топбар, переключение «Данные ↔ Граф», тосты
    mermaidGraph.ts     # построение графа древа в mermaid (TD/LR)
    layout/generations.ts  # поколенческие ряды (родители пары на одном уровне)
    viewPrefs.ts        # персист вида/темы в localStorage (ft.view)
    desktop.ts          # js_api-мост pywebview: автологин токена в desktop (W10)
    tokenHint.ts        # сценарный хинт TokenGate: network/file/env (W10)
    plural.ts, bioCategories.ts, mediaNav.ts, search-хелперы
    api/                # типы DTO + клиенты (trees, people, media)
    components/         # MermaidGraph, PersonFeed, PersonDrawer, SettingsDrawer,
                        # TreeSwitcher, BioBlocks, ViewerImageStage, диалоги
    screens/            # DataScreen + personFilter
    i18n/               # ru/en локали + плейрализация
    styles/app.css      # темы (light/dark/print) + стили
  tests/
    *_test.mjs          # headless-юнит-тесты (node ESM, type stripping)
    fixtures/tree_seed.json  # снимок /api/tree (демо-сид, 14 персон)
    qa/                 # Playwright QA-скрипты (отдельный package.json)
```

## Тесты

Headless-юнит-тесты запускаются без сборки (Node ≥ 23.6, type stripping):

```bash
node tests/generations_test.mjs   # пример одного теста
```

QA-скрипты (`tests/qa/`, Playwright) требуют собранного `dist/` и
живого бэкенда; зависимости ставятся отдельно:

```bash
cd tests/qa && npm ci
```

## Замечания по mermaid v12

- Базовые стили графа переопределяются в `src/styles/app.css`
  (`.mermaid-wrap .node` и т.п.); цвета узлов задаются классами
  (`ftPerson`, `ftUnion`, gender-обводки).
- SVG-экспорт всегда в light-теме — тема экрана на экспорт не влияет.