// DTO типы из docs/API_CONTRACT.md (единый источник истины по REST API).
// Только ДОМЕННЫЕ типы. View-state (layout-позиции, selection, пер-node
// стили) здесь НЕ живёт и не должен смешиваться с доменной моделью.

/** Пол человека по контракту: 'm' | 'f' | null. */
export type Gender = 'm' | 'f' | null

export interface Person {
  id: string
  /**
   * Display-строка «Фамилия Имя Отчество (note)», вычисляемая из
   * last_name/first_name/middle_name/name_note (дельта 20.12.2026). Может
   * быть пустой строкой. Источник истины — ФИО-поля ниже; name — для показа.
   */
  name: string
  /** Фамилия — источник истины (дельта 20.12.2026); '' если неизвестна. */
  last_name: string
  /** Имя — источник истины; '' если неизвестно. */
  first_name: string
  /** Отчество; '' если неизвестно. */
  middle_name: string
  /**
   * Скобочные хвостовые пояснения: «(урожд. Мельникова)», «(фамилия неизвестна)»;
   * '' если нет. Девичья фамилия из «(урожд. X)» НЕ является last_name.
   */
  name_note: string
  role: string
  /** Например, "1932 — 2008". */
  years: string
  bio: string
  gender: Gender
  /**
   * Относительный путь под data/ — с ведущим слэшем ("/media/<pid>/x.jpg",
   * форма ответа upload) или без ("media/<pid>/x.jpg", форма сида/MCP) —
   * ИЛИ полный http(s) URL ИЛИ null. Фронт приводит обе формы в resolveMediaUrl.
   */
  photo: string | null
  photo_alt: string
  /** ISO-8601 UTC (…Z). */
  created_at: string
  updated_at: string
}

/** Таксономия категорий блоков био (рекомендуемая; строка свободная). */
export type BioBlockCategory =
  | 'summary' | 'life' | 'education' | 'war' | 'stories' | 'documents' | 'questions' | 'legacy'

/** Блок биографии (дельта контракта 15.12.2026): категория + порядок + текст. */
export interface BioBlock {
  id: string
  person_id: string
  category: string
  ord: number
  text: string
  /** ISO-8601 UTC (…Z). */
  created_at: string
  updated_at: string
}

export type MediaKind = 'photo' | 'video' | 'text' | 'doc' | 'link'

export interface Media {
  id: string
  person_id: string | null
  kind: MediaKind
  title: string
  description: string
  /** Готовый: "/media/…" либо внешний http(s). */
  url: string
  /** Путь под data/ (напр. "media/<pid>/file.jpg") либо null для внешних ссылок. */
  source_path: string | null
  /** Ручной поворот в градусах (0/90/180/270). Опционально — страховка от
   * устаревших ответов; потребители дефолтят в 0. */
  rotation?: number
  /** ISO-8601 UTC (…Z). */
  created_at: string
}

/**
 * Элемент people в GET /api/tree: Person с дополнительным полем media
 * (пустой список, если медиа нет).
 */
export interface PersonWithMedia extends Person {
  media: Media[]
}

/** Строка parent_child (родитель → ребёнок). */
export interface ParentChild {
  parent_id: string
  child_id: string
}

/**
 * Семья (брачный союз) — отдельный объект с периодом (дельта контракта
 * 18.12.2026): id, партнёры a/b (нормализованы: a < b), даты и пометка.
 * Даты — строки как есть (свободный текст): marriage_date — заключение
 * брака; end_date — развод или смерть одного из супругов; end_reason —
 * ''|'divorce'|'death'|'other' ('' — период открыт); note — пометка
 * (напр. «предварительно»); marriage_order_a/_b — ПЕРСОННЫЕ порядковые
 * номера брака (1, 2, …; null/отсутствует — неизвестен): номер для a и
 * для b раздельно — у супругов он может различаться (требование
 * владельца 26.12.2026).
 */
export interface Family {
  id: string
  a: string
  b: string
  marriage_date: string
  end_date: string
  end_reason: '' | 'divorce' | 'death' | 'other'
  note: string
  /** Персонный номер брака для партнёра a (целое >= 1); null/отсутствует — неизвестен. */
  marriage_order_a?: number | null
  /** Персонный номер брака для партнёра b (целое >= 1); null/отсутствует — неизвестен. */
  marriage_order_b?: number | null
}

/**
 * Дерево (макро-уровень, таблица trees): одна БД → много деревьев.
 * Контракт: models.Tree (GET /api/trees, POST/PATCH /api/trees/{id}).
 */
/** Заметки дерева (GET /api/trees/{id}/notes) — фича «Заметки», 25.12.2026. */
export interface TreeNotes {
  notes: string
}

/** Body PUT /api/trees/{id}/notes — полная замена текста заметок. */
export interface TreeNotesUpdate {
  notes: string
}

export interface Tree {
  id: string
  name: string
  /** ISO-8601 UTC (…Z) либо null (строки без таймстемпа). */
  created_at?: string | null
}

/** Дерево в списке GET /api/trees: + число людей в нём. */
export interface TreeWithCount extends Tree {
  people_count: number
}

/** Ответ GET /api/trees. */
export interface TreesResponse {
  trees: TreeWithCount[]
}

export interface TreeStats {
  people_count: number
  /** max(gen)+1 по графу родитель→ребёнок; gen(p)=0 без родителей. */
  generations: number
}

/** Ответ GET /api/tree. */
export interface TreeResponse {
  family_name: string
  /** id дерева, которое отдаёт ответ (GET /api/tree?tree_id=); null если БД пуста. */
  tree_id?: string | null
  /** Порядок people: по поколению, затем по имени (стабильно). */
  people: PersonWithMedia[]
  /**
   * Люди БД с нулём рёбер (ни parent_child, ни families): вне визуального
   * дерева (решение 12.12 — в people не входят), но нужны в списках
   * кандидатов «Мать»/«Отец» (запрос 13.12). Как и people, несут media;
   * порядок тот же, что у people.
   */
  isolated: PersonWithMedia[]
  parent_child: ParentChild[]
  families: Family[]
  stats: TreeStats
}

/** Ответ GET /api/people/{id}. */
export interface PersonDetailResponse {
  person: PersonWithMedia
  /** Блоки биографии, отсортированные по ord (дельта контракта 15.12.2026). */
  blocks: BioBlock[]
  parents: Person[]
  /** Семьи человека (дельта контракта 18.12.2026; вместо spouses). */
  families: Family[]
  children: Person[]
}

/** Тело POST /api/people. Все три группы связей опциональны. */
export interface CreatePersonRequest {
  /**
   * Legacy display-строка. Опциональна с дельты 20.12.2026: валидация —
   * хотя бы одно из name/last_name/first_name непустое, иначе 422. При
   * передаче только name поля ФИО заполняются парсером бэкенда (тех-строки
   * полей не трогают).
   */
  name?: string
  /** ФИО-поля — источник истины (дельта 20.12.2026). */
  last_name?: string
  first_name?: string
  middle_name?: string
  name_note?: string
  role?: string
  years?: string
  bio?: string
  gender?: Gender
  photo?: string | null
  photo_alt?: string
  /** Каждый указанный id становится родителем создаваемого человека. */
  parent_ids?: string[]
  /** Создаваемый человек становится родителем каждого указанного id. */
  child_ids?: string[]
  /** Связь spouse: создаётся семья (брачный союз) без дат (дельта 18.12.2026). */
  spouse_id?: string
  /** Дерево, в которое попадает человек; по умолчанию первое (модель PersonCreate). */
  tree_id?: string
}

/**
 * Тело PATCH /api/people/{id}: произвольный набор полей Person.
 * photo_alt принимает и null — бэкенд нормализует null → "" (legacy «Убрать»).
 * ФИО-поля (дельта 20.12.2026): при передаче любого из last_name/first_name/
 * middle_name/name_note — merge с текущими и пересборка name по-канонически.
 */
export type UpdatePersonRequest = Partial<
  Pick<
    Person,
    | 'name'
    | 'last_name'
    | 'first_name'
    | 'middle_name'
    | 'name_note'
    | 'role'
    | 'years'
    | 'bio'
    | 'gender'
    | 'photo'
  >
> & { photo_alt?: string | null }

/** Тело POST /api/people/{id}/blocks. */
export interface CreateBioBlockRequest {
  text: string
  category?: string
  ord?: number
}

/** Тело PATCH /api/blocks/{block_id}: подмножество полей блока. */
export interface UpdateBioBlockRequest {
  text?: string
  category?: string
  ord?: number
}

/** Тело POST /api/people/{id}/media/link. */
export interface CreateMediaLinkRequest {
  /** Локальный путь (файл копируется в data/media/<person_id>/) либо http(s) URL. */
  url_or_path: string
  /** По умолчанию "link" для URL; для путей определяется по расширению. */
  kind?: string
  title?: string
  description?: string
}

export type UiTheme = 'dark' | 'light'

/** Стек UI-шрифта: системный sans / serif / округлый Trebuchet (контракт cd26535). */
export type UiFontFamily = 'sans' | 'serif' | 'round'

/**
 * Настройки интерфейса (GET/PATCH /api/ui/settings). Хранится в meta БД,
 * всегда полный объект; PATCH — частичный. Контракт cd26535 (дельта 20.12):
 * mcp_enabled и font_family добавлены бэкендом; фронт применяет их
 * applySettings-ом (CSS-переменные + флаг доступности MCP).
 */
export interface UiSettings {
  /** Палитра: dark (по умолчанию) / light. */
  theme: UiTheme
  /** Диаметр кружка, px (80–200); от него же масштабируются зазоры layout. */
  circle_size: number
  /** Размер подписей узлов, px (12–20). */
  font_size: number
  /** Сила процедурной текстуры фона (0–1). */
  texture_opacity: number
  /**
   * MCP-интерфейс (/mcp): true — инструменты доступны ИИ по сети;
   * false — сервер отвечает 403 на все запросы к /mcp (контракт cd26535).
   */
  mcp_enabled: boolean
  /** Стек UI-шрифта; применяет CSS-переменная --font-ui (applySettings). */
  font_family: UiFontFamily
}

/** Тело PATCH /api/ui/settings: частичное подмножество ключей. */
export type UpdateUiSettingsRequest = Partial<UiSettings>

/** Тело PATCH /api/family (имя семьи дерева). */
export interface UpdateFamilyNameRequest {
  family_name: string
}

/** Ответ DELETE /api/people/{id} и DELETE /api/media/{id}. */
export interface OkResponse {
  ok: true
}

/**
 * Ответ POST /api/people/{child_id}/parents: при создании ребра — ok + ids;
 * повтор идемпотентен (ребро уже есть) → только {ok: true}.
 */
export interface AddParentResponse extends OkResponse {
  parent_id?: string
  child_id?: string
}

/**
 * Тело POST /api/people/{person_id}/families: создать семью (брачный союз).
 * Ответ — Family (id семьи; повтор идемпотентен: существующая семья
 * возвращается как есть, даты не затираются).
 */
export interface CreateFamilyRequest {
  person_b: string
  marriage_date?: string
  end_date?: string
  end_reason?: '' | 'divorce' | 'death' | 'other'
  note?: string
  marriage_order_a?: number | null
  marriage_order_b?: number | null
}

/** Тело PATCH /api/families/{family_id}: частичное обновление; None не шлём. */
export type UpdateFamilyRequest = Partial<
  Pick<Family, 'marriage_date' | 'end_date' | 'end_reason' | 'note'
    | 'marriage_order_a' | 'marriage_order_b'>
>

/** Ответ GET /api/health. */
export interface HealthResponse {
  status: 'ok'
  people_count: number
}

/** Ответ GET /api/revision — ревизия БД (автообновление фронта при внешних
 * изменениях, 26.12.2026): монотонный счётчик ВСЕХ записей (REST, MCP, сид).
 * Фронт перезагружает дерево и заметки, когда значение меняется. */
export interface RevisionResponse {
  revision: number
}

/** Ответ GET /api/meta — публичные метаданные сервера (security-слой, 21.12.2026). */
export interface ServerMeta {
  network_mode: boolean
  auth_required: boolean
  /** Источник актуального токена для хинта TokenGate (W10, 24.12.2026):
   * 'env'/'file'/null. ЗНАЧЕНИЕ токена в ответ не входит (маршрут публичный).
   * Опционально — страховка от старого сервера без поля. */
  token_source?: 'env' | 'file' | null
  /** Версия приложения (familytree.__version__, 24.12.2026) — единый источник
   * версии для UI (блок «О проекте»). Опционально — страховка от старого
   * сервера без поля. */
  version?: string
}

/** GET/DELETE /api/auth/token (дельта 22.12.2026): статус ключа доступа.
 * source — приоритетный источник актуального токена ('env'/'file'/null).
 * auth_required — ЖИВОЙ статус: presence токена (env или файл) включает
 * auth на всех поверхностях, включая localhost. */
export interface AuthTokenStatus {
  token: string | null
  source: 'env' | 'file' | null
  auth_required: boolean
}

/** Все ошибки API — JSON {"error": "…"} (404/400/422). */
export interface ApiErrorResponse {
  error: string
}
