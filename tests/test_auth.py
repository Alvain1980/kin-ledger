"""Матрица auth-доступа (security-слой, 21.12.2026).

Паттерн — как в test_settings_toggle.py: изолированный DATA_DIR, свободный
порт, run.py-подпроцесс с окружением теста (env KINLEDGER_DATA_DIR /
KINLEDGER_PORT / KINLEDGER_HOST / KINLEDGER_TOKEN).

Матрица:
  - localhost без токена  → всё открыто (auth выключен), /api/meta публичен;
  - env KINLEDGER_TOKEN  → /api/* и /mcp требуют Authorization: Bearer;
                            401 без заголовка / 200 с ним; /api/meta публичен;
  - network (HOST != 127.0.0.1) без env-токена → автоген <DATA_DIR>/token,
                            файл переиспользуется при повторном старте;
  - порядок на /mcp: auth (401) РАНЬШЕ гейта mcp_enabled (403);
  - localhost + файл токена (дельта 22.12.2026) → auth ВКЛЮЧЁН везде:
    presence файла = аутентификация, даже на 127.0.0.1;
  - REST /api/auth/token (GET/POST/DELETE, дельта 22.12.2026): live-генерация
    и удаление ключа действуют СРАЗУ, без рестарта; env-приоритет → 409;
  - network-режим: удаление ключа ЗАПРЕЩЕНО (DELETE → 409, P0-2 23.12.2026) —
    файл сохраняется, auth остаётся включён; ротация доступна в обоих режимах.
  - /api/meta token_source (W10): 'env'/'file'/None — источник актуального
    токена для хинта TokenGate; значение токена публичным маршрутом НЕ
    раскрывается.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

import familytree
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
        "KINLEDGER_DATA_DIR": str(data_dir),
        "KINLEDGER_PORT": str(port),
        "KINLEDGER_HOST": host,
        # русские печати сервера (run.py/автоген) должны попасть в лог
        # как UTF-8, а не в кодировке Windows-консоли (cp866/cp1251)
        "PYTHONIOENCODING": "utf-8",
    }
    if token is None:
        # оба имени (новое + legacy-алиас): иначе хост-окружение разработчика
        # протечёт в «сервер без токена» через fallback config
        env.pop("KINLEDGER_TOKEN", None)
        env.pop("FAMILYTREE_TOKEN", None)
    else:
        env["KINLEDGER_TOKEN"] = token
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
    """Базовый сценарий: HOST=127.0.0.1, KINLEDGER_TOKEN пуст → auth ВЫКЛЮЧЕН."""
    base, data_dir = server_factory()

    # /api/* открыты без заголовка
    r = httpx.get(f"{base}/api/tree", timeout=5)
    assert r.status_code == 200, r.text
    r = httpx.get(f"{base}/api/ui/settings", timeout=5)
    assert r.status_code == 200, r.text

    # /api/meta публичен: network выключен, auth не нужен, источника токена нет
    m = httpx.get(f"{base}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {
        "network_mode": False,
        "auth_required": False,
        "token_source": None,
        "version": familytree.__version__,
    }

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

    # /api/meta публичен даже при включённом auth (источник — env)
    m = httpx.get(f"{base}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {
        "network_mode": False,
        "auth_required": True,
        "token_source": "env",
        "version": familytree.__version__,
    }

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

    # /api/meta публичен: network_mode=true, auth_required=true, источник — файл
    m = httpx.get(f"{base}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {
        "network_mode": True,
        "auth_required": True,
        "token_source": "file",
        "version": familytree.__version__,
    }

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


# ------------------------------------------------- файл токена на localhost
# Дельта 22.12.2026: presence токена (env ИЛИ файл) = auth на ВСЕХ
# поверхностях, включая localhost. Файл, записанный до старта (например,
# сгенерированный с более ранней версии/другого процесса), включает auth.

def test_localhost_file_token_required():
    """HOST=127.0.0.1, env пуст, файл токена уже есть → auth ВКЛЮЧЁН.

    Файл пишем до старта (сценарий: ключ сгенерирован ранее — другим
    процессом или более ранней версией; presence файла = auth везде).
    """
    token = "preexisting-file-token"
    port = _free_port()
    dir1 = Path(tempfile.mkdtemp(prefix="ft-file-token-"))
    try:
        (dir1 / "token").write_text(token, encoding="utf-8")
        proc, log = _start_server(dir1, port, token=None, host=HOST)
        base = f"http://{HOST}:{port}"
        _wait_up(base, proc, log_path=log.name, log=log)

        # без Bearer → 401 (auth включён presence-ем файла)
        r = httpx.get(f"{base}/api/tree", timeout=5)
        assert r.status_code == 401, r.text
        assert r.json() == {"detail": "auth required"}

        # с файловым токеном → 200
        r = httpx.get(f"{base}/api/tree", headers=_bearer(token), timeout=5)
        assert r.status_code == 200, r.text

        # неверный токен → 401
        r = httpx.get(f"{base}/api/tree", headers=_bearer("wrong"), timeout=5)
        assert r.status_code == 401, r.text

        # /api/meta публичен и сообщает auth_required=true, источник — файл
        m = httpx.get(f"{base}/api/meta", timeout=5)
        assert m.status_code == 200, m.text
        assert m.json() == {
            "network_mode": False,
            "auth_required": True,
            "token_source": "file",
            "version": familytree.__version__,
        }

        # GET /api/auth/token: source=file
        g = httpx.get(f"{base}/api/auth/token", headers=_bearer(token), timeout=5)
        assert g.status_code == 200, g.text
        assert g.json() == {"token": token, "source": "file", "auth_required": True}

        # статика фронта публична (UI не секрет)
        root = httpx.get(f"{base}/", timeout=5)
        assert root.status_code in (200, 404), root.text
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        shutil.rmtree(dir1, ignore_errors=True)


# ------------------------------------------------- /api/meta token_source (W10)

def test_api_meta_token_source(server_factory):
    """W10: /api/meta сообщает источник актуального токена для хинта TokenGate.

    Три кейса: env (KINLEDGER_TOKEN задан) → 'env'; сервер без токена →
    None; файл ключа (live-генерация через настройки) → 'file'. Маршрут
    публичный — ЗНАЧЕНИЕ токена раскрывать ЗАПРЕЩЕНО: проверяем, что в
    ответе нет ни ключа 'token', ни самого значения токена.
    """
    # env-токен задан → source='env'
    env_token = "meta-source-env-token"
    base_env, _ = server_factory(token=env_token, name="meta-env")
    m = httpx.get(f"{base_env}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {
        "network_mode": False,
        "auth_required": True,
        "token_source": "env",
        "version": familytree.__version__,
    }
    body = m.json()
    assert "token" not in body, "публичный /api/meta не должен раскрывать значение токена"
    assert env_token not in m.text, "значение env-токена просочилось в /api/meta"

    # сервер без токена (localhost, env пуст) → source=None
    base_none, _ = server_factory(name="meta-none")
    m = httpx.get(f"{base_none}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {
        "network_mode": False,
        "auth_required": False,
        "token_source": None,
        "version": familytree.__version__,
    }

    # файл ключа (live-генерация через настройки) → source='file'
    base_file, data_dir = server_factory(name="meta-file")
    p = httpx.post(f"{base_file}/api/auth/token", timeout=5)
    assert p.status_code == 200, p.text
    file_token = p.json()["token"]
    assert (data_dir / "token").exists(), "файл ключа не создан"
    m = httpx.get(f"{base_file}/api/meta", timeout=5)
    assert m.status_code == 200, m.text
    assert m.json() == {
        "network_mode": False,
        "auth_required": True,
        "token_source": "file",
        "version": familytree.__version__,
    }
    assert file_token not in m.text, "значение файлового токена просочилось в /api/meta"


# ------------------------------------------------- REST /api/auth/token (live)

def test_auth_token_generate_delete_live(server_factory):
    """GET/POST/DELETE /api/auth/token: live-переключение без рестарта.

    localhost открыт → POST создаёт файл и печатает в консоль → следующий
    запрос требует Bearer (401 без / 200 с) → POST повторно = ротация
    (старый токен умирает) → DELETE убирает файл → localhost снова открыт.
    """
    base, data_dir = server_factory(name="token-live")
    token_file = data_dir / "token"

    # старт открыт: GET статуса — открыт, ключа нет
    g = httpx.get(f"{base}/api/auth/token", timeout=5)
    assert g.status_code == 200, g.text
    assert g.json() == {"token": None, "source": None, "auth_required": False}
    r = httpx.get(f"{base}/api/tree", timeout=5)
    assert r.status_code == 200, r.text

    # генерация: 200 + токен + файл + печать в консоль
    p = httpx.post(f"{base}/api/auth/token", timeout=5)
    assert p.status_code == 200, p.text
    token = p.json()["token"]
    assert isinstance(token, str) and len(token) >= 20
    assert token_file.exists(), "файл токена не создан"
    assert token_file.read_text(encoding="utf-8").strip() == token
    log_text = (data_dir / "server.log").read_text(encoding="utf-8", errors="replace")
    assert "[Kin Ledger]" in log_text and "ключ доступа сгенерирован" in log_text, (
        "печать ключа в консоль не найдена в логе"
    )

    # LIVE: следующий запрос уже требует Bearer
    r = httpx.get(f"{base}/api/tree", timeout=5)
    assert r.status_code == 401, r.text
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token), timeout=5)
    assert r.status_code == 200, r.text
    r = httpx.get(f"{base}/api/tree", headers=_bearer("stale"), timeout=5)
    assert r.status_code == 401, r.text

    # статус: source=file, auth_required=true
    g = httpx.get(f"{base}/api/auth/token", headers=_bearer(token), timeout=5)
    assert g.json() == {"token": token, "source": "file", "auth_required": True}

    # ротация: новый токен, старый умирает
    p2 = httpx.post(f"{base}/api/auth/token", headers=_bearer(token), timeout=5)
    assert p2.status_code == 200, p2.text
    token2 = p2.json()["token"]
    assert token2 != token, "ротация вернула тот же токен"
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token), timeout=5)
    assert r.status_code == 401, "старый токен пережил ротацию"
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token2), timeout=5)
    assert r.status_code == 200, r.text

    # удаление: файл исчезает, localhost снова открыт (live)
    d = httpx.delete(f"{base}/api/auth/token", headers=_bearer(token2), timeout=5)
    assert d.status_code == 200, d.text
    assert d.json() == {"token": None, "source": None, "auth_required": False}
    assert not token_file.exists(), "файл токена не удалён"
    r = httpx.get(f"{base}/api/tree", timeout=5)
    assert r.status_code == 200, "после удаления сервер не открылся"
    g = httpx.get(f"{base}/api/auth/token", timeout=5)
    assert g.json()["auth_required"] is False

    # удаление без файла — не падает (идемпотентно), статус тот же
    d2 = httpx.delete(f"{base}/api/auth/token", timeout=5)
    assert d2.status_code == 200, d2.text


def test_auth_token_env_priority_409(server_factory):
    """Env KINLEDGER_TOKEN задан → генерация ключа 409, файл игнорируется.

    GET отдаёт env-токен (source=env); DELETE файл не трогает (env в силе).
    """
    env_token = "env-wins-for-token-409"
    base, data_dir = server_factory(token=env_token, name="token-env")

    g = httpx.get(f"{base}/api/auth/token", headers=_bearer(env_token), timeout=5)
    assert g.status_code == 200, g.text
    assert g.json() == {"token": env_token, "source": "env", "auth_required": True}

    p = httpx.post(f"{base}/api/auth/token", headers=_bearer(env_token), timeout=5)
    assert p.status_code == 409, p.text
    assert "env KINLEDGER_TOKEN" in p.json().get("error", ""), p.text
    assert not (data_dir / "token").exists(), "env-приоритет не должен писать файл"

    d = httpx.delete(f"{base}/api/auth/token", headers=_bearer(env_token), timeout=5)
    assert d.status_code == 200, d.text
    body = d.json()
    assert body == {"token": env_token, "source": "env", "auth_required": True}, (
        "env-токен не должен умирать от удаления файла"
    )

    # сервер по-прежнему принимает только env-токен
    r = httpx.get(f"{base}/api/tree", headers=_bearer(env_token), timeout=5)
    assert r.status_code == 200, r.text


# ------------------------------------------------- network-режим: удаление ключа запрещено

def test_network_delete_token_forbidden_409(server_factory):
    """Network-режим: DELETE ключа → 409, файл сохранён, auth по-прежнему включён.

    P0-2 (23.12.2026): presence файла ключа включает auth на всех поверхностях,
    поэтому его удаление в network-режиме открывало LAN-сервер одним кликом из
    UI настроек. Инвариант: DELETE → 409 (только ротация); открытый режим через
    Web UI/REST недостижим. Ротация (POST) в сетевом режиме доступна и фиксом
    не тронута: новый токен принимает запросы, старый — уже нет.
    """
    base, data_dir = server_factory(host="0.0.0.0", name="token-net-del")
    token_file = data_dir / "token"
    token = token_file.read_text(encoding="utf-8").strip()
    assert token, "network-автоген не создал файл ключа"

    # DELETE → 409, файл НЕ удалён и значение не изменилось
    d = httpx.delete(f"{base}/api/auth/token", headers=_bearer(token), timeout=5)
    assert d.status_code == 409, d.text
    assert "ротацию" in d.json().get("error", ""), d.text
    assert token_file.exists(), "файл ключа удалён в сетевом режиме (P0-2!)"
    assert token_file.read_text(encoding="utf-8").strip() == token

    # auth по-прежнему включён: без Bearer → 401, с Bearer → 200
    r = httpx.get(f"{base}/api/tree", timeout=5)
    assert r.status_code == 401, r.text
    assert r.json() == {"detail": "auth required"}
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token), timeout=5)
    assert r.status_code == 200, r.text

    # ротация в сетевом режиме доступна: старый токен умирает, новый принимает
    p = httpx.post(f"{base}/api/auth/token", headers=_bearer(token), timeout=5)
    assert p.status_code == 200, p.text
    token2 = p.json()["token"]
    assert token2 and token2 != token
    assert token_file.read_text(encoding="utf-8").strip() == token2
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token), timeout=5)
    assert r.status_code == 401, r.text
    r = httpx.get(f"{base}/api/tree", headers=_bearer(token2), timeout=5)
    assert r.status_code == 200, r.text


# ------------------------------------------------- версия приложения в /api/meta

def test_meta_version_in_process(temp_db, monkeypatch):
    """In-process (24.12.2026): /api/meta.version == familytree.__version__ —
    ЕДИНСТВЕННЫЙ источник версии для UI (блок «О проекте»); FastAPI(version=)
    в app.py берёт ту же константу. Токен-файл указывает в несуществующий путь:
    auth_required=False детерминирован (прод-каталог не читается)."""
    from fastapi.testclient import TestClient

    from familytree import config as configmod
    from familytree.app import create_app

    monkeypatch.setattr(
        configmod, "TOKEN_FILE", temp_db.DATA_DIR / "no-such-token-file"
    )
    with TestClient(create_app()) as client:
        m = client.get("/api/meta")
        assert m.status_code == 200, m.text
        body = m.json()
        assert body["version"] == familytree.__version__
        # и это не единственное поле — остальной контракт meta не сломан
        assert body["auth_required"] is False
        assert body["token_source"] is None