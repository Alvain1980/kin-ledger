"""Миграция spouse → families на временной КОПИИ прод-БД + синтетическая старая БД.

Прод (data/familytree.db) читается ТОЛЬКО: копируется в temp через sqlite backup
API (согласованный снимок, включая WAL). Прод-БД не пишется.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PROD_DB = PROJECT_ROOT / "data" / "familytree.db"


def _copy_db_readonly(src: Path, dst: Path) -> None:
    """Согласованная копия БД src (read-only, включая WAL) через backup API."""
    s = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        d = sqlite3.connect(str(dst))
        try:
            s.backup(d)
        finally:
            d.close()
    finally:
        s.close()


def _spouse_pairs(conn) -> set[tuple[str, str]]:
    rows = conn.execute("SELECT person_a, person_b FROM spouse").fetchall()
    return {tuple(sorted((a, b))) for a, b in rows}


def _families_pairs(conn) -> set[tuple[str, str]]:
    rows = conn.execute("SELECT person_a, person_b FROM families").fetchall()
    return {(a, b) for a, b in rows}


def test_migration_on_real_db_copy(temp_db):
    """Копия реальной прод-БД: все spouse-пары перенесены, потерь нет."""
    db = temp_db
    if not PROD_DB.is_file():
        pytest.skip(f"прод-БД не найдена: {PROD_DB}")

    # Пары ДО миграции (читаем прод read-only).
    src = sqlite3.connect(f"file:{PROD_DB}?mode=ro", uri=True)
    try:
        has_spouse = src.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='spouse'"
        ).fetchone()
        if has_spouse is None:
            pytest.skip("прод-БД уже на схеме families — миграция не требуется")
        before = _spouse_pairs(src)
    finally:
        src.close()
    if not before:
        pytest.skip("в прод-БД нет spouse-пар")

    # Копия прода в temp → миграция копии.
    _copy_db_readonly(PROD_DB, db.DB_PATH)
    db.init_db()

    with db.get_db() as conn:
        after = _families_pairs(conn)
        # Потерь нет: каждая пара из spouse присутствует в families.
        assert before <= after, f"потеряны пары: {before - after}"
        # Таблица spouse удалена.
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "spouse" not in tables, "таблица spouse не удалена"
        # Колонка note есть.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(families)")}
        assert "note" in cols, f"нет колонки note: {cols}"
        # Даты/причина/note у перенесённых пар пустые (у spouse дат не было).
        for row in conn.execute("SELECT * FROM families"):
            assert row["marriage_date"] == "" and row["end_date"] == ""
            assert row["end_reason"] == "" and row["note"] == ""
            # Пара нормализована (person_a < person_b).
            assert row["person_a"] < row["person_b"]

    # Бэкап pre-families-* создан в temp backups (не в проде).
    backups = db.DATA_DIR / "backups"
    pre = list(backups.glob("familytree.db.pre-families-*"))
    assert pre, f"бэкап не создан в {backups}"

    # Повторный init_db идемпотентен: пары не меняются, исключений нет.
    db.init_db()
    with db.get_db() as conn:
        after2 = _families_pairs(conn)
        assert after2 == after, "повторный init_db изменил состав families"


def test_migration_synthetic_old_db(temp_db):
    """Синтетическая старая БД (схема spouse) + СИРОТЫ (tree_id IS NULL).

    Репродуцирует эдж «database table is locked»: _migrate_trees делает UPDATE
    сирот (открывает транзакцию), а _migrate_families — wal_checkpoint(TRUNCATE).
    Фикс conn.commit() в _migrate_trees должен снять лок. people.tree_id НЕ
    задан заранее (сироты) — без обходного состояния.
    """
    db = temp_db
    # «Старая» схема: trees (куда назначать сирот) + people (tree_id NULL =
    # сироты) + spouse.
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        conn.executescript(
            """
            CREATE TABLE trees(id TEXT PRIMARY KEY, name TEXT DEFAULT '',
                created_at TEXT);
            CREATE TABLE people(id TEXT PRIMARY KEY, name TEXT DEFAULT '',
                bio TEXT DEFAULT '', tree_id TEXT);
            CREATE TABLE spouse(id TEXT PRIMARY KEY, person_a TEXT, person_b TEXT);
            INSERT INTO trees VALUES('t1','Семья','2026-01-01T00:00:00Z');
            """
        )
        # Сироты: tree_id IS NULL. Пара в «ненормализованном» порядке —
        # миграция должна отсортировать.
        conn.execute("INSERT INTO people VALUES('p1','A','', NULL)")
        conn.execute("INSERT INTO people VALUES('p2','B','', NULL)")
        conn.execute("INSERT INTO people VALUES('p3','C','', NULL)")
        conn.execute("INSERT INTO spouse VALUES('s1','p2','p1')")
        conn.commit()
    finally:
        conn.close()

    db.init_db()  # не должно падать «database table is locked»

    with db.get_db() as conn:
        pairs = _families_pairs(conn)
        # Ненормализованная пара (p2,p1) → (p1,p2).
        assert pairs == {("p1", "p2")}, f"ожидали {{('p1','p2')}}, получили {pairs}"
        # Сиротам назначили дерево, family tree_id подтянут от person_a.
        tree_ids = {r["tree_id"] for r in conn.execute("SELECT tree_id FROM families")}
        assert tree_ids == {"t1"}, f"ожидали tree_id='t1', получили {tree_ids}"
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "spouse" not in tables
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(families)")}
        assert "note" in cols

    # Повторный init_db: spouse уже удалён → _migrate_families пропускает,
    # families не меняется.
    db.init_db()
    with db.get_db() as conn:
        assert _families_pairs(conn) == {("p1", "p2")}


def test_ensure_family_note_alter(temp_db):
    """БД с families БЕЗ note (между релизами): ALTER добавляет колонку."""
    db = temp_db
    db.init_db()  # новая схема (families с note)
    # Уберём колонку note нельзя напрямую (SQLite не умеет DROP COLUMN до 3.35);
    # вместо этого пересоздаём families без note, как БД «между релизами».
    with db.get_db() as conn:
        conn.executescript(
            """
            DROP TABLE families;
            CREATE TABLE families(
                id TEXT PRIMARY KEY,
                person_a TEXT NOT NULL,
                person_b TEXT NOT NULL,
                marriage_date TEXT DEFAULT '',
                end_date TEXT DEFAULT '',
                end_reason TEXT DEFAULT '',
                tree_id TEXT,
                created_at TEXT,
                updated_at TEXT,
                UNIQUE(person_a, person_b)
            );
            """
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(families)")}
        assert "note" not in cols  # пред-условие: колонки нет

    db.init_db()  # spouse нет → _ensure_family_note должен добавить note
    with db.get_db() as conn:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(families)")}
        assert "note" in cols, "ALTER не добавил колонку note"
