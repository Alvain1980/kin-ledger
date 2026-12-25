"""Tree-уровневый скоупинг MCP-тулов по дереву (директива владельца 25.12.2026).

Правило: tree-уровневым тулам (tree_overview, list_people,
get_tree_structure, add_person, get_tree_notes, set_tree_notes) добавлен
опциональный tree_id. Пусто → первое дерево; если в БД НЕСКОЛЬКО деревьев —
tree_id обязателен (пропуск → ошибка со списком деревьев, агент выбирает
сам, первое дерево НЕ угадывается); данные скоупятся по resolved-дереву.

Механика как в test_tree_notes_mcp.py — подъём run.py в subprocess на
свободном порту (изолированная temp БД через KINLEDGER_DATA_DIR) и
MCP-клиент по streamable HTTP.

КРИТИЧЕСКАЯ ловушка: fixture обязана создавать ЛЮДЕЙ, а не только деревья.
При COUNT(*) FROM people == 0 seed_if_empty() запускает _seed() →
db.reset_all(conn), который стирает тестовую БД ЦЕЛИКОМ вместе с созданными
деревьями. Поэтому в fixture и деревья, и люди. MCP-тула create_tree НЕТ —
деревья создаются через db.create_tree (прямой вызов БД).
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


@pytest.fixture
def tree_scope_env(temp_db, monkeypatch):
    """Temp БД + 2 дерева (у каждого свои люди с различимыми ФИО + семья в
    tree1) + запущенный run.py (изолированный) + base URL.

    Люди обязательны: при people == 0 seed_if_empty() запустит _seed() →
    db.reset_all(conn) и стёрет тестовые деревья целиком.
    """
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree1 = db.create_tree(conn, "Ивановы")
        tree2 = db.create_tree(conn, "Петровы")
        anna1 = db.create_person_row(conn, name="Анна Иванова", tree_id=tree1["id"])
        petr1 = db.create_person_row(conn, name="Пётр Иванов", tree_id=tree1["id"])
        db.create_person_row(conn, name="Анна Петрова", tree_id=tree2["id"])
        db.create_person_row(conn, name="Сергей Петров", tree_id=tree2["id"])
        # Семья только в tree1 — для скоупинга families в get_tree_structure.
        db.add_family(conn, anna1["id"], petr1["id"])
    ids = {"tree1": tree1["id"], "tree2": tree2["id"]}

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

    # MCP по умолчанию выключен (гейт /mcp → 403): включаем явно.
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


def test_single_tree_default_resolution(tree_scope_env, temp_db):
    """Одно дерево в БД → tree_id можно опустить: тул берёт его (дефолт)."""
    base, ids = tree_scope_env
    # Убираем второе дерево (и его людей) — остаётся ровно одно.
    with temp_db.get_db() as conn:
        assert temp_db.delete_tree(conn, ids["tree2"]) is True

    async def run():
        ov = await _call(base, "tree_overview", {})
        assert "error" not in ov, ov
        assert ov["people_count"] == 2, ov
        lp = await _call(base, "list_people", {})
        assert {p["name"] for p in lp["people"]} == {
            "Анна Иванова", "Пётр Иванов"}, lp
        # add_person без tree_id → человек в единственном дереве.
        a = await _call(base, "add_person", {"name": "Мария"})
        assert a.get("person", {}).get("tree_id") == ids["tree1"], a
        # Заметки без tree_id → то же дерево.
        n = await _call(base, "get_tree_notes", {})
        assert n.get("tree_id") == ids["tree1"], n

    asyncio.run(run())


def test_multi_tree_requires_tree_id(tree_scope_env):
    """Несколько деревьев → tree_id обязателен: ошибка со списком деревьев
    (id + имя); первое дерево НЕ угадывается."""
    base, ids = tree_scope_env

    async def run():
        for tool, args in [
            ("tree_overview", {}),
            ("list_people", {}),
            ("list_people", {"query": "Анна"}),
            ("get_tree_structure", {}),
            ("add_person", {"name": "Клим"}),
            ("get_tree_notes", {}),
            ("set_tree_notes", {"notes": "x"}),
        ]:
            r = await _call(base, tool, args)
            assert "error" in r, (tool, r)
            assert "tree_id is required" in r["error"], (tool, r)
            # Список доступных деревьев — чтобы агент выбрал.
            assert ids["tree1"] in r["error"] and ids["tree2"] in r["error"], (tool, r)
            assert "Ивановы" in r["error"] and "Петровы" in r["error"], (tool, r)

    asyncio.run(run())


def test_multi_tree_scoping(tree_scope_env):
    """Передача tree_id → данные только этого дерева (разные деревья —
    разные результаты)."""
    base, ids = tree_scope_env

    async def run():
        # tree_overview: состав людей только своего дерева.
        ov1 = await _call(base, "tree_overview", {"tree_id": ids["tree1"]})
        assert ov1["people_count"] == 2, ov1
        names1 = {p["name"] for g in ov1["people_by_generation"].values()
                  for p in g}
        assert names1 == {"Анна Иванова", "Пётр Иванов"}, ov1

        ov2 = await _call(base, "tree_overview", {"tree_id": ids["tree2"]})
        assert ov2["people_count"] == 2, ov2
        names2 = {p["name"] for g in ov2["people_by_generation"].values()
                  for p in g}
        assert names2 == {"Анна Петрова", "Сергей Петров"}, ov2

        # get_tree_structure: люди и семьи только своего дерева.
        st1 = await _call(base, "get_tree_structure", {"tree_id": ids["tree1"]})
        assert {p["name"] for p in st1["people"]} == {
            "Анна Иванова", "Пётр Иванов"}, st1["people"]
        assert len(st1["families"]) == 1, st1["families"]

        st2 = await _call(base, "get_tree_structure", {"tree_id": ids["tree2"]})
        assert {p["name"] for p in st2["people"]} == {
            "Анна Петрова", "Сергей Петров"}, st2["people"]
        assert st2["families"] == [], st2["families"]

        # list_people без query — все люди дерева.
        lp2 = await _call(base, "list_people", {"tree_id": ids["tree2"]})
        assert {p["name"] for p in lp2["people"]} == {
            "Анна Петрова", "Сергей Петров"}, lp2

    asyncio.run(run())


def test_list_people_query_scoped_to_tree(tree_scope_env):
    """Поиск с query скоупится по дереву: одна подстрока — люди разных
    деревьев; tree_id выбирает дерево, чужие люди не попадают."""
    base, ids = tree_scope_env

    async def run():
        # «Анна» есть в обоих деревьях — tree_id различает.
        r1 = await _call(base, "list_people",
                         {"query": "Анна", "tree_id": ids["tree1"]})
        assert [p["name"] for p in r1["people"]] == ["Анна Иванова"], r1
        r2 = await _call(base, "list_people",
                         {"query": "Анна", "tree_id": ids["tree2"]})
        assert [p["name"] for p in r2["people"]] == ["Анна Петрова"], r2
        # «Петров» — только tree2; в tree1 пусто (не «первое дерево»).
        r3 = await _call(base, "list_people",
                         {"query": "Петров", "tree_id": ids["tree2"]})
        assert {p["name"] for p in r3["people"]} == {
            "Анна Петрова", "Сергей Петров"}, r3
        r4 = await _call(base, "list_people",
                         {"query": "Петров", "tree_id": ids["tree1"]})
        assert r4["count"] == 0 and r4["people"] == [], r4

    asyncio.run(run())


def test_add_person_writes_to_resolved_tree(tree_scope_env):
    """add_person с tree_id создаёт человека в указанном дереве."""
    base, ids = tree_scope_env

    async def run():
        r = await _call(base, "add_person", {
            "name": "Клим Петров", "tree_id": ids["tree2"]})
        assert "person" in r and "error" not in r, r
        assert r["person"]["tree_id"] == ids["tree2"], r
        # Человек виден в списке людей tree2 — и не в tree1.
        lp2 = await _call(base, "list_people", {"tree_id": ids["tree2"]})
        assert "Клим Петров" in {p["name"] for p in lp2["people"]}, lp2
        lp1 = await _call(base, "list_people", {"tree_id": ids["tree1"]})
        assert "Клим Петров" not in {p["name"] for p in lp1["people"]}, lp1

    asyncio.run(run())


def test_tree_not_found(tree_scope_env):
    """Несуществующий tree_id → ошибка 'tree not found' (не молчаливый
    фоллбек на первое дерево)."""
    base, ids = tree_scope_env

    async def run():
        for tool, args in [
            ("tree_overview", {"tree_id": "no-such-tree"}),
            ("list_people", {"tree_id": "no-such-tree"}),
            ("get_tree_structure", {"tree_id": "no-such-tree"}),
            ("add_person", {"name": "Клим", "tree_id": "no-such-tree"}),
            ("get_tree_notes", {"tree_id": "no-such-tree"}),
            ("set_tree_notes", {"notes": "x", "tree_id": "no-such-tree"}),
        ]:
            r = await _call(base, tool, args)
            assert "error" in r and "tree not found" in r["error"], (tool, r)

    asyncio.run(run())


def test_generations_scoped_to_tree(tree_scope_env, temp_db):
    """Поколения в tree_overview — в рамках дерева: ребро parent_child в
    tree1 даёт 2 поколения, tree2 (без рёбер) — 1."""
    base, ids = tree_scope_env
    with temp_db.get_db() as conn:
        anna1 = temp_db.find_person_by_name(conn, "Анна Иванова")
        petr1 = temp_db.find_person_by_name(conn, "Пётр Иванов")
        temp_db.add_parent_child(conn, anna1["id"], petr1["id"])

    async def run():
        ov1 = await _call(base, "tree_overview", {"tree_id": ids["tree1"]})
        assert ov1["generations"] == 2, ov1
        ov2 = await _call(base, "tree_overview", {"tree_id": ids["tree2"]})
        assert ov2["generations"] == 1, ov2

    asyncio.run(run())
