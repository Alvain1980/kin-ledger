"""MCP round-trip заметок дерева: get_tree_notes / set_tree_notes.

Механика как в test_families_mcp.py — подъём run.py в subprocess на свободном
порту (изолированная temp БД через KINLEDGER_DATA_DIR) и MCP-клиент по
streamable HTTP. Проверяем интерфейс инструментов: запись/чтение, изоляцию
по деревьям, правило tree_id (директива владельца 25.12.2026: несколько
деревьев → tree_id обязателен, ошибка со списком деревьев) и ошибку на
несуществующее дерево. Кейс «одно дерево → дефолт» покрыт в
test_mcp_tree_scope.py.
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
def notes_mcp_env(temp_db, monkeypatch):
    """Temp БД + 2 дерева + запущенный run.py (изолированный) + base URL."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree1 = db.create_tree(conn, "Дерево 1")
        tree2 = db.create_tree(conn, "Дерево 2")
        # Люди нужны, чтобы seed_if_empty был no-op (people > 0): иначе _seed()
        # вызывает reset_all() и стирает тестовые деревья.
        db.create_person_row(conn, name="Анна", tree_id=tree1["id"])
        db.create_person_row(conn, name="Борис", tree_id=tree2["id"])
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


def test_mcp_notes_roundtrip_and_isolation(notes_mcp_env):
    base, ids = notes_mcp_env

    async def run():
        # 1. set на дерево 1 → echoed tree_id + notes.
        r = await _call(base, "set_tree_notes", {
            "notes": "текст дерева 1", "tree_id": ids["tree1"]})
        assert r.get("tree_id") == ids["tree1"], r
        assert r.get("notes") == "текст дерева 1", r

        # 2. get на дерево 1 → тот же текст.
        g = await _call(base, "get_tree_notes", {"tree_id": ids["tree1"]})
        assert g.get("notes") == "текст дерева 1", g

        # 3. изоляция: дерево 2 ещё пустое.
        g2 = await _call(base, "get_tree_notes", {"tree_id": ids["tree2"]})
        assert g2.get("notes") == "", g2

    asyncio.run(run())


def test_mcp_notes_requires_tree_id_when_multiple(notes_mcp_env):
    """Директива владельца 25.12.2026: при нескольких деревьях tree_id
    обязателен — пропуск возвращает ошибку со списком деревьев (раньше
    молча бралось первое). Кейс «одно дерево → дефолт» покрыт в
    test_mcp_tree_scope.py."""
    base, ids = notes_mcp_env

    async def run():
        g = await _call(base, "get_tree_notes", {})
        assert "error" in g and "tree_id is required" in g["error"], g
        # Список доступных деревьев (id + имя) — чтобы агент выбрал.
        assert ids["tree1"] in g["error"] and ids["tree2"] in g["error"], g
        s = await _call(base, "set_tree_notes", {"notes": "дефолт"})
        assert "error" in s and "tree_id is required" in s["error"], s
        # Явный tree_id работает как раньше.
        r = await _call(base, "set_tree_notes", {
            "notes": "дефолт", "tree_id": ids["tree1"]})
        assert r.get("tree_id") == ids["tree1"], r

    asyncio.run(run())


def test_mcp_notes_tree_not_found(notes_mcp_env):
    base, ids = notes_mcp_env

    async def run():
        g = await _call(base, "get_tree_notes", {"tree_id": "no-such-tree"})
        assert "error" in g, g
        s = await _call(base, "set_tree_notes", {"notes": "x", "tree_id": "no-such-tree"})
        assert "error" in s, s

    asyncio.run(run())
