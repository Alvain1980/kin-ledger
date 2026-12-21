"""Матрица auth-доступа (security-слой, 21.12.2026).

Паттерн — как в test_settings_toggle.py: изолированный DATA_DIR, свободный
порт, run.py-подпроцесс с окружением теста (env FAMILYTREE_DATA_DIR /
FAMILYTREE_PORT / FAMILYTREE_HOST / FAMILYTREE_TOKEN).

Матрица:
  - localhost без токена  → всё открыто (auth выключен), /api/meta публичен;
  - env FAMILYTREE_TOKEN  → /api/* и /mcp требуют Authorization: Bearer;
                            401 без заголовка / 200 с ним; /api/meta публичен;
  - network (HOST != 127.0.0.1) без env-токена → автоген <DATA_DIR>/token,
                            файл переиспользуется при повторном старте;
  - порядок на /mcp: auth (401) РАНЬШЕ гейта mcp_enabled (403).
"""

from __future__ import annotations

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
START_TIMEOUT = 60  # сек: холодный старт (импорт + сид) может быть медленным

_INITIALIZE_BODY = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "pytest-auth", "version": "0"},
    },
}
_MCP_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(data_dir: Path, port: int, token: str | None = None,
                  host: str = HOST) -> tuple[subprocess.Popen, Path]:
    """Поднять run.py в изолированном DATA_DIR; вернуть (процесс, лог-файл)."""
    env = {
        **os.environ,
        "FAMILYTREE_DATA_DIR": str(data_dir),
        "FAMILYTREE_PORT": str(port),
        "FAMILYTREE_HOST": host,
    }
    if token is None:
        env.pop("FAMILYTREE_TOKEN", None)
    else:
        env["FAMILYTREE_TOKEN"] = token
    log_path = data_dir / "server.log"
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py")],
        cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
        env=env, text=True, encoding="utf-8",
    )
    return proc, log


def _wait_up(base: str, proc: subprocess.Popen, log_path: Path,
             log) -> None:
    deadline = time.time() + START_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            if httpx.get(f"{base}/api/health", timeout=2).status_code in (200, 401):
                return  # 401 — сервер жив, просто закрыт auth'ом
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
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


@pytest.fixture
def server_factory(tmp_path):
    """Фабрика серверов с автоочисткой: factory(token=..., host=..., name=...)."""
    started: list[tuple[subprocess.Popen, Path]] = []

    def factory(token: str | None = None, host: str = HOST, name: str = "a"):
        data_dir = tmp_path / f"data-{name}"
        data_dir.mkdir(parents=True, exist_ok=True)
        port = _free_port()
        proc, log = _start_server(data_dir, port, token=token, host=host)
        base = f"http://{HOST}:{port}"
        _wait_up(base, proc, log_path=log.name, log=log)
        started.append((proc, log))
        return base, data_dir

    yield factory

    for proc, log in started:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------- localhost без токена

def test_localhost_no_token_open(server_factory):
    """Базовый сценарий: HOST=127.0.0.1, FAMILYTREE_TOKEN пуст → auth ВЫКЛЮЧЕН."""
    base, data_dir = server_factory()

    # /api/* открыты без заголовка
    r = httpx.get(f"{base}/api/tree", timeout=5)
    assert r.status_code == 200, r.text
    r = httpx.get(f"{base}/api/ui/settings", timeout=5)
    assert r.status_code == 200, r.text

    # /api/meta публичен: network выключен, auth не нужен
    m = httpx.get(f"{base}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {"network_mode": False, "auth_required": False}

    # файл токена НЕ создавался (localhost без env → файл игнорируется)
    assert not (data_dir / "token").exists()


# ------------------------------------------------- env-токен задан

def test_env_token_required_on_api_and_mcp(server_factory):
    """Env-токен задан → /api/* и /mcp требуют Bearer; /api/meta публичен."""
    token = "test-secret-token"
    base, data_dir = server_factory(token=token)

    # без заголовка → 401 JSON {"detail": "auth required"}
    for path in ("/api/tree", "/api/ui/settings", "/api/health"):
        r = httpx.get(f"{base}{path}", timeout=5)
        assert r.status_code == 401, (path, r.text)
        assert r.json() == {"detail": "auth required"}

    # с заголовком → 200
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token), timeout=5)
    assert r.status_code == 200, r.text
    r = httpx.get(f"{base}/api/health", headers=_bearer(token), timeout=5)
    assert r.status_code == 200, r.text

    # неверный токен → 401
    r = httpx.get(f"{base}/api/tree", headers=_bearer("wrong"), timeout=5)
    assert r.status_code == 401, r.text

    # /api/meta публичен даже при включённом auth
    m = httpx.get(f"{base}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {"network_mode": False, "auth_required": True}

    # /mcp без заголовка → 401 (auth раньше гейта mcp_enabled)
    p = httpx.post(f"{base}/mcp", json=_INITIALIZE_BODY,
                   headers=_MCP_HEADERS, timeout=5)
    assert p.status_code == 401, p.text
    assert p.json() == {"detail": "auth required"}

    # env-токен не пишет файл (источник — только env)
    assert not (data_dir / "token").exists()


def test_mcp_gate_order_and_intact(server_factory):
    """Порядок на /mcp: auth (401) → mcp_enabled-гейт (403). Гейт цел."""
    token = "order-token"
    base, _ = server_factory(token=token)

    # выключить MCP (нужен auth)
    p = httpx.patch(f"{base}/api/ui/settings", json={"mcp_enabled": False},
                    headers=_bearer(token), timeout=5)
    assert p.status_code == 200, p.text

    # без токена → 401 (auth ПЕРВЫЙ, не 403)
    r = httpx.post(f"{base}/mcp", json=_INITIALIZE_BODY,
                   headers=_MCP_HEADERS, timeout=5)
    assert r.status_code == 401, r.text

    # с токеном → 403 (существующий гейт mcp_enabled не сломан)
    r = httpx.post(f"{base}/mcp", json=_INITIALIZE_BODY,
                   headers={**_MCP_HEADERS, **_bearer(token)}, timeout=5)
    assert r.status_code == 403, r.text
    assert "detail" in r.json() and r.json()["detail"]


# ------------------------------------------------- network-автоген

def test_network_autogen_token_file(server_factory):
    """HOST != 127.0.0.1, env пуст → токен сгенерирован в <DATA_DIR>/token.

    Все закрытые маршруты требуют его; /api/meta публичен и сообщает
    network_mode=true; статика фронта (/) публична.
    """
    base, data_dir = server_factory(host="0.0.0.0")

    token_file = data_dir / "token"
    assert token_file.exists(), "токен не записан в network-режиме"
    token = token_file.read_text(encoding="utf-8").strip()
    assert len(token) >= 20, "слишком короткий токен"

    # /api/* закрыты
    r = httpx.get(f"{base}/api/tree", timeout=5)
    assert r.status_code == 401, r.text
    # с файловым токеном — открыты
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token), timeout=5)
    assert r.status_code == 200, r.text

    # /mcp закрыт без токена
    r = httpx.post(f"{base}/mcp", json=_INITIALIZE_BODY,
                   headers=_MCP_HEADERS, timeout=5)
    assert r.status_code == 401, r.text

    # /api/meta публичен: network_mode=true, auth_required=true
    m = httpx.get(f"{base}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {"network_mode": True, "auth_required": True}

    # статика фронта публична (index.html отдаётся без токена)
    root = httpx.get(f"{base}/", timeout=5)
    assert root.status_code in (200, 404), root.text  # 404 — если dist не собран


def test_network_token_file_reused(tmp_path):
    """Повторный сетевой старт на том же DATA_DIR → файл НЕ перегенерируется."""
    port1 = _free_port()
    dir1 = tmp_path / "data-net"
    dir1.mkdir(parents=True, exist_ok=True)

    proc1, log1 = _start_server(dir1, port1, host="0.0.0.0")
    base1 = f"http://{HOST}:{port1}"
    _wait_up(base1, proc1, log_path=log1.name, log=log1)
    token1 = (dir1 / "token").read_text(encoding="utf-8").strip()

    proc1.terminate()
    try:
        proc1.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc1.kill()
    log1.close()

    # второй старт: тот же DATA_DIR, другой порт, env по-прежнему пуст
    port2 = _free_port()
    proc2, log2 = _start_server(dir1, port2, host="0.0.0.0")
    base2 = f"http://{HOST}:{port2}"
    try:
        _wait_up(base2, proc2, log_path=log2.name, log=log2)
        token2 = (dir1 / "token").read_text(encoding="utf-8").strip()
        assert token2 == token1, "токен перегенерирован вместо переиспользования"

        # старый токен по-прежнему валиден
        r = httpx.get(f"{base2}/api/tree", headers=_bearer(token2), timeout=5)
        assert r.status_code == 200, r.text
    finally:
        proc2.terminate()
        try:
            proc2.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc2.kill()
        log2.close()


def test_network_localhost_env_token_overrides_file(tmp_path):
    """Env-токен приоритетнее файла: задан env → файл не создаётся/не читается."""
    port = _free_port()
    dir1 = tmp_path / "data-both"
    dir1.mkdir(parents=True, exist_ok=True)
    # env приоритетнее файла: даже если файл уже есть, но env задан → должен работать env-токен
    (dir1 / "token").write_text("file-token-should-be-ignored", encoding="utf-8")

    env_token = "env-wins-token"
    proc, log = _start_server(dir1, port, token=env_token, host="0.0.0.0")
    base = f"http://{HOST}:{port}"
    try:
        _wait_up(base, proc, log_path=log.name, log=log)
        r = httpx.get(f"{base}/api/tree", headers=_bearer(env_token), timeout=5)
        assert r.status_code == 200, r.text
        r = httpx.get(f"{base}/api/tree", headers=_bearer("file-token-should-be-ignored"), timeout=5)
        assert r.status_code == 401, r.text
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()