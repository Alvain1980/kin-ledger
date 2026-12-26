"""SQLite (stdlib sqlite3) — схема и CRUD.

БД хранит ТОЛЬКО метаданные (люди, связи, индекс медиа, meta).
Никаких BLOB. WAL-режим, все запросы параметризованные.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, Optional

from .config import DATA_DIR, DB_PATH, LEGACY_DB_NAME, MEDIA_DIR
from .name_parser import join_person_name, parse_person_name

SCHEMA = """
CREATE TABLE IF NOT EXISTS trees(
    id TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    created_at TEXT,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS people(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    years TEXT NOT NULL DEFAULT '',
    bio TEXT NOT NULL DEFAULT '',
    gender TEXT,
    photo TEXT,
    photo_alt TEXT NOT NULL DEFAULT '',
    last_name TEXT NOT NULL DEFAULT '',
    first_name TEXT NOT NULL DEFAULT '',
    middle_name TEXT NOT NULL DEFAULT '',
    name_note TEXT NOT NULL DEFAULT '',
    tree_id TEXT,
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS parent_child(
    id INTEGER PRIMARY KEY,
    parent_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    UNIQUE(parent_id, child_id)
);

CREATE TABLE IF NOT EXISTS families(
    id TEXT PRIMARY KEY,
    person_a TEXT NOT NULL,
    person_b TEXT NOT NULL,
    marriage_date TEXT DEFAULT '',
    end_date TEXT DEFAULT '',
    end_reason TEXT DEFAULT '' CHECK(end_reason IN ('','divorce','death','other')),
    note TEXT DEFAULT '',
    marriage_order_a INTEGER,
    marriage_order_b INTEGER,
    tree_id TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(person_a, person_b)
);

CREATE TABLE IF NOT EXISTS bio_blocks(
    id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    category TEXT DEFAULT 'life',
    ord INTEGER DEFAULT 0,
    text TEXT DEFAULT '',
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS media(
    id TEXT PRIMARY KEY,
    person_id TEXT REFERENCES people(id) ON DELETE CASCADE,
    kind TEXT CHECK(kind IN ('photo','video','text','doc','link')),
    title TEXT DEFAULT '',
    description TEXT DEFAULT '',
    source_path TEXT,
    url TEXT,
    rotation INTEGER DEFAULT 0,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS meta(
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

PEOPLE_FIELDS = (
    "name", "role", "years", "bio", "gender", "photo", "photo_alt",
    "last_name", "first_name", "middle_name", "name_note",
)
# ФИО-колонки (дельта 20.12.2026): name — вычисляемая display-строка
# «Фамилия Имя Отчество (note)», пересобираемая при каждой записи
# (см. _resolve_person_write).
NAME_PART_FIELDS = ("last_name", "first_name", "middle_name", "name_note")
# TEXT-колонки people, которые pydantic-модель Person объявляет str (не
# Optional): NULL в них ронял GET /api/tree в 500 (латентный баг, qa
# 26.12.2026). С 26.12.2026 защищены NOT NULL'ом в схеме и миграцией
# _ensure_people_not_null (backfill NULL→'' + rebuild для старых БД).
PEOPLE_NOT_NULL_COLS = (
    "name", "role", "years", "bio", "photo_alt",
    "last_name", "first_name", "middle_name", "name_note",
)


def _resolve_person_write(
    fields: dict[str, Any], existing: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    """ФИО-поля → итоговые значения колонок name/last/first/middle/note.

    Два режима входа (решение 20.12.2026, вариант A):
    - Явные поля (любые из last_name/first_name/middle_name/name_note переданы
      не-None): merge с существующими значениями, name пересчитывается формулой
      join_person_name — поля являются источником истины.
    - Legacy (передан только name): name пишется как есть (порядок слов НЕ
      нормализуется — не ломаются seed, smoke-тесты, MCP add_person(name=...)),
      поля заполняются парсером по name; если парсер вернул пустой результат
      (тех-строка/пусто) — поля НЕ трогаются.
    Нормализация порядка слов — только при явной записи полей.
    Возвращает dict колонок (name + 4 поля); в legacy-режиме без name —
    пустой dict.
    """
    fields = dict(fields)
    if existing is None:
        existing = {"name": "", "last_name": "", "first_name": "",
                    "middle_name": "", "name_note": ""}
    # Смешанный payload (name вместе с любым ФИО-полем) отклоняется на слоях
    # REST/MCP (422/error); здесь — защита в глубину: молчаливая потеря
    # переданного name недопустима.
    if (fields.get("name") or "").strip() and any(
            fields.get(f) is not None for f in NAME_PART_FIELDS):
        raise ValueError(
            "name and ФИО fields are mutually exclusive in one request "
            "(REST/MCP validate before the call)")
    if any(fields.get(f) is not None for f in NAME_PART_FIELDS):
        vals = {
            f: (fields[f] if fields.get(f) is not None else existing.get(f, ""))
            for f in NAME_PART_FIELDS
        }
        return {"name": join_person_name(**vals), **vals}
    name = fields.get("name")
    if name is None:
        return {}
    parsed = parse_person_name(name)
    out: dict[str, Any] = {"name": name}
    if any(parsed[f] for f in NAME_PART_FIELDS):
        out.update({f: parsed[f] for f in NAME_PART_FIELDS})
    return out


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------- revision

REVISION_META_KEY = "revision"


def bump_revision(conn: sqlite3.Connection) -> None:
    """Инкремент счётчика ревизии (meta 'revision'); вызывается из get_db и из
    additive-импорта backup.py (пишет своим соединением в обход get_db).

    Вызывать ДО коммита, внутри той же транзакции, что и запись данных —
    читатель видит данные и revision атомарно. Инкремент через SQLite
    (READ COMMITTED + write-lock): параллельные писатели сериализуются,
    пропусков нет.

    Край (M1, ревью 26.12.2026): get_db решает об инкременте по
    conn.total_changes, который кумулятивен и НЕ уменьшается при
    conn.rollback() — если пользовательский код внутри with get_db() сам
    откатил транзакцию, revision всё равно вырастет. Безвредно: лишний
    reload фронта (перечитал то же состояние), данные не искажаются;
    пин-тест — tests/test_revision.py.
    """
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, '1') "
        "ON CONFLICT(key) DO UPDATE SET value = CAST(meta.value AS INTEGER) + 1",
        (REVISION_META_KEY,),
    )


def get_revision(conn: sqlite3.Connection) -> int:
    """Монотонная «сигнатура изменений» БД — ФОРМАТ: целое ЧИСЛО (int).

    Счётчик инкрементов всех записей БД (ключ 'revision' в meta). Растёт при
    ЛЮБОЙ записи через get_db (REST, MCP, прямой SQL — один инкремент на
    DML-транзакцию). На полностью пустой БД без записей счётчика в meta нет →
    0 (seed_if_empty на пустой БД — no-op, записей не делает). Почему не
    MAX(updated_at):
    now_iso() имеет точность до секунды (две записи в одну секунду дали бы
    одинаковое значение), а при удалении строк MAX немонотонен — счётчик
    растёт при ЛЮБОЙ записи и не откатывается.
    """
    raw = get_meta(conn, REVISION_META_KEY)
    if raw is None:
        return 0
    try:
        return int(raw)
    except ValueError:
        return 0


def _rename_legacy_db() -> None:
    """Legacy-авто rename файла БД familytree.db → kinledger.db (24.12.2026).

    Сценарий апгрейда существующей установки (v0.1.0–0.2.0): в DATA_DIR лежит
    старый familytree.db, актуального kinledger.db НЕТ — переименовываем старый
    файл, данные сохраняются. Вызывается из init_db до первого sqlite3.connect.
    Если есть ОБА файла — используется kinledger.db, старый НЕ трогается и НЕ
    удаляется. WAL-спутники (-wal/-shm) переименовываются следом best-effort:
    WAL привязан к имени файла БД, иначе нечекпоинтные транзакции после аварии
    потерялись бы при открытии БД под новым именем.
    """
    legacy = DATA_DIR / LEGACY_DB_NAME
    if DB_PATH.exists() or not legacy.is_file():
        return
    try:
        legacy.rename(DB_PATH)
    except OSError as exc:
        print(
            f"[Kin Ledger] WARNING: не удалось переименовать legacy-БД "
            f"{legacy} -> {DB_PATH} ({exc}); файл БД не переименован.",
            flush=True,
        )
        return
    for suffix in ("-wal", "-shm"):
        src = legacy.with_name(legacy.name + suffix)
        if not src.exists():
            continue
        try:
            src.rename(DB_PATH.with_name(DB_PATH.name + suffix))
        except OSError as exc:
            print(
                f"[Kin Ledger] WARNING: не удалось переименовать "
                f"WAL-спутник {src} ({exc}).",
                flush=True,
            )


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    """Коннекст-менеджер: один коммит в конце, откат при ошибке.

    Ревизия (автообновление фронта, 26.12.2026): если транзакция что-то
    записала (total_changes вырос — DML без учёта SELECT), перед коммитом
    инкрементим счётчик ревизии (meta 'revision'). Так ЛЮБАЯ запись —
    REST, MCP, сид, прямой SQL — поднимает revision в одной транзакции;
    read-only транзакции счётчик не трогают.

    Край (M1, ревью 26.12.2026): conn.total_changes кумулятивен на
    соединение и НЕ уменьшается при conn.rollback() — если пользовательский
    код внутри with get_db() сам откатил транзакцию, revision всё равно
    вырастет (лишний reload фронта, безвредно; пин-тест —
    tests/test_revision.py).
    """
    conn = _connect()
    # total_changes кумулятивен на соединение; соединение создаётся НОВЫМ на
    # каждый get_db, поэтому changes_before фактически всегда 0. Сравнение
    # «после > до» оставлено явным: смысл «инкрементим, только если
    # транзакция что-то записала» читается без знания про новизну соединения.
    changes_before = conn.total_changes
    try:
        yield conn
        if conn.total_changes > changes_before:
            bump_revision(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Создаёт каталоги и схему (идемпотентно), мигрирует старые БД."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    _rename_legacy_db()  # до первого connect: familytree.db -> kinledger.db
    with get_db() as conn:
        conn.executescript(SCHEMA)
        _migrate_trees(conn)
        _migrate_tree_notes(conn)
        _migrate_bio_blocks(conn)
        _migrate_families(conn)
        _ensure_family_marriage_orders(conn)
        _migrate_media_rotation(conn)
        _migrate_people_names(conn)
        _ensure_people_not_null(conn)
        # индекс создаём после миграции: у старой БД колонки tree_id ещё нет
        conn.execute("CREATE INDEX IF NOT EXISTS idx_people_tree ON people(tree_id)")


def _migrate_trees(conn: sqlite3.Connection) -> None:
    """Миграция на многодеревья: people.tree_id + назначение сирот.

    Для старой БД (таблица people без колонки tree_id) добавляет колонку и
    сажает всех людей без дерева в дефолтное (первое) дерево — реальная семья
    остаётся целой. Для новой БД колонка уже есть, людей ещё нет — no-op.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(people)")}
    if "tree_id" not in cols:
        conn.execute("ALTER TABLE people ADD COLUMN tree_id TEXT")
    orphans = conn.execute(
        "SELECT COUNT(*) FROM people WHERE tree_id IS NULL"
    ).fetchone()[0]
    if not orphans:
        return
    first = conn.execute("SELECT id FROM trees ORDER BY rowid LIMIT 1").fetchone()
    if first is not None:
        tree_id = first["id"]
    else:
        tree_id = uuid.uuid4().hex
        family = get_meta(conn, "family_name", "") or "Семья"
        conn.execute(
            "INSERT INTO trees(id, name, created_at) VALUES(?, ?, ?)",
            (tree_id, family, now_iso()),
        )
    # P1-4 (23.12.2026): WHERE tree_id IS NULL — трогаем ТОЛЬКО сирот. Без
    # WHERE при наличии хотя бы одной сироты миграция переприсваивала tree_id
    # ВСЕМ людям, тихо стирая привязку к их родным деревьям.
    conn.execute(
        "UPDATE people SET tree_id = ? WHERE tree_id IS NULL", (tree_id,)
    )
    # Коммит: освободить write-лок, иначе PRAGMA wal_checkpoint в
    # _migrate_families/_migrate_bio_blocks упадёт с «database table is locked»
    # (открытая транзакция UPDATE сирот держит лок при wal_checkpoint TRUNCATE).
    conn.commit()


def _migrate_bio_blocks(conn: sqlite3.Connection) -> None:
    """Миграция people.bio → bio_blocks (дельта контракта 15.12.2026).

    Идемпотентна: блок создаётся только людям с непустым bio и нулём блоков.
    До первого мигрирующего запуска (когда данных реально что-то переносится)
    копия БД сохраняется в data/backups/ — страховка от потери данных.
    """
    rows = conn.execute(
        "SELECT p.id, p.bio FROM people p "
        "WHERE p.bio != '' AND NOT EXISTS ("
        "  SELECT 1 FROM bio_blocks b WHERE b.person_id = p.id)"
    ).fetchall()
    if not rows:
        return
    # WAL-чекпоинт: копия файла на диске должна содержать все данные
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    shutil.copy2(DB_PATH, backup_dir / f"{DB_PATH.name}.pre-bioblocks-{ts}")
    ts_now = now_iso()
    for row in rows:
        conn.execute(
            "INSERT INTO bio_blocks(id, person_id, category, ord, text, created_at, updated_at) "
            "VALUES(?, ?, 'legacy', 0, ?, ?, ?)",
            (uuid.uuid4().hex, row["id"], row["bio"], ts_now, ts_now),
        )
        conn.execute("UPDATE people SET bio = '' WHERE id = ?", (row["id"],))


def _migrate_families(conn: sqlite3.Connection) -> None:
    """Миграция spouse → families (дельта контракта 18.12.2026: семья = объект
    с периодами брака, а не ребро).

    Идемпотентна: работает только если таблица spouse ещё существует (старая
    БД). До переноса копия БД сохраняется в data/backups/ (как в
    _migrate_bio_blocks). В той же транзакции: пары переносятся в families
    (tree_id берётся у человека person_a), затем spouse удаляется. Пары
    нормализуются (person_a < person_b) — как делал старый add_spouse.
    """
    has_spouse = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'spouse'"
    ).fetchone()
    if has_spouse is None:
        # Новая схема уже на месте: доверяем колонку note (старые БД между
        # релизами families и добавления note мигрируют через ALTER).
        _ensure_family_note(conn)
        return
    # WAL-чекпоинт: копия файла на диске должна содержать все данные
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    backup_dir = DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    shutil.copy2(DB_PATH, backup_dir / f"{DB_PATH.name}.pre-families-{ts}")
    ts_now = now_iso()
    rows = conn.execute("SELECT person_a, person_b FROM spouse ORDER BY rowid").fetchall()
    for row in rows:
        person_a, person_b = sorted((row["person_a"], row["person_b"]))
        tree_row = conn.execute(
            "SELECT tree_id FROM people WHERE id = ?", (person_a,)
        ).fetchone()
        tree_id = tree_row["tree_id"] if tree_row else None
        conn.execute(
            "INSERT OR IGNORE INTO families"
            "(id, person_a, person_b, marriage_date, end_date, end_reason, note,"
            " tree_id, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (uuid.uuid4().hex, person_a, person_b, "", "", "", "",
             tree_id, ts_now, ts_now),
        )
    conn.execute("DROP TABLE spouse")


def _ensure_family_note(conn: sqlite3.Connection) -> None:
    """Колонка note для БД, созданных до её появления (ALTER, идемпотентно)."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(families)")}
    if "note" not in cols:
        conn.execute("ALTER TABLE families ADD COLUMN note TEXT DEFAULT ''")


def _ensure_family_marriage_orders(conn: sqlite3.Connection) -> None:
    """Персонные порядковые номера брака: marriage_order_a/_b (ALTER, идемпотентно).

    Требование владельца 26.12.2026: номер брака задаётся для КАЖДОГО человека
    в связи — для одного супруга это 1-й брак, для другого 3-й. Три варианта
    старой БД (PRAGMA table_info — источник истины):
    - нет ни одной из колонок (БД до фичи «браки») → добавить обе;
    - есть старая ОДНА колонка `marriage_order` (её могла добавить EXE-сборка
      16:38 на чью-то БД) → RENAME COLUMN в `marriage_order_a` (значение
      относилось к паре целиком; приписываем person_a — первому партнёру
      нормализованной пары), затем добавить `marriage_order_b`;
    - уже есть обе — no-op.
    NULL = «неизвестен», backfill-UPDATE не нужен. Образец _ensure_family_note.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(families)")}
    if "marriage_order" in cols:
        conn.execute(
            "ALTER TABLE families RENAME COLUMN marriage_order TO marriage_order_a"
        )
        cols.discard("marriage_order")
        cols.add("marriage_order_a")
    if "marriage_order_a" not in cols:
        conn.execute("ALTER TABLE families ADD COLUMN marriage_order_a INTEGER")
    if "marriage_order_b" not in cols:
        conn.execute("ALTER TABLE families ADD COLUMN marriage_order_b INTEGER")


def _migrate_tree_notes(conn: sqlite3.Connection) -> None:
    """Колонка notes для БД, созданных до фичи «Заметки» (ALTER, идемпотентно).

    Образец _ensure_family_note: существующие деревья получают '' из DEFAULT
    (отдельный backfill-UPDATE не нужен). Per-tree заметки, 25.12.2026.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(trees)")}
    if "notes" not in cols:
        conn.execute("ALTER TABLE trees ADD COLUMN notes TEXT DEFAULT ''")


def _migrate_media_rotation(conn: sqlite3.Connection) -> None:
    """Колонка rotation для таблицы media (ручной поворот фото, дельта 20.12.2026).

    Для старой БД (таблица media без колонки rotation) добавляет колонку с
    дефолтом 0 — у существующих медиа поворот не задан. Идемпотентна: если
    колонка уже есть, no-op.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(media)")}
    if "rotation" not in cols:
        conn.execute("ALTER TABLE media ADD COLUMN rotation INTEGER DEFAULT 0")


def _migrate_people_names(conn: sqlite3.Connection) -> None:
    """Колонки last_name/first_name/middle_name/name_note для people
    (разбивка ФИО, дельта 20.12.2026, вариант A).

    Идемпотентна: каждая колонка добавляется под проверкой PRAGMA table_info;
    существующие строки получают '' из DEFAULT (отдельный backfill-UPDATE для
    колонок не нужен). Затем parse-backfill: для строк с name != '' и пустыми
    тремя полями прогоняется парсер, записываются поля + note; ambiguous-случаи
    и тех-строки логируются (не падают). name при миграции НЕ изменяется:
    display-строки остаются как есть (нормализация порядка — только при явной
    записи полей), поэтому живые записи вроде «Анатольевич
    Пётр» сохраняют исходный name, но получают корректные поля.
    """
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(people)")}
    for col in NAME_PART_FIELDS:
        if col not in cols:
            conn.execute(f"ALTER TABLE people ADD COLUMN {col} TEXT DEFAULT ''")
    # Parse-backfill: только строки, где поля ещё не заполнены.
    rows = conn.execute(
        "SELECT id, name FROM people WHERE name != '' "
        "AND last_name = '' AND first_name = '' AND middle_name = ''"
    ).fetchall()
    for row in rows:
        parsed = parse_person_name(row["name"])
        if not any(parsed[f] for f in NAME_PART_FIELDS):
            continue  # тех-строка/пусто — поля не трогаем (legacy-поведение)
        conn.execute(
            "UPDATE people SET last_name = ?, first_name = ?, middle_name = ?,"
            " name_note = ? WHERE id = ?",
            (parsed["last_name"], parsed["first_name"], parsed["middle_name"],
             parsed["name_note"], row["id"]),
        )
        if parsed["ambiguous"]:
            print(
                f"[familytree] миграция ФИО: неоднозначный разбор "
                f"{row['name']!r} -> last={parsed['last_name']!r} "
                f"first={parsed['first_name']!r} middle={parsed['middle_name']!r} "
                f"(рекомендуется ручная проверка)"
            )


def _ensure_people_not_null(conn: sqlite3.Connection) -> None:
    """NOT NULL для TEXT-колонок people, объявленных str в модели (26.12.2026).

    Латентный баг (находка qa 26.12.2026): старая схема допускала NULL в этих
    колонках, а pydantic Person требует str — один ряд с NULL ронял ВЕСЬ
    GET /api/tree в 500 (ResponseValidationError). Штатный путь бэкенда всегда
    пишет '', но прямой SQL/импорт/миграция NULL создать могли. Защита на
    уровне БД: backfill NULL→'' и rebuild таблицы с NOT NULL (sqlite не умеет
    добавить NOT NULL существующей колонке через ALTER — классические 12 шагов).

    Идемпотентна: источник истины — notnull-флаги PRAGMA table_info.
    foreign_keys выключается на время rebuild: при ON DROP TABLE people
    срабатывает неявный DELETE и каскадно уносит parent_child/bio_blocks/
    media (PRAGMA foreign_keys — no-op внутри транзакции, поэтому выставляем
    его после commit, до BEGIN rebuild'а). Индекс idx_people_tree теряется
    вместе со старой таблицей и пересоздаётся в init_db после миграций.
    """
    info = {
        r["name"]: r["notnull"]
        for r in conn.execute("PRAGMA table_info(people)")
    }
    if not info or all(info.get(c) for c in PEOPLE_NOT_NULL_COLS):
        return
    # Старой/синтетической БД могли не хватать колонок — доводим до полного
    # набора (та же конвенция, что у _migrate_people_names/_ensure_family_note):
    # ФИО-колонки с DEFAULT '', остальные — plain TEXT (NULL в них легален).
    for col in PEOPLE_NOT_NULL_COLS:
        if col not in info:
            conn.execute(f"ALTER TABLE people ADD COLUMN {col} TEXT DEFAULT ''")
    for col, ddl in (
        ("gender", "gender TEXT"),
        ("photo", "photo TEXT"),
        ("tree_id", "tree_id TEXT"),
        ("created_at", "created_at TEXT"),
        ("updated_at", "updated_at TEXT"),
    ):
        if col not in info:
            conn.execute(f"ALTER TABLE people ADD COLUMN {ddl}")
    conn.commit()  # освободить write-лок: PRAGMA — no-op внутри транзакции
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN")
        for col in PEOPLE_NOT_NULL_COLS:
            conn.execute(f"UPDATE people SET {col} = '' WHERE {col} IS NULL")
        conn.execute(
            "CREATE TABLE people_new("
            "id TEXT PRIMARY KEY,"
            "name TEXT NOT NULL DEFAULT '',"
            "role TEXT NOT NULL DEFAULT '',"
            "years TEXT NOT NULL DEFAULT '',"
            "bio TEXT NOT NULL DEFAULT '',"
            "gender TEXT,"
            "photo TEXT,"
            "photo_alt TEXT NOT NULL DEFAULT '',"
            "last_name TEXT NOT NULL DEFAULT '',"
            "first_name TEXT NOT NULL DEFAULT '',"
            "middle_name TEXT NOT NULL DEFAULT '',"
            "name_note TEXT NOT NULL DEFAULT '',"
            "tree_id TEXT,"
            "created_at TEXT,"
            "updated_at TEXT)"
        )
        cols = (
            "id, name, role, years, bio, gender, photo, photo_alt,"
            " last_name, first_name, middle_name, name_note,"
            " tree_id, created_at, updated_at"
        )
        conn.execute(
            f"INSERT INTO people_new ({cols}) SELECT {cols} FROM people"
        )
        conn.execute("DROP TABLE people")
        conn.execute("ALTER TABLE people_new RENAME TO people")
        conn.execute("COMMIT")
    finally:
        conn.execute("PRAGMA foreign_keys=ON")


# ---------------------------------------------------------------- trees

def list_trees(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Все деревья в порядке создания (rowid)."""
    rows = conn.execute(
        "SELECT id, name, created_at FROM trees ORDER BY rowid"
    ).fetchall()
    return [dict(r) for r in rows]


def get_first_tree(conn: sqlite3.Connection) -> Optional[dict[str, Any]]:
    """Первое (дефолтное) дерево или None."""
    row = conn.execute(
        "SELECT id, name, created_at FROM trees ORDER BY rowid LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def get_tree_row(conn: sqlite3.Connection, tree_id: str) -> Optional[dict[str, Any]]:
    row = conn.execute(
        "SELECT id, name, created_at FROM trees WHERE id = ?", (tree_id,)
    ).fetchone()
    return dict(row) if row else None


def create_tree(conn: sqlite3.Connection, name: str, id: Optional[str] = None) -> dict[str, Any]:
    tid = id or uuid.uuid4().hex
    conn.execute(
        "INSERT INTO trees(id, name, created_at) VALUES(?,?,?)",
        (tid, name, now_iso()),
    )
    return get_tree_row(conn, tid)  # type: ignore[return-value]


def rename_tree(conn: sqlite3.Connection, tree_id: str, name: str) -> Optional[dict[str, Any]]:
    cur = conn.execute("UPDATE trees SET name = ? WHERE id = ?", (name, tree_id))
    if cur.rowcount == 0:
        return None
    return get_tree_row(conn, tree_id)


def delete_tree(conn: sqlite3.Connection, tree_id: str) -> bool:
    """Удаляет дерево и всех его людей. families без FK-каскада чистится явно."""
    if get_tree_row(conn, tree_id) is None:
        return False
    person_ids = [
        r["id"] for r in conn.execute(
            "SELECT id FROM people WHERE tree_id = ?", (tree_id,)
        ).fetchall()
    ]
    for pid in person_ids:
        # parent_child + media уходят по CASCADE, families — явно в delete_person_row
        delete_person_row(conn, pid)
    conn.execute("DELETE FROM trees WHERE id = ?", (tree_id,))
    return True


def get_tree_notes(conn: sqlite3.Connection, tree_id: str) -> Optional[str]:
    """Текст заметок дерева; None — дерево не найдено.

    NULL в колонке (гипотетический legacy) нормализуем в '' — ответный
    контракт TreeNotes.notes — str.
    """
    row = conn.execute(
        "SELECT notes FROM trees WHERE id = ?", (tree_id,)
    ).fetchone()
    if row is None:
        return None
    return row["notes"] if row["notes"] is not None else ""


def set_tree_notes(conn: sqlite3.Connection, tree_id: str, notes: str) -> bool:
    """Полная замена текста заметок дерева; False — дерево не найдено."""
    cur = conn.execute(
        "UPDATE trees SET notes = ? WHERE id = ?", (notes, tree_id)
    )
    return cur.rowcount > 0


# ---------------------------------------------------------------- people

def list_people_in_tree(conn: sqlite3.Connection, tree_id: str) -> list[dict[str, Any]]:
    """Люди одного дерева (для скоупинга GET /api/tree)."""
    rows = conn.execute(
        "SELECT * FROM people WHERE tree_id = ? ORDER BY name COLLATE NOCASE",
        (tree_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def create_person_row(
    conn: sqlite3.Connection,
    *,
    name: Optional[str] = None,
    role: str = "",
    years: str = "",
    bio: str = "",
    gender: Optional[str] = None,
    photo: Optional[str] = None,
    photo_alt: str = "",
    last_name: Optional[str] = None,
    first_name: Optional[str] = None,
    middle_name: Optional[str] = None,
    name_note: Optional[str] = None,
    id: Optional[str] = None,
    tree_id: Optional[str] = None,
) -> dict[str, Any]:
    pid = id or uuid.uuid4().hex
    ts = now_iso()
    if tree_id is None:
        first = get_first_tree(conn)
        tree_id = first["id"] if first else None
    # ФИО (дельта 20.12.2026): режим входа определяется в _resolve_person_write
    # (явные поля → merge + пересчёт name; legacy name → как есть + парсер).
    parts = _resolve_person_write({
        "name": name,
        "last_name": last_name,
        "first_name": first_name,
        "middle_name": middle_name,
        "name_note": name_note,
    })
    conn.execute(
        "INSERT INTO people(id, name, role, years, bio, gender, photo, photo_alt,"
        " last_name, first_name, middle_name, name_note,"
        " created_at, updated_at, tree_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, parts.get("name", ""), role, years, bio, gender, photo, photo_alt,
         parts.get("last_name", ""), parts.get("first_name", ""),
         parts.get("middle_name", ""), parts.get("name_note", ""),
         ts, ts, tree_id),
    )
    return get_person_row(conn, pid)  # type: ignore[return-value]


def get_person_row(conn: sqlite3.Connection, pid: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM people WHERE id = ?", (pid,)).fetchone()
    return dict(row) if row else None


def list_people_rows(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM people ORDER BY name COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows]


def search_people_rows(
    conn: sqlite3.Connection, query: str, tree_id: Optional[str] = None
) -> list[dict[str, Any]]:
    """Поиск по подстроке в name/role/years/bio и ФИО-полях, регистронезависимо.

    Matching на Python'е: SQLite lower()/LIKE складывают регистр только
    для ASCII, поэтому кириллица через LIKE не ищется. Таблица маленькая
    (семейный размер) — полный проход по строкам дёшев.
    С дельты 20.12.2026 ищется и в ФИО-полях (last_name/first_name/middle_name/
    name_note): поля обычно подстроки name, но проверяются независимо — колонки
    источник истины (name_note — паритет с фронтовым personFilter, матчит и по нему).
    tree_id (опционально, директива 25.12.2026): ограничить выборку людьми
    одного дерева (SQL WHERE tree_id = ? — матчинг запроса уже только по ним);
    None — поиск по всем деревьям (как раньше, backward-compat).
    """
    q = query.strip().lower()
    if tree_id is not None:
        if not q:
            return list_people_in_tree(conn, tree_id)
        sql, params = "SELECT * FROM people WHERE tree_id = ?", (tree_id,)
    else:
        if not q:
            return list_people_rows(conn)
        sql, params = "SELECT * FROM people", ()
    # bio переехал в блоки — поиск заглядывает и в текст блоков
    blocks_text: dict[str, str] = {}
    for b in conn.execute("SELECT person_id, text FROM bio_blocks"):
        blocks_text[b["person_id"]] = (
            blocks_text.get(b["person_id"], "") + "\n" + (b["text"] or "")
        )
    out = []
    for row in conn.execute(sql, params):
        cols = row.keys()
        name_parts = " ".join(
            (row[k] or "") for k in ("last_name", "first_name", "middle_name",
                                     "name_note")
            if k in cols
        ).lower()
        if q in (row["name"] or "").lower() or q in (row["role"] or "").lower() \
                or q in (row["years"] or "").lower() or q in (row["bio"] or "").lower() \
                or q in name_parts \
                or q in blocks_text.get(row["id"], "").lower():
            out.append(dict(row))
    return sorted(out, key=lambda p: (p["name"] or "").lower())


def find_person_by_name(conn: sqlite3.Connection, name: str) -> Optional[dict[str, Any]]:
    """Точное совпадение имени без учёта регистра (включая кириллицу)."""
    q = name.strip().lower()
    if not q:
        return None
    for row in conn.execute("SELECT * FROM people"):
        if (row["name"] or "").lower() == q:
            return dict(row)
    return None


def update_person_row(
    conn: sqlite3.Connection, pid: str, fields: dict[str, Any]
) -> Optional[dict[str, Any]]:
    """Частичное обновление допустимых полей people (PEOPLE_FIELDS).

    ФИО (дельта 20.12.2026): если передано хотя бы одно из
    last_name/first_name/middle_name/name_note — merge с существующими
    значениями и пересчёт name (join_person_name); если передан только name —
    legacy-режим: name пишется как есть, поля заполняются парсером по name
    (см. _resolve_person_write).
    """
    clean = {k: v for k, v in fields.items() if k in PEOPLE_FIELDS}
    if not clean:
        return get_person_row(conn, pid)
    name_keys = {"name", *NAME_PART_FIELDS}
    if any(clean.get(k) is not None for k in name_keys):
        existing = get_person_row(conn, pid)
        if existing is None:
            return None
        clean.update(_resolve_person_write(
            {k: clean[k] for k in name_keys if k in clean}, existing=existing
        ))
    clean["updated_at"] = now_iso()
    sets = ", ".join(f"{k} = ?" for k in clean)
    cur = conn.execute(
        f"UPDATE people SET {sets} WHERE id = ?", (*clean.values(), pid)
    )
    if cur.rowcount == 0:
        return None
    return get_person_row(conn, pid)


def delete_person_row(conn: sqlite3.Connection, pid: str) -> bool:
    # families без FK-каскада: чистим линки удалённого человека явно
    conn.execute(
        "DELETE FROM families WHERE person_a = ? OR person_b = ?", (pid, pid)
    )
    # media/bio_blocks/parent_child — каскадом по FK. Файлы медиа на диске не
    # трогаем здесь: вызывающий собирает пути через collect_media_source_paths
    # ДО удаления и удаляет файлы после коммита (delete_media_files) — P2-10.
    cur = conn.execute("DELETE FROM people WHERE id = ?", (pid,))
    return cur.rowcount > 0


# ------------------------------------------------------------- relations

def add_parent_child(conn: sqlite3.Connection, parent_id: str, child_id: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO parent_child(parent_id, child_id) VALUES(?,?)",
        (parent_id, child_id),
    )


def remove_parent_child(conn: sqlite3.Connection, parent_id: str, child_id: str) -> bool:
    cur = conn.execute(
        "DELETE FROM parent_child WHERE parent_id = ? AND child_id = ?",
        (parent_id, child_id),
    )
    return cur.rowcount > 0


def _collect_descendants(conn: sqlite3.Connection, pid: str) -> set[str]:
    """Все потомки pid (дети, внуки, …) в графе родитель→ребёнок.

    Обход с множеством посещённых: завершается даже если в графе уже есть цикл.
    """
    result: set[str] = set()
    stack = [pid]
    while stack:
        for child in children_of(conn, stack.pop()):
            if child["id"] not in result:
                result.add(child["id"])
                stack.append(child["id"])
    return result


def validate_parent_child(
    conn: sqlite3.Connection, parent_id: str, child_id: str
) -> Optional[str]:
    """Валидация ребра parent_child (P1-5, 23.12.2026): общий валидатор для
    REST add_parent/create_person и MCP add_relationship/add_person. До фикса
    эти проверки (self-loop, цикл, cross-tree) были только в REST — MCP
    создавал такие рёбра молча.

    Возвращает сообщение об ошибке или None (ребро допустимо). Existence
    проверяется вне (вызывающий уже отклонил unknown id); сообщения — как в
    замороженном контракте (API_CONTRACT.md).
    """
    parent = get_person_row(conn, parent_id)
    child = get_person_row(conn, child_id)
    if parent is None or child is None:
        return f"unknown person id: {parent_id if parent is None else child_id}"
    if parent_id == child_id:
        return "cannot be own parent"
    # Cross-tree: родитель и ребёнок должны быть в одном дереве.
    if parent.get("tree_id") != child.get("tree_id"):
        return (
            f"cross-tree link not allowed: parent tree "
            f"{parent.get('tree_id')} != child tree {child.get('tree_id')}"
        )
    # Цикл: родитель не должен быть потомком ребёнка — иначе ребро
    # замкнёт петлю в графе (ребёнок станет предком собственного родителя).
    if parent_id in _collect_descendants(conn, child_id):
        return "cycle detected: parent is a descendant"
    return None


def add_family(
    conn: sqlite3.Connection,
    a: str,
    b: str,
    *,
    marriage_date: str = "",
    end_date: str = "",
    end_reason: str = "",
    note: str = "",
    marriage_order_a: Optional[int] = None,
    marriage_order_b: Optional[int] = None,
) -> dict[str, Any]:
    """Создать семью (линк пары). Нормализация: person_a < person_b (лекс.).

    Идемпотентна по паре (UNIQUE): если семья уже есть — возвращается она.
    marriage_order_a/marriage_order_b — персонные порядковые номера брака
    (целое >= 1): для person_a и person_b РАЗДЕЛЬНО (у супругов номер может
    различаться); None — не задан (NULL = «неизвестен»). Валидация >= 1 — на
    уровне роутов/тулов. Номера привязаны к СОХРАНЁННОЙ нормализованной паре.
    """
    person_a, person_b = sorted((a, b))
    row = conn.execute(
        "SELECT * FROM families WHERE person_a = ? AND person_b = ?",
        (person_a, person_b),
    ).fetchone()
    if row is not None:
        return dict(row)
    tree_row = conn.execute(
        "SELECT tree_id FROM people WHERE id = ?", (person_a,)
    ).fetchone()
    tree_id = tree_row["tree_id"] if tree_row else None
    ts = now_iso()
    fid = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO families(id, person_a, person_b, marriage_date, end_date,"
        " end_reason, note, marriage_order_a, marriage_order_b, tree_id,"
        " created_at, updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (fid, person_a, person_b, marriage_date, end_date, end_reason, note,
         marriage_order_a, marriage_order_b, tree_id, ts, ts),
    )
    return get_family(conn, fid)  # type: ignore[return-value]


def remove_family(conn: sqlite3.Connection, family_id: str) -> bool:
    cur = conn.execute("DELETE FROM families WHERE id = ?", (family_id,))
    return cur.rowcount > 0


def remove_family_by_pair(conn: sqlite3.Connection, a: str, b: str) -> bool:
    person_a, person_b = sorted((a, b))
    cur = conn.execute(
        "DELETE FROM families WHERE person_a = ? AND person_b = ?",
        (person_a, person_b),
    )
    return cur.rowcount > 0


def get_family(conn: sqlite3.Connection, family_id: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM families WHERE id = ?", (family_id,)).fetchone()
    return dict(row) if row else None


def update_family(
    conn: sqlite3.Connection,
    family_id: str,
    *,
    marriage_date: Optional[str] = None,
    end_date: Optional[str] = None,
    end_reason: Optional[str] = None,
    note: Optional[str] = None,
    marriage_order_a: Optional[int] = None,
    marriage_order_b: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Частично обновить семью; None-поля не трогаем (паритет PATCH).

    marriage_order_a/marriage_order_b: явное значение — персонный порядковый
    номер брака для person_a/person_b соответственно (>= 1, валидация на
    уровне роутов); None — не трогаем (сброс в «неизвестен» не
    поддерживается). Поля независимо: null у одного не трогает другой.
    """
    sets: list[str] = []
    params: list[Any] = []
    if marriage_date is not None:
        sets.append("marriage_date = ?")
        params.append(marriage_date)
    if end_date is not None:
        sets.append("end_date = ?")
        params.append(end_date)
    if end_reason is not None:
        sets.append("end_reason = ?")
        params.append(end_reason)
    if note is not None:
        sets.append("note = ?")
        params.append(note)
    if marriage_order_a is not None:
        sets.append("marriage_order_a = ?")
        params.append(marriage_order_a)
    if marriage_order_b is not None:
        sets.append("marriage_order_b = ?")
        params.append(marriage_order_b)
    if not sets:
        return get_family(conn, family_id)
    sets.append("updated_at = ?")
    params.append(now_iso())
    params.append(family_id)
    cur = conn.execute(f"UPDATE families SET {', '.join(sets)} WHERE id = ?", params)
    if cur.rowcount == 0:
        return None
    return get_family(conn, family_id)


def parents_of(conn: sqlite3.Connection, pid: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT p.* FROM people p JOIN parent_child pc ON p.id = pc.parent_id "
        "WHERE pc.child_id = ? ORDER BY p.name COLLATE NOCASE",
        (pid,),
    ).fetchall()
    return [dict(r) for r in rows]


def children_of(conn: sqlite3.Connection, pid: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT p.* FROM people p JOIN parent_child pc ON p.id = pc.child_id "
        "WHERE pc.parent_id = ? ORDER BY p.name COLLATE NOCASE",
        (pid,),
    ).fetchall()
    return [dict(r) for r in rows]


def families_of(conn: sqlite3.Connection, pid: str) -> list[dict[str, Any]]:
    """Семьи, где персона — один из партнёров (в любом порядке пары)."""
    rows = conn.execute(
        "SELECT * FROM families WHERE person_a = ? OR person_b = ? ORDER BY rowid",
        (pid, pid),
    ).fetchall()
    return [dict(r) for r in rows]


def list_parent_child(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT parent_id, child_id FROM parent_child ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]


def list_families(
    conn: sqlite3.Connection, tree_id: Optional[str] = None
) -> list[dict[str, Any]]:
    """Все семьи (или одного дерева — скоупинг GET /api/tree)."""
    if tree_id is None:
        rows = conn.execute("SELECT * FROM families ORDER BY rowid").fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM families WHERE tree_id = ? ORDER BY rowid", (tree_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def compute_generations(conn: sqlite3.Connection) -> dict[str, int]:
    """gen(p) = 0, если родителей нет; иначе 1 + max(gen(родителей)).

    Итеративный обход (явный стек + мемоизация) — ревью 25.12 (#7):
    рекурсивная gen() падала RecursionError на цепочках из >1000
    поколений (глубина рекурсии ~число поколений) — 500 на GET /api/tree.
    Семантика прежняя: guard-множество на текущем пути — при цикле ветка
    обрывается (вклад 0), результат мемоизируется.

    Фрейм стека: [pid, индекс следующего родителя, max gen(родителей) до
    текущего]. Родитель в мемо → его gen идёт в best; родитель в процессе
    (цикл) → вклад 0; иначе — спуск в его фрейм. При финализации фрейма
    его значение вносится в best фрейма-родителя: стек — это путь DFS,
    после pop вершина всегда фрейм того, кто его поставил.
    """
    parents: dict[str, list[str]] = {}
    for r in conn.execute("SELECT parent_id, child_id FROM parent_child"):
        parents.setdefault(r["child_id"], []).append(r["parent_id"])
    ids = [r["id"] for r in conn.execute("SELECT id FROM people")]

    memo: dict[str, int] = {}
    in_progress: set[str] = set()
    stack: list[list[Any]] = []
    for pid in ids:
        if pid in memo:
            continue
        stack.append([pid, 0, 0])
        in_progress.add(pid)
        while stack:
            frame = stack[-1]
            node, i, best = frame
            ps = parents.get(node, [])
            if i < len(ps):
                parent = ps[i]
                frame[1] = i + 1
                if parent in memo:
                    frame[2] = max(frame[2], memo[parent])
                elif parent not in in_progress:
                    stack.append([parent, 0, 0])
                    in_progress.add(parent)
                # parent в in_progress — цикл: ветка обрывается (вклад 0)
                continue
            in_progress.discard(node)
            memo[node] = 0 if not ps else 1 + best
            stack.pop()
            if stack:  # gen ребёнка — в best фрейма-родителя
                parent_frame = stack[-1]
                parent_frame[2] = max(parent_frame[2], memo[node])
    return memo


# ----------------------------------------------------------- bio blocks

def list_bio_blocks(conn: sqlite3.Connection, person_id: str) -> list[dict[str, Any]]:
    """Блоки биографии человека, отсортированные по ord, затем created_at."""
    rows = conn.execute(
        "SELECT * FROM bio_blocks WHERE person_id = ? ORDER BY ord, created_at, id",
        (person_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def get_bio_block(conn: sqlite3.Connection, block_id: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM bio_blocks WHERE id = ?", (block_id,)).fetchone()
    return dict(row) if row else None


def create_bio_block(
    conn: sqlite3.Connection,
    person_id: str,
    text: str,
    category: str = "life",
    ord: Optional[int] = None,
) -> dict[str, Any]:
    """Создать блок биографии. ord по умолчанию — следующий после максимума."""
    if ord is None:
        row = conn.execute(
            "SELECT COALESCE(MAX(ord), -1) + 1 AS next_ord FROM bio_blocks WHERE person_id = ?",
            (person_id,),
        ).fetchone()
        ord = int(row["next_ord"])
    ts = now_iso()
    block_id = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO bio_blocks(id, person_id, category, ord, text, created_at, updated_at) "
        "VALUES(?, ?, ?, ?, ?, ?, ?)",
        (block_id, person_id, category, ord, text, ts, ts),
    )
    # P2-8: внутреннего commit нет — граница транзакции одна, на уровне
    # use-case/API (get_db коммитит/откатывает всю операцию целиком).
    return get_bio_block(conn, block_id)  # type: ignore[return-value]


def update_bio_block(
    conn: sqlite3.Connection,
    block_id: str,
    text: Optional[str] = None,
    category: Optional[str] = None,
    ord: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Частично обновить блок; None-поля не трогаем."""
    sets: list[str] = []
    params: list[Any] = []
    if text is not None:
        sets.append("text = ?")
        params.append(text)
    if category is not None:
        sets.append("category = ?")
        params.append(category)
    if ord is not None:
        sets.append("ord = ?")
        params.append(ord)
    if not sets:
        return get_bio_block(conn, block_id)
    sets.append("updated_at = ?")
    params.append(now_iso())
    params.append(block_id)
    conn.execute(f"UPDATE bio_blocks SET {', '.join(sets)} WHERE id = ?", params)
    # P2-8: внутреннего commit нет — граница транзакции на уровне use-case/API.
    return get_bio_block(conn, block_id)


def delete_bio_block(conn: sqlite3.Connection, block_id: str) -> bool:
    cur = conn.execute("DELETE FROM bio_blocks WHERE id = ?", (block_id,))
    # P2-8: внутреннего commit нет — граница транзакции на уровне use-case/API.
    return cur.rowcount > 0


# ----------------------------------------------------------------- media

def add_media_row(
    conn: sqlite3.Connection,
    person_id: Optional[str],
    kind: str,
    title: str = "",
    description: str = "",
    source_path: Optional[str] = None,
    url: Optional[str] = None,
    id: Optional[str] = None,
) -> dict[str, Any]:
    mid = id or uuid.uuid4().hex
    conn.execute(
        "INSERT INTO media(id, person_id, kind, title, description, source_path, url, created_at)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (mid, person_id, kind, title, description, source_path, url, now_iso()),
    )
    return get_media_row(conn, mid)  # type: ignore[return-value]


def get_media_row(conn: sqlite3.Connection, mid: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM media WHERE id = ?", (mid,)).fetchone()
    return dict(row) if row else None


def list_media_for_person(conn: sqlite3.Connection, person_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM media WHERE person_id = ? ORDER BY created_at, id", (person_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def _is_external_url(value: str) -> bool:
    """Внешняя ссылка http(s) — не локальный файл под data/ (паритет с
    backup._is_external; нужна для photo/photo_alt — ревью 25.12 #2)."""
    return value.lower().startswith(("http://", "https://"))


def collect_media_source_paths(conn: sqlite3.Connection, person_ids: list[str]) -> list[str]:
    """Локальные файлы заданных людей: media.source_path + photo/photo_alt.

    P2-10: вызывается ДО удаления записей (после удаления человек не
    находится); удаление файлов с диска — после коммита транзакции, см.
    delete_media_files. Пустой source_path (внешние URL из add_media_link
    живут в колонке url) отбрасывается.

    Ревью 25.12 (#2): в сбор добавлены ЛОКАЛЬНЫЕ аватары — people.photo/
    photo_alt (файлы под data/media/<pid>/ от set_avatar/store_upload);
    пустые значения и внешние http(s)-URL фото отбрасываются. Иначе при
    delete_person/delete_tree файлы-аватары оставались бы сиротами на диске.
    Дедуплицируется: файл мог ссылаться и media.source_path, и people.photo
    — в список он попадёт один раз.
    """
    if not person_ids:
        return []
    qmarks = ",".join("?" * len(person_ids))
    rels: list[str] = []
    seen: set[str] = set()
    rows = conn.execute(
        f"SELECT DISTINCT source_path FROM media "
        f"WHERE person_id IN ({qmarks}) AND source_path != ''",
        tuple(person_ids),
    ).fetchall()
    for row in rows:
        rel = row["source_path"]
        if rel not in seen:
            seen.add(rel)
            rels.append(rel)
    rows = conn.execute(
        f"SELECT photo, photo_alt FROM people WHERE id IN ({qmarks})",
        tuple(person_ids),
    ).fetchall()
    for row in rows:
        for value in (row["photo"], row["photo_alt"]):
            if value and not _is_external_url(value) and value not in seen:
                seen.add(value)
                rels.append(value)
    return rels


def media_file_for_source_path(rel_path: str) -> Optional[Path]:
    """Разрешает media.source_path (относительно data/) в файл внутри media/.

    P2-10/P2-11: строгий resolved-контур — резолвим от DATA_DIR (source_path
    хранится относительно data/) и требуем, чтобы кандидат лежал СТРОГО внутри
    MEDIA_DIR (сам корень отклоняется); symlink, ведущий наружу, отклоняется
    тоже — resolve() раскрывает его до проверки. None — если вне media/.
    """
    try:
        data_root = DATA_DIR.resolve()
        candidate = (data_root / rel_path).resolve()
        media_root = MEDIA_DIR.resolve()
        if candidate == media_root or media_root not in candidate.parents:
            return None
        return candidate
    except (OSError, ValueError):
        return None


def delete_media_files(source_paths: list[str]) -> None:
    """Удаляет локальные медиа-файлы с диска (P2-10).

    Строгий контур через media_file_for_source_path: при подменённом в БД
    source_path (например "token" или "../../token") удаление НЕ выйдет за
    пределы MEDIA_DIR. Ошибки удаления глотает: сиротский файл не должен ронять
    удаление сущности.
    """
    for rel in source_paths:
        candidate = media_file_for_source_path(rel)
        if candidate is None:
            continue
        try:
            if candidate.is_file():
                candidate.unlink()
        except OSError:
            continue


def delete_media_row(conn: sqlite3.Connection, mid: str) -> Optional[dict[str, Any]]:
    row = get_media_row(conn, mid)
    if row is None:
        return None
    conn.execute("DELETE FROM media WHERE id = ?", (mid,))
    return row


def update_media_row(
    conn: sqlite3.Connection,
    mid: str,
    kind: Optional[str] = None,
    title: Optional[str] = None,
    description: Optional[str] = None,
    rotation: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    """Частично обновить метаданные медиа; None-поля не трогаем.

    Файл (source_path/url) не меняется — только подписи, kind и rotation
    (ручной поворот фото в градусах; нормализацию делает API до вызова).
    Неверный kind упадёт на CHECK-схемы (IntegrityError): API валидирует kind
    до вызова.
    """
    sets: list[str] = []
    params: list[Any] = []
    if kind is not None:
        sets.append("kind = ?")
        params.append(kind)
    if title is not None:
        sets.append("title = ?")
        params.append(title)
    if description is not None:
        sets.append("description = ?")
        params.append(description)
    if rotation is not None:
        sets.append("rotation = ?")
        params.append(rotation)
    if not sets:
        return get_media_row(conn, mid)
    params.append(mid)
    cur = conn.execute(f"UPDATE media SET {', '.join(sets)} WHERE id = ?", params)
    if cur.rowcount == 0:
        return None
    return get_media_row(conn, mid)


# ------------------------------------------------------------------ meta

def get_meta(conn: sqlite3.Connection, key: str, default: Optional[str] = None) -> Optional[str]:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def reset_all(conn: sqlite3.Connection) -> None:
    """Полный сброс данных (для seed --reset)."""
    conn.execute("DELETE FROM media")
    conn.execute("DELETE FROM families")
    conn.execute("DELETE FROM parent_child")
    conn.execute("DELETE FROM bio_blocks")
    conn.execute("DELETE FROM people")
    conn.execute("DELETE FROM trees")
    conn.execute("DELETE FROM meta")
