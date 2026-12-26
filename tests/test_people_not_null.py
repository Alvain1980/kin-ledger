"""NULL-гард people (латентный баг, находка qa 26.12.2026).

Строгий тест: ряд с NULL в TEXT-колонке, объявленной str в модели Person
(name/role/years/bio/photo_alt/last_name/first_name/middle_name/name_note),
больше не может быть создан — прямой SQL падает с IntegrityError, а старая
БД (схема без NOT NULL) с такими рядами мигрирует в '' и переживает rebuild
таблицы без потери строк и связей (parent_child каскадом не уносится).
"""

from __future__ import annotations

import sqlite3

import pytest

# Схема people БЕЗ NOT NULL — форма старых БД (до 26.12.2026).
OLD_PEOPLE_DDL = """
CREATE TABLE people(
    id TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    role TEXT DEFAULT '',
    years TEXT DEFAULT '',
    bio TEXT DEFAULT '',
    gender TEXT,
    photo TEXT,
    photo_alt TEXT DEFAULT '',
    last_name TEXT DEFAULT '',
    first_name TEXT DEFAULT '',
    middle_name TEXT DEFAULT '',
    name_note TEXT DEFAULT '',
    tree_id TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE parent_child(
    id INTEGER PRIMARY KEY,
    parent_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    UNIQUE(parent_id, child_id)
);
"""


def test_new_schema_rejects_null(temp_db):
    """Новая БД (init_db): прямой SQL с NULL в bio → IntegrityError."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO people (id, name, bio, tree_id) "
                "VALUES ('p1', 'Тест Тестович', NULL, 't1')"
            )


def test_migration_backfills_and_rebuilds(temp_db):
    """Старая БД с NULL-рядами: миграция доводит до '' и NOT NULL,
    строки и связи сохраняются, новый NULL-запрос падает."""
    db = temp_db
    # Setup старым способом: raw-соединение до init_db (meta ещё нет, а
    # exit-хук get_db зовёт bump_revision — поэтому не через get_db).
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        conn.executescript(OLD_PEOPLE_DDL)
        conn.execute(
            "INSERT INTO people (id, name, bio, middle_name, tree_id) "
            "VALUES ('p1', 'Тест Тестович', NULL, NULL, 't1')"
        )
        conn.execute(
            "INSERT INTO people (id, name, bio, tree_id) "
            "VALUES ('p2', 'Чистый Рядовой', 'био', 't1')"
        )
        conn.execute(
            "INSERT INTO parent_child (parent_id, child_id) VALUES ('p1', 'p2')"
        )
        conn.commit()
    finally:
        conn.close()

    # init_db: SCHEMA создаёт недостающие таблицы (meta и пр.), миграции
    # прогоняются по факту (people уже есть старой формы — IF NOT EXISTS
    # её не пересоздаёт, shape-источник истины PRAGMA table_info).
    db.init_db()

    with db.get_db() as conn:
        # notnull-флаги выставлены, NULL-ячейки стали ''
        info = {r["name"]: r["notnull"] for r in conn.execute("PRAGMA table_info(people)")}
        for col in db.PEOPLE_NOT_NULL_COLS:
            assert info[col], col
        row = conn.execute("SELECT bio, middle_name FROM people WHERE id='p1'").fetchone()
        assert row["bio"] == "" and row["middle_name"] == ""
        # чистый ряд не пострадал: его непустой bio уехал в bio_blocks штатной
        # миграцией _migrate_bio_blocks (паритет: колонка очищается), связи целы
        # (rebuild без каскада)
        assert conn.execute("SELECT bio FROM people WHERE id='p2'").fetchone()["bio"] == ""
        block = conn.execute(
            "SELECT text FROM bio_blocks WHERE person_id='p2'"
        ).fetchone()
        assert block is not None and block["text"] == "био"
        assert conn.execute("SELECT COUNT(*) c FROM parent_child").fetchone()["c"] == 1
        # прямой SQL с NULL теперь падает
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO people (id, name, bio, tree_id) "
                "VALUES ('p3', 'X', NULL, 't1')"
            )
        # идемпотентность: повторный вызов — no-op, без ошибок
        db._ensure_people_not_null(conn)


def test_idempotent_on_new_schema(temp_db):
    """init_db дважды + прямой вызов миграции: второй прогон no-op."""
    db = temp_db
    db.init_db()
    db.init_db()
    with db.get_db() as conn:
        db._ensure_people_not_null(conn)
        info = {r["name"]: r["notnull"] for r in conn.execute("PRAGMA table_info(people)")}
        assert all(info[c] for c in db.PEOPLE_NOT_NULL_COLS)