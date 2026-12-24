"""Переименование файла БД familytree.db → kinledger.db (дельта 24.12.2026).

Legacy-авто rename в init_db (до первого sqlite3.connect):
- в data-каталоге только старый familytree.db → файл переименовывается в
  kinledger.db, данные сохраняются (сценарий апгрейда установки v0.1.0–0.2.0,
  например %APPDATA%\\KinLedger с демо-базой);
- лежат ОБА файла → используется kinledger.db, старый не трогается и не
  удаляется;
- нет ни одного → создаётся новый kinledger.db;
- WAL-спутники (-wal/-shm) переименовываются вместе с основным файлом.

Прод data/ не читается: всё в tmp_path (фикстура temp_db из conftest —
monkeypatch DATA_DIR/DB_PATH/MEDIA_DIR). Прод-БД в репозитории может и не
существовать (data/ в git не попадает) — эти тесты от неё не зависят.
"""

from __future__ import annotations

import sqlite3


def _make_old_db(path, rows=(("p1", "Анна"),)):
    """Синтетическая «старая» БД: people(id, name, bio) + строки.

    Минимальная схема до миграций ФИО/bio-блоков — init_db обязан её принять
    (SCHEMA дорисует таблицы, миграции — колонки).
    """
    conn = sqlite3.connect(str(path))
    try:
        conn.execute(
            "CREATE TABLE people(id TEXT PRIMARY KEY, name TEXT DEFAULT '',"
            " bio TEXT DEFAULT '')"
        )
        for pid, name in rows:
            conn.execute("INSERT INTO people(id, name) VALUES(?, ?)", (pid, name))
        conn.commit()
    finally:
        conn.close()


def test_legacy_only_db_renamed_and_data_preserved(temp_db):
    """Только familytree.db → после init_db это kinledger.db, данные целы."""
    db = temp_db
    legacy = db.DATA_DIR / "familytree.db"
    _make_old_db(legacy)
    assert not (db.DATA_DIR / "kinledger.db").exists()

    db.init_db()

    assert (db.DATA_DIR / "kinledger.db").is_file(), "kinledger.db не создан"
    assert not legacy.exists(), "старый familytree.db не переименован"
    with db.get_db() as conn:
        row = conn.execute("SELECT name FROM people WHERE id = 'p1'").fetchone()
    assert row is not None and row["name"] == "Анна", "данные потеряны при rename"


def test_both_files_legacy_untouched(temp_db):
    """ОБА файла → используется kinledger.db; familytree.db не тронут."""
    db = temp_db
    _make_old_db(db.DATA_DIR / "kinledger.db", rows=(("k1", "Новая"),))
    legacy = db.DATA_DIR / "familytree.db"
    _make_old_db(legacy, rows=(("l1", "Старая"),))

    db.init_db()

    assert legacy.is_file(), "старый файл не должен удаляться"
    conn = sqlite3.connect(str(legacy))
    try:
        names = {r[0] for r in conn.execute("SELECT name FROM people")}
    finally:
        conn.close()
    assert names == {"Старая"}, f"старый файл изменён: {names}"
    with db.get_db() as conn:
        row = conn.execute("SELECT name FROM people WHERE id = 'k1'").fetchone()
    assert row is not None and row["name"] == "Новая", "kinledger.db не используется"


def test_neither_file_fresh_db_created(temp_db):
    """Ни одного файла → создаётся новый kinledger.db (свежая установка)."""
    db = temp_db
    db.init_db()
    assert (db.DATA_DIR / "kinledger.db").is_file()
    assert not (db.DATA_DIR / "familytree.db").exists()
    with db.get_db() as conn:
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert {"people", "trees", "families", "media", "meta"} <= tables


def test_wal_companions_renamed(temp_db):
    """WAL-спутники (-wal/-shm) переименовываются вместе с основным файлом.

    Unit-вызов _rename_legacy_db напрямую: dummy -wal/-shm не открываются
    через SQLite (иначе невалидный WAL-заголовок споткнул бы connect).
    """
    db = temp_db
    legacy = db.DATA_DIR / "familytree.db"
    _make_old_db(legacy)
    for suffix in ("-wal", "-shm"):
        (db.DATA_DIR / f"familytree.db{suffix}").write_bytes(b"dummy")

    db._rename_legacy_db()

    assert (db.DATA_DIR / "kinledger.db").is_file()
    assert not legacy.exists()
    assert (db.DATA_DIR / "kinledger.db-wal").is_file()
    assert (db.DATA_DIR / "kinledger.db-shm").is_file()
    assert not (db.DATA_DIR / "familytree.db-wal").exists()
    assert not (db.DATA_DIR / "familytree.db-shm").exists()
