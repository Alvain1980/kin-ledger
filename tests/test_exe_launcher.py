"""W2: декомпозиция exe_launcher.main() на именованные этапы (подготовка к W3 desktop-окну).

Поведение не меняется: сервер + браузер. Тесты проверяют каждый этап изолированно:
start_server/wait_until_http_ready/stop_server — на dummy ASGI-аппе (без реальной
БД/сида), browser-fallback и show_fatal_error — через monkeypatch.

Импорт exe_launcher безопасен: фикстура выставляет KINLEDGER_DATA_DIR во
временный каталог ДО первого импорта (модуль создаёт data-каталог и
KinLedger.ini при импорте) и восстанавливает все env-имена, затронутые
импортом, afterward (KINLEDGER_PORT/HOST/QUIET_SEED не должны протечь в
subprocess-тесты других файлов).
"""

from __future__ import annotations

import importlib
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.request

import pytest

# Все env-имена, которые импорт exe_launcher может тронуть (DATA_DIR + ini → env
# + QUIET_SEED; новые + legacy-алиасы — конвенция T7).
_ENV_KEYS = (
    "KINLEDGER_DATA_DIR", "FAMILYTREE_DATA_DIR",
    "KINLEDGER_PORT", "FAMILYTREE_PORT",
    "KINLEDGER_HOST", "FAMILYTREE_HOST",
    "KINLEDGER_QUIET_SEED", "FAMILYTREE_QUIET_SEED",
)


def _free_port() -> int:
    """Свободный TCP-порт (0 → ядро назначает свободный)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _meta_app(scope, receive, send):
    """Минимальный ASGI-апп: 200 JSON на /api/meta, 404 остальное (без БД/сида).

    uvicorn сам обрабатывает lifespan-scope (LifespanOn), апп его не видит —
    dummy-апп безопасен для start_server.
    """
    if scope["type"] == "http" and scope["path"] == "/api/meta":
        body = b'{"network_mode": false, "auth_required": false}'
        await send({
            "type": "http.response.start",
            "status": 200,
            "headers": [(b"content-type", b"application/json")],
        })
        await send({"type": "http.response.body", "body": body})
    else:
        await send({"type": "http.response.start", "status": 404, "headers": []})
        await send({"type": "http.response.body", "body": b""})


@pytest.fixture(scope="module")
def launcher():
    """exe_launcher с изолированным data-каталогом; env восстановлен после импорта."""
    with tempfile.TemporaryDirectory(prefix="kinledger_w2_") as tmp:
        saved = {k: os.environ.get(k) for k in _ENV_KEYS}
        os.environ["KINLEDGER_DATA_DIR"] = tmp
        try:
            if "exe_launcher" in sys.modules:
                mod = importlib.reload(sys.modules["exe_launcher"])
            else:
                mod = importlib.import_module("exe_launcher")
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return mod


# ---------------------------------------------------------------------------
# Этапы сервера: start_server → wait_until_http_ready → stop_server
# ---------------------------------------------------------------------------


def test_start_server_wait_ready_stop(launcher):
    """Полный round-trip этапов: старт → HTTP-готовность → /api/meta 200 → стоп."""
    port = _free_port()
    server, thread = launcher.start_server(_meta_app, "127.0.0.1", port)
    try:
        assert launcher.wait_until_http_ready("127.0.0.1", port, thread) is True
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=5) as r:
            assert r.status == 200
            assert b"network_mode" in r.read()
    finally:
        assert launcher.stop_server(server, thread, timeout=10) is True
    for _ in range(20):  # grace: порт освобождается асинхронно
        if not launcher._port_is_open("127.0.0.1", port):
            break
        time.sleep(0.1)
    assert not launcher._port_is_open("127.0.0.1", port)


def test_wait_http_ready_non_http_listener(launcher, monkeypatch):
    """TCP открыт, но HTTP-ответа нет (чужой слушатель): готовности НЕТ.

    HTTP-проба отличает Kin Ledger от «открывшего порт» — внутреннее
    улучшение W2 над чисто-TCP поллингом.
    """
    monkeypatch.setattr(launcher, "READY_TIMEOUT", 1.5)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    port = srv.getsockname()[1]
    sleeper = threading.Thread(target=lambda: time.sleep(30), daemon=True)
    sleeper.start()
    try:
        assert launcher.wait_until_http_ready("127.0.0.1", port, sleeper) is False
    finally:
        srv.close()


def test_wait_http_ready_thread_death(launcher):
    """Серверный поток умер — старт провалился (отказ без ожидания таймаута)."""
    dead = threading.Thread(target=lambda: None)
    dead.start()
    dead.join()
    assert launcher.wait_until_http_ready("127.0.0.1", _free_port(), dead) is False


# ---------------------------------------------------------------------------
# Браузерный fallback и seam W3
# ---------------------------------------------------------------------------


def test_run_browser_fallback_respects_no_browser(launcher, monkeypatch, capsys):
    """KINLEDGER_NO_BROWSER=1 — браузер не открываем, печатаем подсказку."""
    monkeypatch.setenv("KINLEDGER_NO_BROWSER", "1")
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    launcher.run_browser_fallback("http://127.0.0.1:8888")
    assert opened == []
    assert "KINLEDGER_NO_BROWSER" in capsys.readouterr().out


def test_run_browser_fallback_opens_browser(launcher, monkeypatch):
    """Без флага — webbrowser.open с URL (текущее поведение)."""
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    launcher.run_browser_fallback("http://127.0.0.1:8888")
    assert opened == ["http://127.0.0.1:8888"]


def test_run_desktop_window_seam(launcher, monkeypatch):
    """Seam W3 реализован: run_desktop_window создаёт окно pywebview (мок webview),
    браузерный fallback НЕ вызывается; сервер останавливается при закрытии окна.
    (Заглушка W2 «делегирование browser-fallback» заменена по плану #1953.)"""
    import types

    calls: list[str] = []
    monkeypatch.setattr(launcher, "run_browser_fallback", lambda url: calls.append(url))

    module = types.ModuleType("webview")
    module.create_window = lambda *a, **k: type("W", (), {"destroy": lambda self: None})()
    module.start = lambda *a, **k: None
    monkeypatch.setitem(sys.modules, "webview", module)

    server = type("S", (), {"should_exit": False})()

    class T:
        def __init__(self):
            self._alive = True

        def is_alive(self):
            return self._alive

        def join(self, timeout=None):
            self._alive = False

    thread = T()
    launcher.run_desktop_window("http://127.0.0.1:4321", server, thread)

    assert calls == []  # браузер не открывался
    assert server.should_exit is True  # сервер остановлен после закрытия окна


# ---------------------------------------------------------------------------
# Фатальные ошибки запуска
# ---------------------------------------------------------------------------


def test_show_fatal_error_prints_and_pauses(launcher, monkeypatch, capsys):
    """Фатальная ошибка: сообщение в консоль + пауза (MessageBox — W4)."""
    paused: list[bool] = []
    monkeypatch.setattr(launcher, "_pause_if_console", lambda: paused.append(True))
    launcher.show_fatal_error("[Kin Ledger] boom")
    assert "[Kin Ledger] boom" in capsys.readouterr().out
    assert paused == [True]


def test_port_busy_message(launcher):
    """Сообщение о занятом порту упоминает порт и путь к ini."""
    msg = launcher._port_busy_message()
    assert str(launcher.PORT) in msg
    assert launcher.INI_PATH in msg
