"""Заметки дерева (GET/PUT /api/trees/{id}/notes): round-trip, 404, изоляция,
валидация тела и миграция колонки trees.notes (фича «Заметки», 25.12.2026).

TestClient + временная БД (фикстура temp_db из conftest; прод не трогаем). До
старта TestClient наполняем БД деревьями и людьми, чтобы seed_if_empty был no-op
(people > 0) — как в test_families_rest.py.
"""

from __future__ import annotations

import sqlite3
import uuid

import pytest


@pytest.fixture
def rest_env(temp_db):
    """Temp БД + 2 дерева + TestClient (lifespan: seed no-op)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree1 = db.create_tree(conn, "Дерево 1")
        tree2 = db.create_tree(conn, "Дерево 2")
        db.create_person_row(conn, name="Анна", tree_id=tree1["id"])
        db.create_person_row(conn, name="Борис", tree_id=tree2["id"])
    ids = {"tree1": tree1["id"], "tree2": tree2["id"]}

    # create_app() на каждый тест: свежий MCP session manager (лениво), иначе
    # module-level app переиспользует один менеджер → ".run() can only be
    # called once per instance" на втором тесте.
    from fastapi.testclient import TestClient
    from familytree.app import create_app
    with TestClient(create_app()) as client:
        yield client, ids


def test_get_notes_default_empty(rest_env):
    """Новое дерево: заметок нет → "" (дефолт колонки trees.notes)."""
    client, ids = rest_env
    r = client.get(f"/api/trees/{ids['tree1']}/notes")
    assert r.status_code == 200, r.text
    assert r.json() == {"notes": ""}


def test_put_then_get_roundtrip(rest_env):
    """PUT пишет, GET отдаёт тот же текст (мультисрочный)."""
    client, ids = rest_env
    text = "Первая запись\r\nвторая строка"
    r = client.put(f"/api/trees/{ids['tree1']}/notes", json={"notes": text})
    assert r.status_code == 200, r.text
    assert r.json() == {"notes": text}
    r2 = client.get(f"/api/trees/{ids['tree1']}/notes")
    assert r2.json() == {"notes": text}


def test_put_unicode_and_empty(rest_env):
    """Юникод/«ёлочки» — как есть; пустая строка — легальное состояние."""
    client, ids = rest_env
    text = "Ёлки-палки! «Family» — 100% \u2705\n\nконец"
    r = client.put(f"/api/trees/{ids['tree1']}/notes", json={"notes": text})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/trees/{ids['tree1']}/notes").json() == {"notes": text}
    # Пустая строка («заметок нет») — 200, не 400/422.
    r2 = client.put(f"/api/trees/{ids['tree1']}/notes", json={"notes": ""})
    assert r2.status_code == 200, r2.text
    assert client.get(f"/api/trees/{ids['tree1']}/notes").json() == {"notes": ""}


def test_put_overwrites(rest_env):
    """PUT — полная замена: второй вызов затирает первый."""
    client, ids = rest_env
    client.put(f"/api/trees/{ids['tree1']}/notes", json={"notes": "старый"})
    r = client.put(f"/api/trees/{ids['tree1']}/notes", json={"notes": "новый"})
    assert r.status_code == 200
    assert client.get(f"/api/trees/{ids['tree1']}/notes").json() == {"notes": "новый"}


def test_notes_isolated_per_tree(rest_env):
    """Изоляция: заметки каждого дерева не видны другому дереву."""
    client, ids = rest_env
    client.put(f"/api/trees/{ids['tree1']}/notes", json={"notes": "заметка дерева 1"})
    client.put(f"/api/trees/{ids['tree2']}/notes", json={"notes": "заметка дерева 2"})
    assert client.get(f"/api/trees/{ids['tree1']}/notes").json() == {
        "notes": "заметка дерева 1"}
    assert client.get(f"/api/trees/{ids['tree2']}/notes").json() == {
        "notes": "заметка дерева 2"}


def test_get_put_404_unknown_tree(rest_env):
    """Неизвестное дерево: GET и PUT → 404 {"error": "tree not found: …"}."""
    client, _ids = rest_env
    bogus = uuid.uuid4().hex
    r_get = client.get(f"/api/trees/{bogus}/notes")
    assert r_get.status_code == 404
    r_put = client.put(f"/api/trees/{bogus}/notes", json={"notes": "x"})
    assert r_put.status_code == 404
    assert "tree not found" in r_put.json()["error"]


def test_put_invalid_body_422(rest_env):
    """Тело вне контракта TreeNotesUpdate → 422 (notes обязателен, строка)."""
    client, ids = rest_env
    url = f"/api/trees/{ids['tree1']}/notes"
    # Нет поля notes → 422.
    assert client.put(url, json={}).status_code == 422
    # Явный null → 422.
    assert client.put(url, json={"notes": None}).status_code == 422
    # Число вместо строки → 422.
    assert client.put(url, json={"notes": 123}).status_code == 422


def test_db_helpers_roundtrip_and_404(temp_db):
    """db.get_tree_notes/set_tree_notes: round-trip + None/False для нет дерева."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        t = db.create_tree(conn, "Дерево")
        assert db.get_tree_notes(conn, t["id"]) == ""
        assert db.set_tree_notes(conn, t["id"], "а\nб") is True
        assert db.get_tree_notes(conn, t["id"]) == "а\nб"
        assert db.get_tree_notes(conn, "нет-такого") is None
        assert db.set_tree_notes(conn, "нет-такого", "x") is False


def test_notes_survive_reinit(temp_db):
    """Повторный init_db идемпотентен и НЕ стирает заметки."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        t = db.create_tree(conn, "Дерево")
        db.set_tree_notes(conn, t["id"], "текст")
    db.init_db()  # второй прогон: колонка уже есть — no-op
    with db.get_db() as conn:
        assert db.get_tree_notes(conn, t["id"]) == "текст"


def test_migration_old_db_adds_notes_column(temp_db):
    """Старая БД (trees без notes): init_db добавляет колонку; существующее
    дерево получает "" из DEFAULT; миграция идемпотентна."""
    db = temp_db
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        conn.executescript(
            "CREATE TABLE trees(id TEXT PRIMARY KEY, name TEXT DEFAULT '',"
            " created_at TEXT);"
            "INSERT INTO trees VALUES('t1','Семья','2026-01-01T00:00:00Z');"
        )
        conn.commit()
    finally:
        conn.close()
    db.init_db()
    db.init_db()  # повтор — no-op, не падает
    conn = sqlite3.connect(str(db.DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(trees)")}
        row = conn.execute("SELECT notes FROM trees WHERE id='t1'").fetchone()
    finally:
        conn.close()
    assert "notes" in cols, f"колонка notes не добавлена: {cols}"
    assert row["notes"] == ""
