"""Настройки интерфейса: round-trip новых ключей + динамический гейт /mcp.

Покрывает (дельта 20.12.2026):
  - UiSettings.mcp_enabled / UiSettings.font_family: round-trip через
    PATCH/GET /api/ui/settings, невалидное значение → 422 (как диапазоны),
    старые ключи (theme, circle_size, …) не сломаны;
  - гейт /mcp: при mcp_enabled=False ЛЮБОЙ запрос (POST/GET, точный /mcp
    и подпути) → 403 {"detail": …}, REST-маршруты не затрагиваются;
    при mcp_enabled=True MCP-сессия инициализируется — переключение
    работает НА ЛЕТУ (тот же сервер, без рестарта).

Механика как в test_families_mcp.py — подъём run.py в subprocess на
свободном порту (изолированная temp БД через FAMILYTREE_DATA_DIR) +
MCP-клиент по streamable HTTP.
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

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
START_TIMEOUT = 40.0

# JSON-RPC initialize-тело для «сырых» запросов к /mcp (гейт отвечает 403
# до парсинга, но тело держим валидным — проверяем именно статус).
_INITIALIZE_BODY = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "settings-toggle-test", "version": "0"},
    },
}
_MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


@pytest.fixture
def server_env(temp_db, monkeypatch):
    """Temp БД + запущенный run.py (изолированный) + base URL."""
    db = temp_db
    db.init_db()

    port = _free_port()
    monkeypatch.setenv("FAMILYTREE_DATA_DIR", str(db.DATA_DIR))
    monkeypatch.setenv("FAMILYTREE_PORT", str(port))
    log_path = db.DATA_DIR / "server.log"
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py")],
        cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
        env=os.environ, text=True, encoding="utf-8",
    )
    base = f"http://{HOST}:{port}"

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
        pytest.fail(
            f"сервер не поднялся; лог: "
            f"{log_path.read_text(encoding='utf-8', errors='replace')[-2000:]}"
        )

    yield base

    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    log.close()


async def _mcp_initialize(base: str) -> bool:
    """Инициализация MCP-сессии; True — успех, False — клиент не смог."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client
    try:
        async with streamablehttp_client(f"{base}/mcp") as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
    except Exception:
        return False
    return True


# ------------------------------------------------------------- round-trip

def test_settings_defaults_and_existing_keys(server_env):
    """GET отдаёт дефолты (включая новые ключи); старые ключи живы.

    Невалидное font_family → 422 (та же ветка ValidationError, что и
    значения вне диапазонов); состояние после отказа не меняется.
    """
    base = server_env
    r = httpx.get(f"{base}/api/ui/settings", timeout=5)
    assert r.status_code == 200
    s = r.json()
    # новые ключи с зафиксированными дефолтами
    assert s["mcp_enabled"] is False
    assert s["font_family"] == "sans"
    # существующие ключи не сломаны
    assert s["theme"] == "dark"
    assert s["circle_size"] == 124
    assert s["font_size"] == 14
    assert s["texture_opacity"] == 1.0

    # старые ключи: round-trip + слияние с новыми не мешает
    r2 = httpx.patch(f"{base}/api/ui/settings", json={"theme": "light"}, timeout=5)
    assert r2.status_code == 200, r2.text
    assert r2.json()["theme"] == "light"
    r3 = httpx.patch(f"{base}/api/ui/settings", json={"circle_size": 150}, timeout=5)
    assert r3.json()["circle_size"] == 150
    assert r3.json()["theme"] == "light"  # частичное слияние целое
    assert r3.json()["mcp_enabled"] is False

    # невалидное значение font_family → 422, запись не меняется
    bad = httpx.patch(
        f"{base}/api/ui/settings", json={"font_family": "comic"}, timeout=5
    )
    assert bad.status_code == 422, bad.text
    g = httpx.get(f"{base}/api/ui/settings", timeout=5).json()
    assert g["font_family"] == "sans"


def test_settings_new_fields_roundtrip(server_env):
    """PATCH mcp_enabled=false → GET false; font_family serif/round — round-trip."""
    base = server_env

    r = httpx.patch(f"{base}/api/ui/settings", json={"mcp_enabled": False}, timeout=5)
    assert r.status_code == 200, r.text
    assert r.json()["mcp_enabled"] is False
    g = httpx.get(f"{base}/api/ui/settings", timeout=5).json()
    assert g["mcp_enabled"] is False

    r2 = httpx.patch(f"{base}/api/ui/settings", json={"font_family": "serif"}, timeout=5)
    assert r2.status_code == 200, r2.text
    g2 = httpx.get(f"{base}/api/ui/settings", timeout=5).json()
    assert g2["font_family"] == "serif"
    assert g2["mcp_enabled"] is False  # частичное слияние: mcp_enabled цел

    r3 = httpx.patch(f"{base}/api/ui/settings", json={"font_family": "round"}, timeout=5)
    assert r3.status_code == 200, r3.text
    g3 = httpx.get(f"{base}/api/ui/settings", timeout=5).json()
    assert g3["font_family"] == "round"


# ------------------------------------------------------------- гейт /mcp

def test_mcp_gate_blocks_when_disabled(server_env):
    """mcp_enabled=False → ЛЮБОЙ запрос к /mcp получает 403; REST не задет.

    Проверяются: точный /mcp (POST и GET), подпуть /mcp/..., MCP-клиент
    (initialize не проходит) и соседние REST-маршруты (работают).
    """
    base = server_env
    r = httpx.patch(f"{base}/api/ui/settings", json={"mcp_enabled": False}, timeout=5)
    assert r.status_code == 200, r.text

    # POST /mcp (JSON-RPC initialize) → 403 + понятный detail
    p = httpx.post(
        f"{base}/mcp", json=_INITIALIZE_BODY, headers=_MCP_HEADERS, timeout=5
    )
    assert p.status_code == 403, p.text
    assert p.headers["content-type"].startswith("application/json")
    assert "detail" in p.json() and p.json()["detail"]

    # GET /mcp (SSE-поток) → тоже 403
    g = httpx.get(f"{base}/mcp", headers={"Accept": "text/event-stream"}, timeout=5)
    assert g.status_code == 403

    # подпуть /mcp/... → 403
    s = httpx.post(f"{base}/mcp/messages", json=_INITIALIZE_BODY, timeout=5)
    assert s.status_code == 403

    # MCP-клиент при выключенном гейте не инициализируется
    assert asyncio.run(_mcp_initialize(base)) is False

    # не-/mcp маршруты не затрагиваются
    assert httpx.get(f"{base}/api/health", timeout=5).status_code == 200
    assert httpx.get(f"{base}/api/ui/settings", timeout=5).status_code == 200


def test_mcp_gate_default_off(server_env):
    """Свежий сервер без PATCH: MCP выключен по умолчанию → /mcp отвечает 403.

    Прямое покрытие нового дефолта (mcp_enabled=False): гейт отклоняет запрос
    ещё до всякого явного выключения.
    """
    base = server_env
    p = httpx.post(f"{base}/mcp", json=_INITIALIZE_BODY, headers=_MCP_HEADERS, timeout=5)
    assert p.status_code == 403, p.text
    assert asyncio.run(_mcp_initialize(base)) is False


def test_mcp_gate_fail_closed_on_storage_error(monkeypatch):
    """Fail-closed: при сбое чтения настроек гейт выключает MCP (не включает).

    Юнит-уровень: подменяем db.get_db так, чтобы чтение meta падало, и
    проверяем, что mcp_enabled() возвращает False. Раньше (fail-open)
    аварийная ветка возвращала True — MCP открывался при любом сбое
    хранилища, что противоречило дефолту False (fail-closed — при сбое
    MCP остаётся выключен).
    """
    from familytree import db as ft_db
    from familytree import ui_settings

    def _boom(*args, **kwargs):
        raise RuntimeError("имитация сбоя хранилища настроек")

    monkeypatch.setattr(ft_db, "get_db", _boom)
    assert ui_settings.mcp_enabled() is False


def test_mcp_gate_dynamic_reenable(server_env):
    """Переключение НА ЛЕТУ: false → 403, true → MCP работает (без рестарта)."""
    base = server_env

    httpx.patch(f"{base}/api/ui/settings", json={"mcp_enabled": False}, timeout=5)
    p = httpx.post(f"{base}/mcp", json=_INITIALIZE_BODY, headers=_MCP_HEADERS, timeout=5)
    assert p.status_code == 403, p.text
    assert asyncio.run(_mcp_initialize(base)) is False

    # включаем обратно — тот же процесс сервера, рестарта не было
    httpx.patch(f"{base}/api/ui/settings", json={"mcp_enabled": True}, timeout=5)
    g = httpx.get(f"{base}/api/ui/settings", timeout=5).json()
    assert g["mcp_enabled"] is True

    async def run():
        from mcp import ClientSession
        from mcp.client.streamable_http import streamablehttp_client
        async with streamablehttp_client(f"{base}/mcp") as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                return len(tools.tools)

    assert asyncio.run(run()) > 0