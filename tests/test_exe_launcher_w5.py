"""W5: single instance через именованный мьютекс (план #1953).

Headless-проверки (реальный GUI — отдельная волна qa-tester): _acquire_single_instance
захватывает сессионный мьютекс Local\\... по Windows-идиому (CreateMutexW НЕ падает
на существующем мьютексе — признак «уже запущено» это GetLastError() == 183,
ERROR_ALREADY_EXISTS); заблокированная копия идёт дружелюбным путём — сообщение
«already running» (НЕ «unexpected error»), exit 0, сервер не стартует; не-Windows
(нет windll) — проверку пропускаем, работаем дальше. Реальный мьютекс проверяется
ОДИН раз на модуль: хэндл process-wide и держится весь прогон (ловушка протечки
состояния из пункта 6 задачи W5 — остальные кейсы monkeypatch'ят
_acquire_single_instance, существующие тесты main()/main_guarded() не трогаем:
w4 monkeypatch'ит main целиком).

Изоляция (урок W1-инцидента #2006): фикстура выставляет KINLEDGER_DATA_DIR во
временный каталог ДО импорта exe_launcher и восстанавливает env afterward —
прод-каталог %APPDATA%\\KinLedger не трогаем.
"""

from __future__ import annotations

import ctypes
import importlib
import os
import sys
import uuid

import pytest

# Env-имена, которые импорт exe_launcher может тронуть (DATA_DIR + ini → env +
# QUIET_SEED; новые + legacy-алиасы — конвенция T7/W4).
_ENV_KEYS = (
    "KINLEDGER_DATA_DIR", "FAMILYTREE_DATA_DIR",
    "KINLEDGER_PORT", "FAMILYTREE_PORT",
    "KINLEDGER_HOST", "FAMILYTREE_HOST",
    "KINLEDGER_QUIET_SEED", "FAMILYTREE_QUIET_SEED",
)


@pytest.fixture(scope="module")
def launcher():
    """exe_launcher с изолированным data-каталогом; env восстановлен после импорта.

    yield (не return): каталог TemporaryDirectory живёт ВЕСЬ прогон модуля —
    при return блок with закрывается сразу и каталог удаляется до тестов (урок W4).
    """
    import tempfile

    with tempfile.TemporaryDirectory(prefix="kinledger_w5_") as tmp:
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


def _read_log(launcher) -> str:
    with open(launcher.LOG_PATH, "r", encoding="utf-8") as fh:
        return fh.read()


class _FakeFunc:
    """Вызываемый объект с настраиваемыми restype/argtypes (как _FuncPtr ctypes):
    _acquire_single_instance выставляет сигнатуры до вызова."""

    def __init__(self, fn):
        self._fn = fn

    def __call__(self, *args):
        return self._fn(*args)


def _install_fake_kernel32(launcher, monkeypatch, last_error: int, handle):
    """Подставить fake windll.kernel32 с заданным кодом последней ошибки.

    Возвращает список вызовов (идиом кодера: SetLastError(0) → CreateMutexW →
    GetLastError; на 183 — CloseHandle чужого хэндла).
    """
    events: list = []
    state = {"err": 0}

    def set_last_error(code):
        events.append(("SetLastError", code))
        state["err"] = code

    def create_mutex(attrs, initial_owner, name):
        events.append(("CreateMutexW", (attrs, initial_owner, name)))
        state["err"] = last_error
        return handle

    def get_last_error():
        return state["err"]

    def close_handle(h):
        events.append(("CloseHandle", h))

    kernel32 = type("Kernel32Fake", (), {})()
    kernel32.SetLastError = _FakeFunc(set_last_error)
    kernel32.CreateMutexW = _FakeFunc(create_mutex)
    kernel32.GetLastError = _FakeFunc(get_last_error)
    kernel32.CloseHandle = _FakeFunc(close_handle)

    class FakeWindll:
        pass

    FakeWindll.kernel32 = kernel32
    monkeypatch.setattr(launcher.ctypes, "windll", FakeWindll, raising=False)
    return events


# ---------------------------------------------------------------------------
# _acquire_single_instance: идиом CreateMutexW + ERROR_ALREADY_EXISTS (183)
# ---------------------------------------------------------------------------


def test_acquire_idiom_error_183_means_already_running(launcher, monkeypatch):
    """Идиом: CreateMutexW НЕ падает на существующем мьютексе — «уже запущено»
    определяется по GetLastError() == 183; чужой хэндл закрывается."""
    monkeypatch.setattr(launcher, "_single_instance_handle", None)
    events = _install_fake_kernel32(launcher, monkeypatch, last_error=183, handle=0x1234)
    assert launcher._acquire_single_instance() is False
    creates = [e for e in events if e[0] == "CreateMutexW"]
    assert len(creates) == 1
    assert creates[0][1][2] == launcher.SINGLE_INSTANCE_MUTEX
    # Сессионный мьютекс Local\... (Global\ требует привилегий — не используем).
    assert launcher.SINGLE_INSTANCE_MUTEX.startswith("Local\\")
    # Заблокированный путь: чужой хэндл закрыт (не держим мьютекс живым),
    # глобал хэндла не тронут.
    assert ("CloseHandle", 0x1234) in events
    assert launcher._single_instance_handle is None


def test_acquire_success_keeps_handle(launcher, monkeypatch):
    """Успех (код не 183): хэндл держится весь срок жизни процесса, НЕ закрывается."""
    monkeypatch.setattr(launcher, "_single_instance_handle", None)
    events = _install_fake_kernel32(launcher, monkeypatch, last_error=0, handle=0xBEEF)
    assert launcher._acquire_single_instance() is True
    assert launcher._single_instance_handle == 0xBEEF
    assert not any(e[0] == "CloseHandle" for e in events)


def test_acquire_survives_create_failure(launcher, monkeypatch, capsys):
    """CreateMutexW провалился по иной причине (не 183): launcher НЕ блокируем —
    защита недоступна (WARN в лог), работаем дальше."""
    monkeypatch.setattr(launcher, "_single_instance_handle", None)
    _install_fake_kernel32(launcher, monkeypatch, last_error=5, handle=0)  # 5 = ERROR_ACCESS_DENIED
    assert launcher._acquire_single_instance() is True
    assert launcher._single_instance_handle is None
    assert "WARN" in capsys.readouterr().out
    assert "WARN" in _read_log(launcher)


def test_acquire_guard_non_windows(launcher, monkeypatch, capsys):
    """windll отсутствует (не-Windows): проверку пропускаем — заметка в лог,
    True, краха нет."""
    monkeypatch.setattr(launcher.ctypes, "windll", None, raising=False)
    assert launcher._acquire_single_instance() is True
    assert "single-instance check skipped" in capsys.readouterr().out
    assert "single-instance check skipped" in _read_log(launcher)


@pytest.mark.skipif(
    not hasattr(ctypes, "windll"),
    reason="реальный мьютекс требует Windows (ctypes.windll)",
)
def test_real_mutex_acquire_then_blocked(launcher, monkeypatch):
    """Реальный мьютекс: первый захват True (хэндл держится, НЕ освобождён),
    второй в том же процессе — ERROR_ALREADY_EXISTS → False.

    Хэндл process-wide и держится весь прогон — поэтому кейс единственный
    (ловушка протечки состояния, пункт 6 задачи W5).

    Имя мьютекса — УНИКАЛЬНОЕ (pid + uuid), НЕ production-имя: иначе при живом
    приложении в той же сессии тест падал бы на первом ассерте, а до конца
    прогона держал бы production-мьютекс (настоящий Kin Ledger в сессии
    блокировался бы). DATA_DIR здесь не изолирует: мьютекс process/session-wide.
    """
    monkeypatch.setattr(
        launcher,
        "SINGLE_INSTANCE_MUTEX",
        f"Local\\KinLedger.Test.{os.getpid()}.{uuid.uuid4().hex[:8]}",
    )
    assert launcher._acquire_single_instance() is True
    # Хэндл не освобождён во время работы: ОС освободит его при смерти процесса.
    assert launcher._single_instance_handle
    # Мьютекс всё ещё удержан: второй захват блокирован (183).
    assert launcher._acquire_single_instance() is False


# ---------------------------------------------------------------------------
# show_already_running: дружелюбный путь (НЕ фатальный) — три режима
# ---------------------------------------------------------------------------


def test_already_running_server_mode_log_only(launcher, monkeypatch, capsys):
    """server-режим (KINLEDGER_NO_BROWSER): только лог — ни диалога, ни паузы."""
    monkeypatch.setenv("KINLEDGER_NO_BROWSER", "1")
    boxes: list = []
    paused: list = []
    monkeypatch.setattr(launcher, "_message_box_info", lambda msg: boxes.append(msg))
    monkeypatch.setattr(launcher, "_pause_if_console", lambda: paused.append(True))
    launcher.show_already_running()
    assert "already running" in capsys.readouterr().out
    assert "already running" in _read_log(launcher)
    assert boxes == []
    assert paused == []


def test_already_running_windowed_info_box(launcher, monkeypatch):
    """windowed-режим (stdout=None): информационный MessageBox (не иконка ошибки)."""
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    boxes: list = []
    paused: list = []
    monkeypatch.setattr(launcher, "_message_box_info", lambda msg: boxes.append(msg))
    monkeypatch.setattr(launcher, "_pause_if_console", lambda: paused.append(True))
    monkeypatch.setattr(sys, "stdout", None)
    launcher.show_already_running()
    assert len(boxes) == 1 and "already running" in boxes[0]
    assert paused == [True]  # в windowed stdin=None — пауза no-op, но зовётся


def test_already_running_console_message_and_pause(launcher, monkeypatch, capsys):
    """Консольный режим: сообщение + пауза, диалог не показываем."""
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    boxes: list = []
    paused: list = []
    monkeypatch.setattr(launcher, "_message_box_info", lambda msg: boxes.append(msg))
    monkeypatch.setattr(launcher, "_pause_if_console", lambda: paused.append(True))
    launcher.show_already_running()
    assert "already running" in capsys.readouterr().out
    assert boxes == []
    assert paused == [True]


def test_already_running_message_is_friendly_not_fatal(launcher):
    """Сообщение дружелюбное и НЕ звучит как «unexpected error» (пункт 3 W5)."""
    msg = launcher._already_running_message()
    assert "already running" in msg
    lowered = msg.lower()
    assert "unexpected error" not in lowered
    assert "fatal" not in lowered
    assert "ERROR" not in msg


def test_message_box_info_flags_and_guard(launcher, monkeypatch):
    """_message_box_info: MB_ICONINFORMATION (0x40) + заголовок WINDOW_TITLE;
    guard не-Windows — как у _message_box."""
    calls: list = []

    class _FakeUser32:
        @staticmethod
        def MessageBoxW(*args):
            calls.append(args)
            return 1

    class _FakeWindll:
        user32 = _FakeUser32

    monkeypatch.setattr(launcher.ctypes, "windll", _FakeWindll(), raising=False)
    launcher._message_box_info("info probe")
    assert calls == [(0, "info probe", launcher.WINDOW_TITLE, 0x40)]


# ---------------------------------------------------------------------------
# Интеграция с точкой входа: мьютекс захвачен → main proceeds; заблокирован →
# дружелюбный exit 0 через main_guarded (тяжёлые части замоканы)
# ---------------------------------------------------------------------------


class _ReachedDispatch(Exception):
    """Маркер: main() дошёл до dispatch_ui (путь «мьютекс захвачен»)."""


def test_main_proceeds_when_mutex_acquired(launcher, monkeypatch):
    """_acquire_single_instance → True: main proceeds — сервер стартовал,
    готовность проверена, UI вызван (в порядке этапов)."""
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    monkeypatch.delenv("KINLEDGER_FORCE_BROWSER", raising=False)
    events: list = []

    def fake_acquire():
        events.append("acquire")
        return True

    monkeypatch.setattr(launcher, "_acquire_single_instance", fake_acquire)
    monkeypatch.setattr(launcher, "_port_is_open", lambda host, port: False)

    def fake_start(app, host, port):
        events.append("start_server")
        return object(), object()  # server/thread не нужны: готовность и UI замоканы

    monkeypatch.setattr(launcher, "start_server", fake_start)

    def fake_ready(host, port, thread):
        events.append("ready")
        return True

    monkeypatch.setattr(launcher, "wait_until_http_ready", fake_ready)

    def fake_dispatch(mode, url, server, thread):
        events.append(f"dispatch:{mode}")
        raise _ReachedDispatch()

    monkeypatch.setattr(launcher, "dispatch_ui", fake_dispatch)

    with pytest.raises(_ReachedDispatch):
        launcher.main()
    assert events == ["acquire", "start_server", "ready", "dispatch:window"]


def test_main_blocked_exits_0_without_server(launcher, monkeypatch):
    """_acquire_single_instance → False: дружелюбный путь — exit 0 (graceful),
    сервер НЕ стартовал, show_already_running вызван."""
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: False)
    started: list = []
    monkeypatch.setattr(launcher, "start_server", lambda *a: started.append(True))
    shown: list = []
    monkeypatch.setattr(launcher, "show_already_running", lambda: shown.append(True))
    with pytest.raises(SystemExit) as excinfo:
        launcher.main()
    assert excinfo.value.code == 0  # graceful, НЕ ошибка (пункт 3 W5)
    assert started == []
    assert shown == [True]


def test_main_blocked_windowed_box_and_log(launcher, monkeypatch):
    """Windowed-режим: блокировка → информационный MessageBox + запись в
    launcher.log, exit 0 (реальный show_already_running, мок только у MessageBox)."""
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: False)
    monkeypatch.delenv("KINLEDGER_NO_BROWSER", raising=False)
    boxes: list = []
    monkeypatch.setattr(launcher, "_message_box_info", lambda msg: boxes.append(msg))
    monkeypatch.setattr(launcher, "_pause_if_console", lambda: None)
    monkeypatch.setattr(sys, "stdout", None)
    with pytest.raises(SystemExit) as excinfo:
        launcher.main()
    assert excinfo.value.code == 0
    assert len(boxes) == 1 and "already running" in boxes[0]
    assert "already running" in _read_log(launcher)


def test_main_guarded_blocked_passthrough_exit_0(launcher, monkeypatch):
    """Точка входа: блокировка проходит через main_guarded как SystemExit(0)
    (graceful); show_fatal_error НЕ вызван — это не фатальная ошибка."""
    monkeypatch.setattr(launcher, "_acquire_single_instance", lambda: False)
    monkeypatch.setattr(launcher, "show_already_running", lambda: None)
    fatal_seen: list = []
    monkeypatch.setattr(launcher, "show_fatal_error", lambda msg: fatal_seen.append(msg))
    with pytest.raises(SystemExit) as excinfo:
        launcher.main_guarded()
    assert excinfo.value.code == 0
    assert fatal_seen == []