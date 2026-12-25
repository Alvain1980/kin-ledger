"""Паритет проверок ребра parent_child: REST add_parent/create_person ↔ MCP
add_relationship/add_person (фикс P1-5, 23.12.2026).

До фикса: проверки (self-loop, цикл, cross-tree) были только в REST add_parent —
MCP add_relationship(type='parent_child') и создание человека со связями
создавали такие рёбра молча. Плюс REST create_person не отсекал пересечение
parent_ids/child_ids (встречные рёбра X→новый и новый→X — цикл в графе).

REST — in-process TestClient (конвенция test_families_rest.py); MCP —
subprocess run.py + streamable HTTP (конвенция test_families_mcp.py).
Прод-БД не трогается — всё на фикстуре temp_db.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
START_TIMEOUT = 40.0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _tree_edges(client) -> set[tuple[str, str]]:
    """Множество рёбер parent_child из GET /api/tree: {(parent_id, child_id)}."""
    r = client.get("/api/tree")
    assert r.status_code == 200, r.text
    return {(e["parent_id"], e["child_id"]) for e in r.json().get("parent_child", [])}


@pytest.fixture
def rest_env(temp_db):
    """Temp БД + 2 дерева (a,b — tree1; c — tree2) + TestClient."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree1 = db.create_tree(conn, "Дерево 1")
        tree2 = db.create_tree(conn, "Дерево 2")
        a = db.create_person_row(conn, name="Анна", tree_id=tree1["id"])
        b = db.create_person_row(conn, name="Борис", tree_id=tree1["id"])
        c = db.create_person_row(conn, name="Василий", tree_id=tree2["id"])
    ids = {"tree1": tree1["id"], "tree2": tree2["id"],
           "a": a["id"], "b": b["id"], "c": c["id"]}

    from fastapi.testclient import TestClient
    from familytree.app import create_app
    with TestClient(create_app()) as client:
        yield client, ids


@pytest.fixture
def mcp_env(temp_db, monkeypatch):
    """Temp БД + 3 человека (a,b,c — tree1) + запущенный run.py + base URL.

    Механика как в test_families_mcp.py: изолированная temp БД через
    KINLEDGER_DATA_DIR, MCP включается через PATCH /api/ui/settings.
    В ids также tree1 — id дерева (директива 25.12.2026: когда тест создаёт
    второе дерево, tree-уровневым тулам нужен явный tree_id).
    """
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree1 = db.create_tree(conn, "Дерево 1")
        a = db.create_person_row(conn, name="Анна", tree_id=tree1["id"])
        b = db.create_person_row(conn, name="Борис", tree_id=tree1["id"])
        c = db.create_person_row(conn, name="Василий", tree_id=tree1["id"])
    ids = {"a": a["id"], "b": b["id"], "c": c["id"], "tree1": tree1["id"]}

    port = _free_port()
    monkeypatch.setenv("KINLEDGER_DATA_DIR", str(db.DATA_DIR))
    monkeypatch.setenv("KINLEDGER_PORT", str(port))
    log_path = db.DATA_DIR / "server.log"
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py")],
        cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
        env=os.environ, text=True, encoding="utf-8",
    )
    base = f"http://{HOST}:{port}"

    import httpx
    deadline = time.time() + START_TIMEOUT
    up = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            if httpx.get(f"{base}/api/health", timeout=2).status_code == 200:
                up = True
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    if not up:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        pytest.fail(f"сервер не поднялся; лог: {log_path.read_text(encoding='utf-8', errors='replace')[-2000:]}")

    r = httpx.patch(f"{base}/api/ui/settings", json={"mcp_enabled": True}, timeout=5)
    assert r.status_code == 200, f"включение MCP не сработало: {r.status_code} {r.text}"
    assert r.json().get("mcp_enabled") is True

    yield base, ids

    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    log.close()


async def _call(base: str, name: str, args: dict) -> dict:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    async with streamablehttp_client(f"{base}/mcp") as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            res = await session.call_tool(name, arguments=args)
            return json.loads(res.content[0].text)


# ------------------------------------------------- REST: add_parent

def test_rest_add_parent_self_loop_400(rest_env):
    client, ids = rest_env
    r = client.post(f"/api/people/{ids['a']}/parents", json={"parent_id": ids["a"]})
    assert r.status_code == 400, r.text
    assert r.json()["error"] == "cannot be own parent"
    assert (ids["a"], ids["a"]) not in _tree_edges(client)


def test_rest_add_parent_cycle_400(rest_env):
    client, ids = rest_env
    # Легальное ребро a → b.
    r = client.post(f"/api/people/{ids['b']}/parents", json={"parent_id": ids["a"]})
    assert r.status_code == 200, r.text
    # Попытка замкнуть: b → a (a уже потомок b).
    r = client.post(f"/api/people/{ids['a']}/parents", json={"parent_id": ids["b"]})
    assert r.status_code == 400, r.text
    assert r.json()["error"] == "cycle detected: parent is a descendant"
    # Ребро-петля не создано: только a → b.
    assert _tree_edges(client) == {(ids["a"], ids["b"])}


def test_rest_add_parent_cross_tree_400(rest_env):
    client, ids = rest_env
    r = client.post(f"/api/people/{ids['a']}/parents", json={"parent_id": ids["c"]})
    assert r.status_code == 400, r.text
    assert "cross-tree link not allowed" in r.json()["error"]
    assert (ids["c"], ids["a"]) not in _tree_edges(client)


# ------------------------------------------------- REST: create_person

def test_rest_create_person_parent_child_overlap_400(rest_env):
    client, ids = rest_env
    before = client.get("/api/tree").json()["stats"]["people_count"]
    r = client.post("/api/people", json={
        "name": "Клим",
        "parent_ids": [ids["b"], ids["a"]],
        "child_ids": [ids["a"]],
    })
    assert r.status_code == 400, r.text
    assert "both parent_ids and child_ids" in r.json()["error"]
    # Человек НЕ создан, встречных рёбер нет.
    after = client.get("/api/tree").json()["stats"]["people_count"]
    assert after == before
    assert (ids["a"], ids["a"]) not in _tree_edges(client)


def test_rest_create_person_links_still_work(rest_env):
    """Позитивный паритет: обычные связи при создании работают как прежде."""
    client, ids = rest_env
    r = client.post("/api/people", json={
        "name": "Детишка",
        "parent_ids": [ids["a"]],
        "child_ids": [],
    })
    assert r.status_code == 201, r.text
    new_id = r.json()["id"]
    assert (ids["a"], new_id) in _tree_edges(client)


# ------------------------------------------------- MCP: add_relationship

def test_mcp_add_relationship_parent_child_rejections(mcp_env):
    base, ids = mcp_env

    async def run():
        # self-loop.
        r = await _call(base, "add_relationship", {
            "a_id": ids["a"], "b_id": ids["a"], "type": "parent_child"})
        assert r.get("error") == "cannot be own parent", r

        # cross-tree: a (tree1) и c (tree2)... в mcp_env все в tree1, поэтому
        # cross-tree проверяется ниже через add_person; здесь — цикл.
        # легальное ребро a → b, затем попытка замкнуть b → a.
        r = await _call(base, "add_relationship", {
            "a_id": ids["a"], "b_id": ids["b"], "type": "parent_child"})
        assert r.get("ok") is True, r
        r = await _call(base, "add_relationship", {
            "a_id": ids["b"], "b_id": ids["a"], "type": "parent_child"})
        assert r.get("error") == "cycle detected: parent is a descendant", r

        # плохие рёбра не созданы: ровно одно a → b (по children/parents
        # каждого человека; get_tree_structure не отдаёт top-level parent_child).
        ts = await _call(base, "get_tree_structure", {})
        by_id = {p["id"]: p for p in ts["people"]}
        assert by_id[ids["b"]]["parents"] == [ids["a"]], by_id[ids["b"]]
        assert by_id[ids["a"]]["parents"] == [], by_id[ids["a"]]
        assert by_id[ids["a"]]["children"] == [ids["b"]], by_id[ids["a"]]
        assert by_id[ids["b"]]["children"] == [], by_id[ids["b"]]

    asyncio.run(run())


def test_mcp_add_relationship_cross_tree_400(mcp_env, temp_db, monkeypatch):
    """Cross-tree через MCP: второй человек создаётся во ВТОРОМ дереве, затем
    попытка связать его с человеком первого дерева → отказ."""
    base, ids = mcp_env
    import httpx
    with temp_db.get_db() as conn:
        tree2 = temp_db.create_tree(conn, "Дерево 2")
        d = temp_db.create_person_row(conn, name="Дмитрий", tree_id=tree2["id"])
    did = d["id"]

    async def run():
        r = await _call(base, "add_relationship", {
            "a_id": ids["a"], "b_id": did, "type": "parent_child"})
        assert "error" in r and "cross-tree" in r["error"], r

    asyncio.run(run())


# ------------------------------------------------- MCP: add_person
# (у add_person нет child_ids — пересечение списков невозможно по построению;
#  проверяемые ветки: легальные связи и откат при отказе валидатора)

def test_mcp_add_person_with_parent_ok(mcp_env):
    """Легальный parent_ids через MCP: человек создан, ребро на месте."""
    base, ids = mcp_env

    async def run():
        r = await _call(base, "add_person", {
            "name": "Клим", "parent_ids": [ids["a"]]})
        assert "person" in r and "error" not in r, r
        ts = await _call(base, "get_tree_structure", {})
        klim = next((p for p in ts["people"] if p["name"] == "Клим"), None)
        assert klim is not None, ts["people"]
        assert klim["parents"] == [ids["a"]], klim

    asyncio.run(run())


def test_mcp_add_person_cross_tree_rollback(mcp_env, temp_db):
    """Cross-tree при создании: новый человек создаётся в tree1 (tree_id
    передаётся явно — директива 25.12.2026: при нескольких деревьях
    tree-уровневый тул требует tree_id), а родитель — во второе → отказ
    валидатора; человек НЕ остаётся в БД (атомарность отката, P1-5)."""
    base, ids = mcp_env
    with temp_db.get_db() as conn:
        tree2 = temp_db.create_tree(conn, "Дерево 2")
        d = temp_db.create_person_row(conn, name="Дмитрий", tree_id=tree2["id"])
    did = d["id"]

    async def run():
        before = await _call(base, "tree_overview", {"tree_id": ids["tree1"]})
        r = await _call(base, "add_person", {
            "name": "Клим", "parent_ids": [did], "tree_id": ids["tree1"]})
        assert "error" in r and "cross-tree" in r["error"], r
        # Атомарность: человек не создан, people_count не изменился.
        after = await _call(base, "tree_overview", {"tree_id": ids["tree1"]})
        assert after["people_count"] == before["people_count"], (before, after)
        gp = await _call(base, "get_person", {"id_or_name": "Клим"})
        assert "person" not in gp, gp

    asyncio.run(run())


def test_mcp_add_person_spouse_cross_tree_rollback(mcp_env, temp_db):
    """P1-1 регресс: cross-tree СУПРУГ при создании — валидатор пары вызывается
    ДО add_family (паритет с REST и с add_family/add_relationship type='spouse');
    человек НЕ остаётся в БД (атомарность отката). На старом коде (без
    валидации супруга) семья создавалась бы молча — тест упал бы.
    tree_id передаётся явно (директива 25.12.2026: тест создаёт второе дерево)."""
    base, ids = mcp_env
    with temp_db.get_db() as conn:
        tree2 = temp_db.create_tree(conn, "Дерево 2")
        d = temp_db.create_person_row(conn, name="Дмитрий", tree_id=tree2["id"])
    did = d["id"]

    async def run():
        before = await _call(base, "tree_overview", {"tree_id": ids["tree1"]})
        r = await _call(base, "add_person", {
            "name": "Клим", "spouse_id": did, "tree_id": ids["tree1"]})
        assert "error" in r and "cross-tree" in r["error"], r
        # Атомарность: человек не создан, people_count не изменился.
        after = await _call(base, "tree_overview", {"tree_id": ids["tree1"]})
        assert after["people_count"] == before["people_count"], (before, after)
        gp = await _call(base, "get_person", {"id_or_name": "Клим"})
        assert "person" not in gp, gp

    asyncio.run(run())


def test_mcp_add_person_spouse_cross_tree_after_valid_parents_rollback(mcp_env, temp_db):
    """P1-1 регресс (кейс 2): валидный parent_ids (tree1) + cross-tree spouse_id
    — ребро родителя добавляется, затем супруг отклоняется валидатором;
    откат удаляет человека И ребро родителя (parent_child ON DELETE CASCADE) —
    висячих рёбер в графе не остаётся."""
    base, ids = mcp_env
    import httpx
    with temp_db.get_db() as conn:
        tree2 = temp_db.create_tree(conn, "Дерево 2")
        d = temp_db.create_person_row(conn, name="Дмитрий", tree_id=tree2["id"])
    did = d["id"]

    async def run():
        before = httpx.get(f"{base}/api/tree", timeout=5).json()
        before_edges = {(e["parent_id"], e["child_id"])
                        for e in before.get("parent_child", [])}
        before_count = before["stats"]["people_count"]
        r = await _call(base, "add_person", {
            "name": "Ольга", "parent_ids": [ids["a"]], "spouse_id": did,
            "tree_id": ids["tree1"]})
        assert "error" in r and "cross-tree" in r["error"], r
        # Атомарность: человек не создан, ребро родителя не повисло.
        after = httpx.get(f"{base}/api/tree", timeout=5).json()
        after_edges = {(e["parent_id"], e["child_id"])
                       for e in after.get("parent_child", [])}
        assert after["stats"]["people_count"] == before_count, (before, after)
        assert after_edges == before_edges, (before_edges, after_edges)
        gp = await _call(base, "get_person", {"id_or_name": "Ольга"})
        assert "person" not in gp, gp

    asyncio.run(run())


# ------------------------------------------------- паритет

def test_mcp_rest_parent_child_parity(mcp_env):
    """Успешный parent_child через REST и MCP даёт одинаковый граф."""
    base, ids = mcp_env
    import httpx

    # Двое новых людей в tree1 (через REST).
    r = httpx.post(f"{base}/api/people", json={"name": "Григорий"}, timeout=5)
    assert r.status_code == 201, r.text
    d = r.json()["id"]
    r = httpx.post(f"{base}/api/people", json={"name": "Дарья"}, timeout=5)
    assert r.status_code == 201, r.text
    e = r.json()["id"]

    # REST-ребро: a → b.
    r = httpx.post(f"{base}/api/people/{ids['b']}/parents",
                   json={"parent_id": ids["a"]}, timeout=5)
    assert r.status_code == 200, r.text

    # MCP-ребро: d → e.
    async def run():
        r = await _call(base, "add_relationship", {
            "a_id": d, "b_id": e, "type": "parent_child"})
        assert r.get("ok") is True, r

    asyncio.run(run())

    # Граф одинаков с обеих сторон: {(a,b), (d,e)}.
    ts = httpx.get(f"{base}/api/tree", timeout=5).json()
    edges = {(x["parent_id"], x["child_id"]) for x in ts.get("parent_child", [])}
    assert edges == {(ids["a"], ids["b"]), (d, e)}, edges
