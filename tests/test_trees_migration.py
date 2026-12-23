"""Миграция people.tree_id (_migrate_trees): назначение дефолтного дерева сиротам.

Фикс P1-4 (23.12.2026): UPDATE назначения сирот выполнялся БЕЗ WHERE — при
наличии хотя бы одной сироты миграция переприсваивала tree_id ВСЕМ людям,
тихо стирая привязку к их родным деревьям (порча данных без ошибки).

Покрытие:
- старая БД (колонка tree_id отсутствует): все люди — сироты, всем назначено
  первое дерево (исходная семантика сохранена);
- люди с уже установленным tree_id, сирот нет → no-op, привязки целы;
- смешанный случай: двигаются только сироты (P1-4);
- деревьев нет вовсе: создаётся дефолтное, сироты в нём;
- идемпотентность: повторный init_db ничего не меняет.

Прод-БД не трогается: всё на временной БД (фикстура temp_db из conftest).
"""

from __future__ import annotations

import sqlite3

# Синтетическая «новая» схема: trees + people С колонкой tree_id (как в БД,
# созданной текущей SCHEMA). Остальные таблицы/колонки init_db дорисует сам.
_NEW_DDL = """
CREATE TABLE trees(id TEXT PRIMARY KEY, name TEXT DEFAULT '', created_at TEXT);
CREATE TABLE people(id TEXT PRIMARY KEY, name TEXT DEFAULT '',
    role TEXT DEFAULT '', years TEXT DEFAULT '', bio TEXT DEFAULT '',
    gender TEXT, photo TEXT, photo_alt TEXT DEFAULT '',
    tree_id TEXT, created_at TEXT, updated_at TEXT);
"""

# «Старая» схема: people БЕЗ колонки tree_id (её добавляет ALTER миграции).
_OLD_DDL = """
CREATE TABLE trees(id TEXT PRIMARY KEY, name TEXT DEFAULT '', created_at TEXT);
CREATE TABLE people(id TEXT PRIMARY KEY, name TEXT DEFAULT '',
    role TEXT DEFAULT '', years TEXT DEFAULT '', bio TEXT DEFAULT '',
    gender TEXT, photo TEXT, photo_alt TEXT DEFAULT '',
    created_at TEXT, updated_at TEXT);
"""


def _make_db(db, ddl: str, statements: list[tuple[str, tuple]]) -> None:
    """Создаёт синтетическую БД ДО init_db (до схемы проекта): DDL + строки."""
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        conn.executescript(ddl)
        for sql, params in statements:
            conn.execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def _row(db, pid: str) -> dict:
    """Строка people по id (пустой dict, если человека нет)."""
    conn = sqlite3.connect(str(db.DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        r = conn.execute("SELECT * FROM people WHERE id = ?", (pid,)).fetchone()
        return dict(r) if r else {}
    finally:
        conn.close()


def test_old_db_all_people_get_first_tree(temp_db):
    """Старая БД (без колонки tree_id): все люди — сироты, всем назначено
    первое дерево (исходная семантика назначения сохранена)."""
    db = temp_db
    _make_db(db, _OLD_DDL, [
        ("INSERT INTO trees VALUES('t1','Семья','2026-01-01T00:00:00Z')", ()),
        ("INSERT INTO people(id, name) VALUES('p1','Иванов Пётр')", ()),
        ("INSERT INTO people(id, name) VALUES('p2','Смирнова Анна')", ()),
    ])
    db.init_db()
    for pid in ("p1", "p2"):
        assert _row(db, pid)["tree_id"] == "t1", pid


def test_assigned_people_untouched_no_orphans(temp_db):
    """Люди с tree_id, сирот нет → ранний выход миграции, привязки целы."""
    db = temp_db
    _make_db(db, _NEW_DDL, [
        ("INSERT INTO trees VALUES('t1','Семья 1','2026-01-01T00:00:00Z')", ()),
        ("INSERT INTO trees VALUES('t2','Семья 2','2026-01-01T00:00:00Z')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('a','А','t1')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('b','Б','t2')", ()),
    ])
    db.init_db()
    assert _row(db, "a")["tree_id"] == "t1"
    assert _row(db, "b")["tree_id"] == "t2"


def test_mixed_only_orphans_move(temp_db):
    """Смешанный случай (P1-4): есть сироты И люди с деревом → двигаются
    только сироты; привязки a/b к родным деревьям НЕ стираются."""
    db = temp_db
    _make_db(db, _NEW_DDL, [
        ("INSERT INTO trees VALUES('t1','Семья 1','2026-01-01T00:00:00Z')", ()),
        ("INSERT INTO trees VALUES('t2','Семья 2','2026-01-01T00:00:00Z')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('a','А','t1')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('b','Б','t2')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('c','В',NULL)", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('d','Г',NULL)", ()),
    ])
    db.init_db()
    # Сироты назначены в первое (дефолтное) дерево — назначение не сломано.
    assert _row(db, "c")["tree_id"] == "t1"
    assert _row(db, "d")["tree_id"] == "t1"
    # P1-4: люди с деревом НЕ переприсвоены.
    assert _row(db, "a")["tree_id"] == "t1", "a переприсвоен (P1-4!)"
    assert _row(db, "b")["tree_id"] == "t2", "b переприсвоен (P1-4!)"


def test_no_trees_default_tree_created_for_orphans(temp_db):
    """Деревьев нет вовсе → миграция создаёт дефолтное и сажает сирот в него."""
    db = temp_db
    _make_db(db, _NEW_DDL, [
        ("INSERT INTO people(id, name, tree_id) VALUES('x','Д',NULL)", ()),
    ])
    db.init_db()
    pid_tree = _row(db, "x")["tree_id"]
    assert pid_tree is not None, "сирота остался без дерева"
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        trees = conn.execute("SELECT id, name FROM trees").fetchall()
    finally:
        conn.close()
    assert len(trees) == 1, f"ожидалось одно дефолтное дерево: {trees}"
    assert trees[0][0] == pid_tree


def test_idempotent_second_run_no_changes(temp_db):
    """Повторный init_db: сирот уже нет → привязки не меняются."""
    db = temp_db
    _make_db(db, _NEW_DDL, [
        ("INSERT INTO trees VALUES('t1','Семья 1','2026-01-01T00:00:00Z')", ()),
        ("INSERT INTO trees VALUES('t2','Семья 2','2026-01-01T00:00:00Z')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('a','А','t1')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('b','Б','t2')", ()),
        ("INSERT INTO people(id, name, tree_id) VALUES('c','В',NULL)", ()),
    ])
    db.init_db()
    before = {pid: _row(db, pid)["tree_id"] for pid in ("a", "b", "c")}
    db.init_db()  # второй прогон — сирот нет, ничего не должно измениться
    after = {pid: _row(db, pid)["tree_id"] for pid in ("a", "b", "c")}
    assert before == after == {"a": "t1", "b": "t2", "c": "t1"}
