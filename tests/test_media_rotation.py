"""Ручной поворот фото (дельта 20.12.2026): миграция колонки media.rotation,
round-trip update_media_row, PATCH-валидация/нормализация, MCP-параметр rotation.

Прод-БД (data/familytree.db) не трогается: всё на временной БД (фикстура temp_db
из conftest — monkeypatch DATA_DIR/DB_PATH/MEDIA_DIR).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest


def _media_cols(conn) -> set[str]:
    return {r["name"] for r in conn.execute("PRAGMA table_info(media)")}


def test_new_db_rotation_column_and_default(temp_db):
    """Новая БД: SCHEMA содержит rotation; новое медиа получает дефолт 0."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        assert "rotation" in _media_cols(conn)
        tree = db.create_tree(conn, "Дерево")
        p = db.create_person_row(conn, name="Анна", tree_id=tree["id"])
        m = db.add_media_row(conn, p["id"], "photo", url="/media/a.jpg")
        assert m["rotation"] == 0


def test_migration_adds_rotation_column(temp_db):
    """Старая таблица media без rotation: init_db добавляет колонку, строки получают 0."""
    db = temp_db
    # «Старая» схема media (без rotation) — как до дельты 20.12.2026.
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        conn.execute(
            """
            CREATE TABLE media(
                id TEXT PRIMARY KEY,
                person_id TEXT REFERENCES people(id) ON DELETE CASCADE,
                kind TEXT CHECK(kind IN ('photo','video','text','doc','link')),
                title TEXT DEFAULT '',
                description TEXT DEFAULT '',
                source_path TEXT,
                url TEXT,
                created_at TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO media(id, person_id, kind, title, description, url, created_at)"
            " VALUES('m1', NULL, 'photo', '', '', '/media/x.jpg', '2026-01-01T00:00:00Z')"
        )
        conn.commit()
    finally:
        conn.close()

    db.init_db()
    with db.get_db() as conn:
        assert "rotation" in _media_cols(conn), "миграция не добавила колонку rotation"
        row = conn.execute("SELECT rotation FROM media WHERE id='m1'").fetchone()
        assert row["rotation"] == 0, "у существующей строки поворот должен быть 0"
    # Идемпотентность: повторный init_db не падает и не плодит изменений.
    db.init_db()
    with db.get_db() as conn:
        assert "rotation" in _media_cols(conn)


def test_update_media_row_rotation_roundtrip(temp_db):
    """update_media_row: дефолт 0 → rotation=270 → None-rotation значение не меняет."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        p = db.create_person_row(conn, name="Анна", tree_id=tree["id"])
        m = db.add_media_row(conn, p["id"], "photo", url="/media/a.jpg")
        assert m["rotation"] == 0
        upd = db.update_media_row(conn, m["id"], rotation=270)
        assert upd["rotation"] == 270
        upd2 = db.update_media_row(conn, m["id"], title="новый")
        assert upd2["rotation"] == 270, "rotation=None не должен менять значение"
        assert upd2["title"] == "новый"


@pytest.fixture
def rest_env(temp_db):
    """Temp БД + человек + медиа + TestClient (lifespan: seed no-op)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        p = db.create_person_row(conn, name="Анна", tree_id=tree["id"])
        m = db.add_media_row(conn, p["id"], "photo", url="/media/a.jpg")
    ids = {"person": p["id"], "media": m["id"]}

    from fastapi.testclient import TestClient
    from familytree.app import create_app
    with TestClient(create_app()) as client:
        yield client, ids


def test_patch_rotation_90(rest_env):
    """PATCH {"rotation": 90} → 200, в ответе media.rotation == 90."""
    client, ids = rest_env
    r = client.patch(f"/api/media/{ids['media']}", json={"rotation": 90})
    assert r.status_code == 200, r.text
    assert r.json()["rotation"] == 90


def test_patch_rotation_45_rejected(rest_env):
    """PATCH {"rotation": 45} → 422 (не кратно 90), значение не пишется."""
    client, ids = rest_env
    r = client.patch(f"/api/media/{ids['media']}", json={"rotation": 45})
    assert r.status_code == 422
    assert "multiple of 90" in r.json()["error"]


def test_patch_rotation_negative_normalized(rest_env):
    """PATCH {"rotation": -90} → 200, нормализация в [0, 360): -90 → 270."""
    client, ids = rest_env
    r = client.patch(f"/api/media/{ids['media']}", json={"rotation": -90})
    assert r.status_code == 200, r.text
    assert r.json()["rotation"] == 270


def test_mcp_update_media_rotation(temp_db):
    """MCP update_media: параметр rotation — round-trip, валидация, нормализация."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        p = db.create_person_row(conn, name="Анна", tree_id=tree["id"])
        m = db.add_media_row(conn, p["id"], "photo", url="/media/a.jpg")

    from familytree.mcp_server import build_mcp

    async def call(args):
        # Свежий FastMCP на каждый вызов — без переиспользования session manager.
        mcp = build_mcp()
        _, structured = await mcp.call_tool("update_media", args)
        return json.loads(structured["result"])

    # rotation=90 — round-trip до БД.
    res = asyncio.run(call({"media_id": m["id"], "rotation": 90}))
    assert res["media"]["rotation"] == 90
    # Некратное 90 — ошибка в стиле остальных проверок инструмента.
    res = asyncio.run(call({"media_id": m["id"], "rotation": 45}))
    assert "error" in res and "multiple of 90" in res["error"]
    # Отрицательное значение нормализуется: -270 → 90.
    res = asyncio.run(call({"media_id": m["id"], "rotation": -270}))
    assert res["media"]["rotation"] == 90
    # Без единого поля — по-прежнему ошибка «хотя бы одно поле» (rotation в счётчике).
    res = asyncio.run(call({"media_id": m["id"]}))
    assert "error" in res