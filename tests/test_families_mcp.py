"""MCP round-trip families: add_family / update_family / remove_family + алиас
add_relationship(type='spouse'). Механика как в smoke_test.py — подъём run.py
в subprocess на свободном порту ( изолированная temp БД через KINLEDGER_DATA_DIR)
и MCP-клиент по streamable HTTP.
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
def mcp_env(temp_db, monkeypatch):
    """Temp БД + 3 человека + запущенный run.py (изолированный) + base URL."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        a = db.create_person_row(conn, name="Анна", tree_id=tree["id"])
        b = db.create_person_row(conn, name="Борис", tree_id=tree["id"])
        c = db.create_person_row(conn, name="Василий", tree_id=tree["id"])
    ids = {"a": a["id"], "b": b["id"], "c": c["id"]}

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

    # MCP по умолчанию выключен (гейт /mcp → 403): тесты MCP-инструментов
    # включают его явно — как это делает пользователь в настройках.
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


def test_mcp_family_roundtrip(mcp_env):
    base, ids = mcp_env

    async def run():
        # 1. add_family с датами и note.
        r = await _call(base, "add_family", {
            "a_id": ids["a"], "b_id": ids["b"],
            "marriage_date": "12.06.1990", "end_date": "",
            "end_reason": "", "note": "предварительно",
        })
        assert "family" in r, r
        fam = r["family"]
        fid = fam["id"]
        assert fam["marriage_date"] == "12.06.1990"
        assert fam["note"] == "предварительно"

        # 2. get_person содержит семью с датами/note.
        gp = await _call(base, "get_person", {"id_or_name": ids["a"]})
        fams = gp.get("families", [])
        assert any(f["id"] == fid for f in fams), f"семьи не видно: {fams}"
        target = next(f for f in fams if f["id"] == fid)
        assert target["marriage_date"] == "12.06.1990"
        assert target["note"] == "предварительно"

        # 3. update_family: частичное (только end_reason+end_date); note/дата брака целы.
        r2 = await _call(base, "update_family", {
            "family_id": fid, "end_reason": "divorce", "end_date": "2005"})
        assert "family" in r2, r2
        fam2 = r2["family"]
        assert fam2["end_reason"] == "divorce"
        assert fam2["end_date"] == "2005"
        assert fam2["marriage_date"] == "12.06.1990"  # не затёрто (None)
        assert fam2["note"] == "предварительно"        # не затёрто (None)

        # 4. update_family note отдельно.
        r3 = await _call(base, "update_family", {"family_id": fid, "note": "сверено"})
        assert r3["family"]["note"] == "сверено"

        # 5. remove_family → get_person больше не содержит.
        r4 = await _call(base, "remove_family", {"family_id": fid})
        assert r4.get("ok") is True, r4
        gp2 = await _call(base, "get_person", {"id_or_name": ids["a"]})
        assert not any(f["id"] == fid for f in gp2.get("families", []))

        # 6. remove_family повторно → error (не ok).
        r5 = await _call(base, "remove_family", {"family_id": fid})
        assert "error" in r5, r5

    asyncio.run(run())


def test_mcp_add_relationship_spouse_alias(mcp_env):
    base, ids = mcp_env

    async def run():
        # Алиас type='spouse' создаёт семью БЕЗ дат.
        r = await _call(base, "add_relationship", {
            "a_id": ids["a"], "b_id": ids["c"], "type": "spouse"})
        assert r.get("ok") is True, r
        fam = r["family"]
        assert fam["marriage_date"] == ""
        assert fam["end_date"] == ""
        assert fam["end_reason"] == ""
        assert fam["note"] == ""
        fid = fam["id"]

        # Видна в get_person.
        gp = await _call(base, "get_person", {"id_or_name": ids["a"]})
        assert any(f["id"] == fid for f in gp.get("families", []))

        # get_tree_structure содержит families (список id) и top-level families.
        ts = await _call(base, "get_tree_structure", {})
        assert "families" in ts
        assert isinstance(ts["families"], list)

        # remove_relationship(type='spouse') удаляет семью пары.
        r2 = await _call(base, "remove_relationship", {
            "a_id": ids["a"], "b_id": ids["c"], "type": "spouse"})
        assert r2.get("ok") is True, r2
        gp2 = await _call(base, "get_person", {"id_or_name": ids["a"]})
        assert not any(f["id"] == fid for f in gp2.get("families", []))

    asyncio.run(run())

def test_mcp_family_marriage_orders(mcp_env):
    base, ids = mcp_env

    async def run():
        # add_family с РАЗНЫМИ персонными номерами (требование владельца
        # 26.12: у одного супруга 1-й брак, у другого 3-й) — значения видно
        # в DTO; пара нормализована (person_a < person_b).
        r = await _call(base, "add_family", {
            "a_id": ids["a"], "b_id": ids["b"],
            "marriage_order_a": 2, "marriage_order_b": 5})
        assert "family" in r, r
        fam = r["family"]
        pa, pb = sorted((ids["a"], ids["b"]))
        assert fam["a"] == pa and fam["b"] == pb
        assert fam["marriage_order_a"] == 2
        assert fam["marriage_order_b"] == 5
        fid = fam["id"]

        # update_family: смена номера ОДНОГО поля — другое не трогаем.
        r2 = await _call(base, "update_family", {
            "family_id": fid, "marriage_order_b": 3})
        assert r2["family"]["marriage_order_b"] == 3, r2
        assert r2["family"]["marriage_order_a"] == 2, r2

        # update_family без номеров — не трогаем (None).
        r3 = await _call(base, "update_family", {"family_id": fid, "note": "x"})
        assert r3["family"]["marriage_order_a"] == 2
        assert r3["family"]["marriage_order_b"] == 3
        assert r3["family"]["note"] == "x"

        # 0 и -1 не валидны как ordinal — error (для каждого поля),
        # значения не меняются.
        for field, bad in (("marriage_order_a", 0), ("marriage_order_a", -1),
                           ("marriage_order_b", 0), ("marriage_order_b", -1)):
            r4 = await _call(base, "update_family",
                             {"family_id": fid, field: bad})
            assert "error" in r4, r4
            assert field in r4["error"], r4
        r5 = await _call(base, "update_family", {"family_id": fid})
        assert r5["family"]["marriage_order_a"] == 2, r5
        assert r5["family"]["marriage_order_b"] == 3, r5

        # add_family с 0 — error (семья не создаётся) — для каждого поля.
        for field in ("marriage_order_a", "marriage_order_b"):
            r6 = await _call(base, "add_family", {
                "a_id": ids["a"], "b_id": ids["c"], field: 0})
            assert "error" in r6, r6
            assert field in r6["error"], r6

    asyncio.run(run())

