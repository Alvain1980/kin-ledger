"""W3: desktop-окно pywebview в seam exe_launcher.run_desktop_window (план #1953).

Headless: реальный GUI не создаётся — модуль webview подменяется мок-модулем
(monkeypatch sys.modules), сервер/поток — фейками. Покрываются: матрица режимов
UI (_ui_mode: NO_BROWSER > FORCE_BROWSER > window), оркестрация dispatch_ui
(window → окно, browser → webbrowser без webview, server → headless-подсказка),
lifecycle run_desktop_window (закрытие окна → stop_server + join; W8: ошибка
GUI — import/create_window/start → backend жив, авто-fallback в системный
браузер, исключения нет), watchdog (смерть серверного потока → destroy окна),
параметры окна/storage_path из запиненной pywebview 6.2.1.

W9 (жизненный цикл browser-режима): P2 — KeyboardInterrupt/SystemExit внутри
окна мягко останавливают сервер и пробрасываются (раньше KI пролетал мимо
dispatch_ui и убивал поток сервера на полёте); P1 — windowed browser/fallback
получают нативный диалог выхода (иначе приложение нечем остановить), баннер
запуска mode-aware (маркер «Close this window...» дословно только в
window/server — lifecycle-контракт ci_smoke).

Импорт exe_launcher безопасен: фикстура выставляет KINLEDGER_DATA_DIR во
временный каталог ДО первого импорта и восстанавливает все env-имена afterward
(конвенция W2, tests/test_exe_launcher.py).
"""

from __future__ import annotations

import importlib
import os
import re
import sys
import tempfile
import threading
import types

import pytest

# Все env-имена, которые импорт exe_launcher может тронуть (конвенция W2).
_ENV_KEYS = (
    "KINLEDGER_DATA_DIR", "FAMILYTREE_DATA_DIR",
    "KINLEDGER_PORT", "FAMILYTREE_PORT",
    "KINLEDGER_HOST", "FAMILYTREE_HOST",
    "KINLEDGER_QUIET_SEED", "FAMILYTREE_QUIET_SEED",
    "KINLEDGER_NO_BROWSER", "KINLEDGER_FORCE_BROWSER",
)


@pytest.fixture(scope="module")
def launcher():
    """exe_launcher с изолированным data-каталогом; env восстановлен после импорта.

    yield (не return): каталог TemporaryDirectory живёт ВЕСЬ прогон модуля —
    при return блок with закрывается сразу и каталог удаляется до тестов
    (урок W4; W9-тесты баннеров читают launcher.log и падали на отсутствующем
    каталоге, пока _log молча глотал OSError записи).
    """
    with tempfile.TemporaryDirectory(prefix="kinledger_w3_") as tmp:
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
        yield mod


class _FakeServer:
    """Мини-сервер: stop_server выставляет should_exit и join'ит поток."""

    should_exit = False


class _FakeThread:
    """Мини-поток: join завершает «живой» поток (эмуляция мягкого завершения)."""

    def __init__(self, alive: bool = True) -> None:
        self._alive = alive
        self.join_calls = 0

    def is_alive(self) -> bool:
        return self._alive

    def join(self, timeout=None) -> None:
        self.join_calls += 1
        self._alive = False


def _fake_webview_module(monkeypatch, on_destroy=None, start_impl=None, create_window_impl=None):
    """Мок-модуль webview: create_window/start пишут вызовы в calls.

    start_impl — эмуляция GUI-цикла (блокировка до закрытия окна);
    create_window_impl — если задан, create_window зовёт его (W8: эмуляция
    ошибки создания окна);
    on_destroy — вызывается при window.destroy() (watchdog-тест).
    """
    calls = {"create_window": [], "start": [], "destroy": 0}
    module = types.ModuleType("webview")

    class _FakeWindow:
        def destroy(self) -> None:
            calls["destroy"] += 1
            if on_destroy is not None:
                on_destroy()

    def create_window(*args, **kwargs):
        calls["create_window"].append((args, kwargs))
        if create_window_impl is not None:
            return create_window_impl(*args, **kwargs)
        return _FakeWindow()

    def start(*args, **kwargs):
        calls["start"].append(kwargs)
        if start_impl is not None:
            start_impl()

    module.create_window = create_window
    module.start = start
    monkeypatch.setitem(sys.modules, "webview", module)
    return calls


# ---------------------------------------------------------------------------
# Матрица режимов UI
# ---------------------------------------------------------------------------


def test_ui_mode_matrix(launcher, monkeypatch):
    """NO_BROWSER > FORCE_BROWSER > window (NO_BROWSER приоритетнее)."""
    for k in ("KINLEDGER_NO_BROWSER", "KINLEDGER_FORCE_BROWSER"):
        monkeypatch.delenv(k, raising=False)
    assert launcher._ui_mode() == "window"

    monkeypatch.setenv("KINLEDGER_FORCE_BROWSER", "1")
    assert launcher._ui_mode() == "browser"

    monkeypatch.setenv("KINLEDGER_NO_BROWSER", "1")
    assert launcher._ui_mode() == "server"


# ---------------------------------------------------------------------------
# Оркестрация dispatch_ui
# ---------------------------------------------------------------------------


def test_dispatch_window_opens_window_not_browser(launcher, monkeypatch):
    """window → окно pywebview; браузер и webview.start не пересекаются с браузером."""
    calls = _fake_webview_module(monkeypatch)
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))

    ret = launcher.dispatch_ui("window", "http://x", _FakeServer(), _FakeThread())

    assert ret is True  # сервер останавливается внутри (закрытие окна)
    assert calls["create_window"] and calls["start"]
    assert opened == []  # браузер не открывался


def test_dispatch_browser_uses_browser_not_webview(launcher, monkeypatch):
    """FORCE_BROWSER → системный браузер; webview НЕ вызывался."""
    calls = _fake_webview_module(monkeypatch)
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))

    ret = launcher.dispatch_ui("browser", "http://x", _FakeServer(), _FakeThread())

    assert ret is False
    assert opened == ["http://x"]
    assert not calls["create_window"] and not calls["start"]


def test_dispatch_server_headless(launcher, monkeypatch, capsys):
    """NO_BROWSER → ни webview, ни браузер; только сервер + подсказка с URL."""
    calls = _fake_webview_module(monkeypatch)
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))

    ret = launcher.dispatch_ui("server", "http://x", _FakeServer(), _FakeThread())

    assert ret is False
    assert opened == []
    assert not calls["create_window"] and not calls["start"]
    assert "Headless mode" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Lifecycle run_desktop_window (headless, мок webview)
# ---------------------------------------------------------------------------


def test_window_close_stops_server(launcher, monkeypatch):
    """Закрытие окна (start() вернулась) → сервер остановлен, поток join'нут."""
    thread = _FakeThread(alive=True)
    server = _FakeServer()
    calls = _fake_webview_module(monkeypatch)  # start() сразу возвращается

    launcher.run_desktop_window("http://127.0.0.1:8888", server, thread)

    # Параметры окна — по спецификации W3 (pywebview 6.2.1 create_window).
    args, kwargs = calls["create_window"][0]
    assert args[0] == launcher.WINDOW_TITLE
    assert args[1] == "http://127.0.0.1:8888"
    assert kwargs["width"] == launcher.WINDOW_WIDTH == 1280
    assert kwargs["height"] == launcher.WINDOW_HEIGHT == 850
    assert kwargs["min_size"] == launcher.WINDOW_MIN_SIZE == (900, 600)

    # Storage: private_mode=False + storage_path ВНУТРИ DATA_DIR (персистентные
    # cookies/localStorage переживают рестарт).
    start_kwargs = calls["start"][0]
    assert start_kwargs["private_mode"] is False
    storage = start_kwargs["storage_path"]
    assert storage == os.path.join(launcher.DATA_DIR, launcher.STORAGE_DIR_NAME)
    assert os.path.dirname(storage) == launcher.DATA_DIR

    # Сервер остановлен, поток завершён (stop_server в finally).
    assert server.should_exit is True
    assert not thread.is_alive()
    assert thread.join_calls >= 1


# ---------------------------------------------------------------------------
# W8: ошибка GUI → backend жив + автоматический browser fallback
# ---------------------------------------------------------------------------


def _assert_backend_alive(server, thread):
    """Общие asserts W8: сервер не остановлен, поток жив."""
    assert server.should_exit is False
    assert thread.is_alive()


def test_window_start_error_falls_back_to_browser(launcher, monkeypatch):
    """W8: ошибка GUI-цикла (start бросает) → исключения НЕТ (контракт «проброс
    RuntimeError» устарел), backend жив, браузер открыт, возврат False."""

    def boom():
        raise RuntimeError("window crashed")

    thread = _FakeThread(alive=True)
    server = _FakeServer()
    _fake_webview_module(monkeypatch, start_impl=boom)
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)

    ret = launcher.run_desktop_window("http://x", server, thread)

    assert ret is False  # сервер не остановлен UI-путём → main() ждёт поток
    assert opened == ["http://x"]  # fallback открыл системный браузер
    _assert_backend_alive(server, thread)


def test_window_import_error_falls_back_to_browser(launcher, monkeypatch):
    """W8: ошибка ИМПОРТА webview (None в sys.modules → ImportError) — раньше
    уходила в main_guarded как FATAL; теперь fallback, backend жив, False."""
    monkeypatch.setitem(sys.modules, "webview", None)  # import webview → ImportError
    thread = _FakeThread(alive=True)
    server = _FakeServer()
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)

    ret = launcher.run_desktop_window("http://x", server, thread)

    assert ret is False
    assert opened == ["http://x"]
    _assert_backend_alive(server, thread)


def test_window_create_error_falls_back_to_browser(launcher, monkeypatch):
    """W8: create_window() бросает → fallback, backend жив, False."""

    def boom_create(*args, **kwargs):
        raise RuntimeError("create_window failed")

    thread = _FakeThread(alive=True)
    server = _FakeServer()
    _fake_webview_module(monkeypatch, create_window_impl=boom_create)
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)

    ret = launcher.run_desktop_window("http://x", server, thread)

    assert ret is False
    assert opened == ["http://x"]
    _assert_backend_alive(server, thread)


def test_dispatch_window_fallback_returns_false(launcher, monkeypatch):
    """W8: dispatch_ui("window") при сработавшем fallback → False (сервер не
    остановлен UI-путём — main() ждёт поток, browser-семантика)."""

    def boom():
        raise RuntimeError("window crashed")

    _fake_webview_module(monkeypatch, start_impl=boom)
    opened: list[str] = []
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: opened.append(url))
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)

    ret = launcher.dispatch_ui("window", "http://x", _FakeServer(), _FakeThread())

    assert ret is False
    assert opened == ["http://x"]


def test_window_error_fallback_failure_propagates(launcher, monkeypatch):
    """W8: GUI упал И сам fallback бросил → исключение ПРОБРАСЫВАЕТСЯ
    (main_guarded → FATAL), а не глотается."""

    def boom():
        raise RuntimeError("window crashed")

    def boom_open(url):
        raise OSError("no browser available")

    _fake_webview_module(monkeypatch, start_impl=boom)
    monkeypatch.setattr(launcher.webbrowser, "open", boom_open)
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)

    with pytest.raises(OSError):
        launcher.run_desktop_window("http://x", _FakeServer(), _FakeThread())


def test_watchdog_destroys_window_when_server_dies(launcher, monkeypatch):
    """Смерть серверного потока при открытом окне → окно уничтожено, сервер остановлен."""
    thread = _FakeThread(alive=False)  # серверный поток уже мёртв
    server = _FakeServer()
    destroyed = threading.Event()
    # Мок start() блокируется до destroy окна (эмуляция GUI-цикла).
    _fake_webview_module(
        monkeypatch,
        on_destroy=destroyed.set,
        start_impl=lambda: destroyed.wait(5),
    )

    launcher.run_desktop_window("http://x", server, thread)

    assert destroyed.is_set()  # watchdog вызвал window.destroy()
    assert server.should_exit is True
    assert not thread.is_alive()


# ---------------------------------------------------------------------------
# W9/P2: Ctrl+C / SystemExit внутри окна — сервер мягко остановлен,
# исключение проброшено (старый контракт: KI пролетал мимо dispatch_ui)
# ---------------------------------------------------------------------------


def test_window_keyboard_interrupt_stops_server_and_propagates(launcher, monkeypatch):
    """W9/P2: Ctrl+C во время webview.start (start бросает KeyboardInterrupt) —
    исключение ПРОБРАСЫВАЕТСЯ (graceful W2, main_guarded → exit 0), но сервер
    сначала мягко остановлен (should_exit + join). Раньше KI пролетал мимо
    вызова dispatch_ui в main() (тот вне его try/except KeyboardInterrupt) и
    серверный поток обрывался на полёте без should_exit."""

    def boom():
        raise KeyboardInterrupt()

    thread = _FakeThread(alive=True)
    server = _FakeServer()
    _fake_webview_module(monkeypatch, start_impl=boom)

    with pytest.raises(KeyboardInterrupt):
        launcher.run_desktop_window("http://x", server, thread)

    assert server.should_exit is True  # graceful-остановка, а не смерть потока
    assert not thread.is_alive()
    assert thread.join_calls >= 1


def test_window_system_exit_stops_server_and_preserves_code(launcher, monkeypatch):
    """W9/P2: SystemExit(3) из start — код СОХРАНЁН (main_guarded:
    except SystemExit: raise), сервер мягко остановлен."""

    def boom():
        raise SystemExit(3)

    thread = _FakeThread(alive=True)
    server = _FakeServer()
    _fake_webview_module(monkeypatch, start_impl=boom)

    with pytest.raises(SystemExit) as excinfo:
        launcher.run_desktop_window("http://x", server, thread)

    assert excinfo.value.code == 3  # код проброшен, не подменён
    assert server.should_exit is True
    assert not thread.is_alive()


# ---------------------------------------------------------------------------
# W9/P1: windowed browser/fallback — нативный диалог выхода;
# mode-aware баннер (маркер «Close this window...» — контракт ci_smoke)
# ---------------------------------------------------------------------------


def _read_launcher_log(launcher) -> str:
    with open(launcher.LOG_PATH, "r", encoding="utf-8") as fh:
        return fh.read()


def _fresh_launcher_log(launcher) -> None:
    """Обнулить лог launcher'а перед тестом: лог общий на модуль (append) —
    проверки баннеров должны видеть только записи текущего теста. Режим "a":
    файл может ещё не существовать (DATA_DIR создан фикстурой, лог — первым
    write'ом _log); "a" создаёт его при необходимости и обрезает старое."""
    with open(launcher.LOG_PATH, "a", encoding="utf-8") as fh:
        fh.truncate(0)


class _CtrlCThread(_FakeThread):
    """Поток, чей join бросает KeyboardInterrupt при ПЕРВОМ вызове (эмуляция
    Ctrl+C в цикле ожидания main()); последующие join'ы — как у _FakeThread."""

    def __init__(self) -> None:
        super().__init__(alive=True)
        self._first_join = True

    def join(self, timeout=None):
        if self._first_join:
            self._first_join = False
            raise KeyboardInterrupt()
        super().join(timeout=timeout)


def _mock_main_stages(launcher, monkeypatch, dispatch_ret=None, thread=None):
    """Моки тяжёлых этапов main() до dispatch_ui (паттерн W5); возвращает
    (server, thread). dispatch_ret=None — dispatch_ui остаётся НАСТОЯЩИМ;
    иначе мокается на возврат dispatch_ret. thread по умолчанию — _CtrlCThread
    (тесты, доходящие до цикла ожидания); для диалогового пути — _FakeThread."""
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: True)
    monkeypatch.setattr(launcher, "_port_is_open", lambda host, port: False)
    if thread is None:
        thread = _CtrlCThread()
    server = _FakeServer()
    monkeypatch.setattr(launcher, "start_server", lambda app, host, port: (server, thread))
    monkeypatch.setattr(launcher, "wait_until_http_ready", lambda host, port, th: True)
    if dispatch_ret is not None:
        monkeypatch.setattr(launcher, "dispatch_ui", lambda mode, url, s, t: dispatch_ret)
    # show_fatal_error — в список, НЕ к реальному MessageBox: тесты не должны
    # показывать нативные диалоги ни при каком пути (в т.ч. на старом коде).
    fatal: list = []
    monkeypatch.setattr(launcher, "show_fatal_error", lambda msg: fatal.append(msg))
    return server, thread, fatal


def test_main_windowed_browser_exit_dialog(launcher, monkeypatch):
    """W9/P1: windowed (stdout=None) + browser-режим (FORCE_BROWSER) — после
    False от dispatch_ui показан нативный диалог выхода: OK → stop_server →
    main вернулся (НЕ завис). Без диалога приложение нечем остановить: нет
    консоли (Ctrl+C невозможен), окна нет, вкладку закрыть — сервер жив,
    перезапуск блокирует мьютекс."""
    _fresh_launcher_log(launcher)
    monkeypatch.setenv("KINLEDGER_FORCE_BROWSER", "1")
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    monkeypatch.setattr(sys, "stdout", None)
    events: list = []
    monkeypatch.setattr(
        launcher.webbrowser, "open", lambda url: events.append("browser")
    )
    boxes: list = []
    monkeypatch.setattr(
        launcher,
        "_message_box_info",
        lambda msg: (events.append("dialog"), boxes.append(msg)),
    )
    server, thread, _ = _mock_main_stages(launcher, monkeypatch, thread=_FakeThread())

    launcher.main()  # должен ВЕРНУТЬСЯ (диалоговый путь), не зависать

    assert events == ["browser", "dialog"]  # диалог ПОСЛЕ открытия браузера
    assert len(boxes) == 1
    assert "Click OK to stop the server and exit" in boxes[0]
    assert server.should_exit is True  # диалог мягко остановил сервер
    assert not thread.is_alive()


def test_main_windowed_fallback_exit_dialog(launcher, monkeypatch):
    """W9/P1: windowed + window-режим, GUI сломан (W8 fallback) — диалог
    показан ПОСЛЕ fallback; в логе корректирующая строка (начальный window-
    баннер «Close this window...» больше не соответствует действительности)."""
    _fresh_launcher_log(launcher)
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    monkeypatch.delenv("KINLEDGER_FORCE_BROWSER", raising=False)
    monkeypatch.setattr(sys, "stdout", None)

    def boom():
        raise RuntimeError("window crashed")

    _fake_webview_module(monkeypatch, start_impl=boom)
    events: list = []
    monkeypatch.setattr(
        launcher.webbrowser, "open", lambda url: events.append("browser")
    )
    boxes: list = []
    monkeypatch.setattr(
        launcher,
        "_message_box_info",
        lambda msg: (events.append("dialog"), boxes.append(msg)),
    )
    server, thread, _ = _mock_main_stages(launcher, monkeypatch, thread=_FakeThread())

    launcher.main()  # dispatch реальный: window → fallback → False → диалог

    assert events == ["browser", "dialog"]  # диалог после fallback
    assert len(boxes) == 1
    log_text = _read_launcher_log(launcher)
    # Корректирующая строка: приложение теперь в браузере.
    assert "Browser mode: the app runs in your system browser" in log_text
    assert server.should_exit is True
    assert not thread.is_alive()


def test_main_windowed_server_no_dialog(launcher, monkeypatch):
    """W9/P1 KRITIЧНО: windowed + server-режим (NO_BROWSER — именно так
    работает CI-смоук) — диалог НЕ показан (блокирующий MessageBox подвесил
    бы смоук); цикл ожидания прежний: Ctrl+C → graceful-остановка."""
    _fresh_launcher_log(launcher)
    monkeypatch.setenv("KINLEDGER_NO_BROWSER", "1")
    monkeypatch.delenv("KINLEDGER_FORCE_BROWSER", raising=False)
    monkeypatch.setattr(sys, "stdout", None)
    dialogs: list = []
    monkeypatch.setattr(
        launcher, "show_browser_exit_dialog", lambda s, t: dialogs.append(True)
    )
    server, thread, fatal = _mock_main_stages(launcher, monkeypatch)

    launcher.main()  # цикл ожидания: CtrlCThread.join → KI → graceful

    assert dialogs == []  # CRITICAL: в server-режиме диалога нет
    assert fatal == []
    assert server.should_exit is True  # Ctrl+C → мягкая остановка
    assert not thread.is_alive()
    assert "Headless mode" in _read_launcher_log(launcher)


def test_main_console_browser_no_dialog(launcher, monkeypatch):
    """W9/P1: консоль (stdout есть) + browser-режим — диалога нет (Ctrl+C
    работает); цикл ожидания не тронут: KI из join → graceful-остановка."""
    _fresh_launcher_log(launcher)
    monkeypatch.setenv("KINLEDGER_FORCE_BROWSER", "1")
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    assert sys.stdout is not None  # pytest-перехват: консольный режим
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: None)
    dialogs: list = []
    monkeypatch.setattr(
        launcher, "show_browser_exit_dialog", lambda s, t: dialogs.append(True)
    )
    server, thread, _ = _mock_main_stages(launcher, monkeypatch)

    launcher.main()

    assert dialogs == []
    assert server.should_exit is True
    assert not thread.is_alive()


def test_main_banner_browser_mode_no_window_marker(launcher, monkeypatch):
    """W9/P1: баннер browser-режима — «Close this window...» ОТСУТСТВУЕТ
    (окна нет — строка врала бы), есть честный текст про браузер."""
    _fresh_launcher_log(launcher)
    monkeypatch.setenv("KINLEDGER_FORCE_BROWSER", "1")
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(launcher.webbrowser, "open", lambda url: None)
    monkeypatch.setattr(launcher, "_message_box_info", lambda msg: None)
    _mock_main_stages(launcher, monkeypatch, thread=_FakeThread())

    launcher.main()

    log_text = _read_launcher_log(launcher)
    assert "Close this window to stop the server." not in log_text
    assert "running in your system browser" in log_text


def test_main_banner_window_mode_marker_verbatim(launcher, monkeypatch):
    """W9/P1: баннер window-режима — маркер ДОСЛОВНО (контракт ci_smoke)."""
    _fresh_launcher_log(launcher)
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    monkeypatch.delenv("KINLEDGER_FORCE_BROWSER", raising=False)
    _fake_webview_module(monkeypatch)  # start() сразу вернулся → штатный путь
    server, thread, _ = _mock_main_stages(
        launcher, monkeypatch, thread=_FakeThread()
    )

    launcher.main()  # окно закрылось штатно → dispatch True → return

    log_text = _read_launcher_log(launcher)
    assert "[Kin Ledger] Close this window to stop the server." in log_text
    assert server.should_exit is True  # штатный оконный путь остановил сервер


def test_main_banner_server_mode_marker_verbatim(launcher, monkeypatch):
    """W9/P1: баннер server-режима (NO_BROWSER) — маркер ДОСЛОВНО: именно в
    этом режиме работает ci_smoke, он ждёт строку в launcher.log (жёсткий
    контракт; test_ci_smoke.py хардкодит равенство)."""
    _fresh_launcher_log(launcher)
    monkeypatch.setenv("KINLEDGER_NO_BROWSER", "1")
    monkeypatch.delenv("KINLEDGER_FORCE_BROWSER", raising=False)
    monkeypatch.setattr(sys, "stdout", None)
    dialogs: list = []
    monkeypatch.setattr(
        launcher, "show_browser_exit_dialog", lambda s, t: dialogs.append(True)
    )
    _mock_main_stages(launcher, monkeypatch)

    launcher.main()

    log_text = _read_launcher_log(launcher)
    assert "[Kin Ledger] Close this window to stop the server." in log_text
    assert dialogs == []  # server-режим: диалог не показан


# ---------------------------------------------------------------------------
# EXE-смоук 0.2.1: js_api-мост не должен публиковать окно pywebview
# ---------------------------------------------------------------------------


def test_desktop_window_attached_privately(launcher, monkeypatch):
    """Окно прикрепляется к js_api как `_window` (leading '_'), НЕ публично.

    pywebview 6.2.1 util.get_functions рекурсивно обходит все публичные
    не-callable атрибуты js_api с __module__ — публичный `window` (0.2.1)
    уводил обход в Window → WebView2 COM (AccessibilityObject...) до
    RecursionError и лавины error-лога на каждый запуск EXE (EXE-смоук
    0.2.1, 24.12.2026). get_functions пропускает имена с leading '_' —
    окно остаётся видимым только коду ланчера (create_file_dialog)."""
    calls = _fake_webview_module(monkeypatch)

    launcher.run_desktop_window("http://x", _FakeServer(), _FakeThread())

    _args, kwargs = calls["create_window"][0]
    api = kwargs["js_api"]
    assert api._window is not None  # окно прикреплено — диалоги работают
    for name in dir(api):
        if name.startswith('_'):
            continue
        attr = getattr(api, name)
        assert callable(attr) or not hasattr(attr, '__module__'), (
            f"публичный не-callable атрибут js_api {name!r}: pywebview "
            "get_functions уйдёт в рекурсию по нему (EXE-смоук 0.2.1)"
        )


# ---------------------------------------------------------------------------
# file_types нативных диалогов: строки 'desc (*.ext)', НЕ кортежи
# (баг владельца 0.2.2: create_file_dialog падал на tuple)
# ---------------------------------------------------------------------------


def _fake_webview_dialog_module(monkeypatch, picked=None):
    """Мок-модуль webview: create_window сохраняет js_api; окно пишет каждый
    create_file_dialog (dialog_type, kwargs) в captured["window_calls"].

    picked — значение, возвращаемое create_file_dialog (None = пользователь
    отменил диалог). Диалоги экспорта/импорта зовут create_file_dialog на
    ОБЪЕКТЕ окна (api._window), поэтому запись ведётся на фейковом окне.
    """
    captured: dict = {"js_api": None, "window_calls": []}
    module = types.ModuleType("webview")
    module.OPEN_DIALOG = 3
    module.SAVE_DIALOG = 4
    module.FOLDER_DIALOG = 5

    class _FakeWin:
        def create_file_dialog(self, dialog_type, **kwargs):
            captured["window_calls"].append((dialog_type, kwargs))
            return picked

        def destroy(self) -> None:
            pass

    def create_window(*args, **kwargs):
        captured["js_api"] = kwargs.get("js_api")
        return _FakeWin()

    module.create_window = create_window
    module.start = lambda *args, **kwargs: None
    monkeypatch.setitem(sys.modules, "webview", module)
    return captured


def test_dialog_file_types_are_parseable_strings(launcher, monkeypatch):
    """file_types нативных диалогов — список СТРОК формата 'desc (*.ext)'.

    pywebview 6.2.1 create_file_dialog парсит каждый элемент file_types
    через webview.util.parse_file_type (regex по СТРОКЕ); КОРТЕЖ
    ('Kin Ledger backup', '*.kinbackup') ронял диалог с
    TypeError: expected string or bytes-like object, got 'tuple' — баг
    владельца 0.2.2 (красный тост на кнопке «Экспорт» EXE). Тест реплицирует
    regex parse_file_type БЕЗ импорта pywebview (на dev-машине его нет,
    #2224); на старом коде (кортежи) тест падал бы.
    """
    captured = _fake_webview_dialog_module(monkeypatch, picked="C:\\out\\x.kinbackup")

    launcher.run_desktop_window("http://x", _FakeServer(), _FakeThread())
    api = captured["js_api"]
    assert api is not None

    # Диалоги, которые передают file_types: SAVE (экспорт) и OPEN (выбор
    # архива). FOLDER file_types не использует. Результат методов не важен —
    # важен захваченный kwargs диалога.
    api.backup_export()
    api.backup_pick_archive()

    assert captured["window_calls"], "диалоги не вызывались"
    parse_re = re.compile(r"^([\w ]+)\((\*\.[A-Za-z0-9]+)\)$")
    for _dialog_type, kwargs in captured["window_calls"]:
        file_types = kwargs.get("file_types")
        if file_types is None:
            continue
        assert isinstance(file_types, list), (
            f"file_types должен быть списком, получен {type(file_types).__name__}"
        )
        for ft in file_types:
            assert isinstance(ft, str), (
                f"элемент file_types {ft!r} не строка: pywebview 6.2.1 "
                "parse_file_type делает re.search по элементу — tuple роняет "
                "create_file_dialog (TypeError, баг 0.2.2)"
            )
            assert parse_re.match(ft), (
                f"элемент file_types {ft!r} не соответствует формату "
                "'description (*.ext)' — parse_file_type вернёт None"
            )
