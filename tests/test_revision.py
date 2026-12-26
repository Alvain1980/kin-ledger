"""Ревизия БД: GET /api/revision + MCP get_revision (автообновление фронта,
26.12.2026).

Изолированная temp БД — фикстура temp_db из conftest ( monkeypatch глобалов
familytree/db.py: DATA_DIR/DB_PATH/MEDIA_DIR; прод не трогаем). До старта
TestClient наполняем БД деревьями и людьми, чтобы seed_if_empty был no-op
(people > 0) — конвенция test_tree_notes.py / test_p2_hardening.py. MCP-тул
вызывается in-process через build_mcp().call_tool — конвенция
test_p2_hardening.py::test_mcp_*.

Покрыто:
  (a) два подряд GET /api/revision → одинаковое значение (read-only не двигает);
  (b) после POST /api/people, PUT /api/trees/{id}/notes и PATCH /api/blocks/{id}
      значение меняется (каждая запись инкрементит счётчик);
  (c) маршрут НЕ публичный: при заданном токене без заголовка — 401,
      с Bearer — 200;
  (d) паритет REST↔MCP: get_revision отдаёт то же значение, что и REST;
  (e) край rollback (M1 ревью 26.12.2026): conn.rollback() внутри get_db не
      отменяет инкремент — пинит текущее (безвредное) поведение;
  (f) additive-импорт backup.py поднимает ревизию (M3 ревью 26.12.2026,
      реальный путь без моков).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from familytree import api, backup, db
from familytree.app import create_app
from familytree.mcp_server import build_mcp

TOKEN = "***"


@pytest.fixture()
def rev_env(temp_db, monkeypatch):
    """Temp БД + дерево + человек + TestClient (lifespan: seed no-op)."""
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        person = db.create_person_row(conn, name="Анна", tree_id=tree["id"])
    ids = {"tree": tree["id"], "person": person["id"]}
    monkeypatch.setattr(api, "MEDIA_DIR", db.MEDIA_DIR)
    monkeypatch.setattr(api, "DATA_DIR", db.DATA_DIR)
    # create_app() на каждый тест: свежий MCP session manager (конвенция
    # test_tree_notes.py::rest_env).
    return TestClient(create_app()), ids


def _get_revision(client: TestClient) -> int:
    r = client.get("/api/revision")
    assert r.status_code == 200, r.text
    body = r.json()
    assert isinstance(body.get("revision"), int), body
    return body["revision"]


# ---------------------------------------------------------------- (a) стабильность

def test_revision_stable_across_reads(rev_env):
    """(a) Два подряд GET — одинаковое значение; read-only не инкрементит."""
    client, _ids = rev_env
    r1 = _get_revision(client)
    r2 = _get_revision(client)
    assert r1 == r2
    # GET дерева/настроек/health — тоже read-only.
    client.get("/api/tree")
    client.get("/api/ui/settings")
    client.get("/api/health")
    assert _get_revision(client) == r1


# ---------------------------------------------------------------- (b) записи двигают

def test_revision_changes_on_writes(rev_env):
    """(b) POST /api/people, PUT notes, PATCH block — каждая запись меняет
    ревизию (счётчик растёт при ЛЮБОЙ DML-транзакции)."""
    client, ids = rev_env
    base = _get_revision(client)

    # 1. POST /api/people.
    r = client.post("/api/people", json={"name": "Борис"})
    assert r.status_code == 201, r.text
    after_person = _get_revision(client)
    assert after_person > base, (base, after_person)
    base = after_person

    # 2. PUT /api/trees/{id}/notes.
    r = client.put(f"/api/trees/{ids['tree']}/notes", json={"notes": "заметка"})
    assert r.status_code == 200, r.text
    after_notes = _get_revision(client)
    assert after_notes > base, (base, after_notes)
    base = after_notes

    # 3. PATCH /api/blocks/{id} (блок создаём через POST blocks).
    r = client.post(
        f"/api/people/{ids['person']}/blocks",
        json={"text": "блок", "category": "life"},
    )
    assert r.status_code == 201, r.text
    block_id = r.json()["id"]
    r = client.patch(f"/api/blocks/{block_id}", json={"text": "блок v2"})
    assert r.status_code == 200, r.text
    after_block = _get_revision(client)
    assert after_block > base, (base, after_block)


def test_revision_zero_on_fresh_db(temp_db):
    """Свежая БД без записей: ревизия — 0 (счётчика в meta нет)."""
    db.init_db()
    with db.get_db() as conn:
        assert db.get_revision(conn) == 0


# ---------------------------------------------------------------- (c) auth

def test_revision_requires_token_when_auth_enabled(temp_db, monkeypatch):
    """(c) Маршрут НЕ публичный: при заданном токене без заголовка — 401,
    с Bearer — 200 (паритет с остальными /api/*). Auth-обёртка ставится
    отдельно (wrap_auth поверх create_app) — паттерн test_backup_api.py::authed;
    голый create_app() обёртки не имеет."""
    db.init_db()
    monkeypatch.setenv("KINLEDGER_TOKEN", TOKEN)
    from familytree.app import wrap_auth

    with TestClient(wrap_auth(create_app())) as client:
        r = client.get("/api/revision")
        assert r.status_code == 401, r.text
        r = client.get(
            "/api/revision", headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert r.status_code == 200, r.text
        assert isinstance(r.json().get("revision"), int)


# ---------------------------------------------------------------- (d) паритет MCP

def test_mcp_get_revision_parity(rev_env):
    """(d) MCP get_revision ↔ REST GET /api/revision: одно и то же значение
    (директива владельца: паритет REST↔MCP)."""
    client, ids = rev_env
    rest = _get_revision(client)

    mcp = build_mcp()
    _blocks, result = asyncio.run(mcp.call_tool("get_revision", {}))
    body = json.loads(result["result"])
    assert body["revision"] == rest, (body, rest)

    # Запись двигает ОБЕ поверхности одинаково.
    r = client.post("/api/people", json={"name": "Гриша"})
    assert r.status_code == 201, r.text
    rest2 = _get_revision(client)
    assert rest2 > rest
    _blocks, result = asyncio.run(mcp.call_tool("get_revision", {}))
    assert json.loads(result["result"])["revision"] == rest2


# ---------------------------------------------------------------- (e) край: rollback в пользовательском коде

def test_revision_bumps_on_user_rollback(rev_env):
    """(e) M1 (ревью 26.12.2026): пользовательский conn.rollback() внутри
    with db.get_db() НЕ отменяет инкремент ревизии — conn.total_changes
    кумулятивен и считает откатанный DML. Тест пинит ТЕКУЩЕЕ поведение
    (задокументировано в докстрингах get_db/bump_revision): данные откатаны,
    revision всё равно выросла — лишний reload фронта (перечитал то же
    состояние), а не яд."""
    client, ids = rev_env
    base = _get_revision(client)
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO people(id, name, tree_id) VALUES (?, ?, ?)",
            ("rolled-back", "Откат", ids["tree"]),
        )
        conn.rollback()
    # Данные откатаны — rollback в пользовательском коде сработал.
    with db.get_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM people WHERE id = 'rolled-back'"
        ).fetchone()
    assert row is None, "rollback не сработал — тест не про то"
    # ...но revision выросла (total_changes не откатывается) — лишний reload.
    after = _get_revision(client)
    assert after > base, (base, after)


# ---------------------------------------------------------------- (f) additive-импорт

def test_additive_import_bumps_revision(temp_db, tmp_path):
    """(f) M3 (ревью 26.12.2026): additive-импорт (familytree.backup) пишет
    своим соединением dst в обход get_db — явный bump_revision(db) поднимает
    счётчик. Реальный путь import_from_folder → _import_common →
    _additive_copy, БЕЗ моков. Конвенция источника —
    test_backup.py::_folder_import_case (temp БД + schema + контент)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Живое дерево")
        db.create_person_row(conn, name="Анна", tree_id=tree["id"])
    with db.get_db() as conn:
        r0 = db.get_revision(conn)
    assert r0 > 0, "цель с записями — ревизия должна быть > 0"

    src = tmp_path / "source"
    (src / "data").mkdir(parents=True)
    conn = sqlite3.connect(str(src / "data" / "kinledger.db"))
    conn.executescript(db.SCHEMA)
    conn.execute("INSERT INTO trees(id, name) VALUES ('t-src', 'Старое дерево')")
    conn.execute(
        "INSERT INTO people(id, name, tree_id) VALUES ('p1', 'Old A', 't-src')"
    )
    conn.commit()
    conn.close()

    result = backup.import_from_folder(src)
    assert result["trees"] == 1
    assert result["people"] == 1

    with db.get_db() as conn:
        r1 = db.get_revision(conn)
    assert r1 > r0, (r0, r1)
