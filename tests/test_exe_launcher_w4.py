"""W4: устойчивость exe_launcher к бессонному режиму (pythonw/--windowed).

Headless-проверки (реальное окно — W7, qa-tester): _log пишет launcher.log в
активный DATA_DIR + консоль только при наличии stdout; show_fatal_error зовёт
MessageBoxW в windowed-режиме (stdout=None) и оставляет консоль+паузу иначе;
top-level main_guarded ловит фатальную ошибку (трейс → лог → короткий MessageBox
→ exit 1) и сохраняет graceful-семантику Ctrl+C (W2), не фатал.

Изоляция (урок W1-инцидента #2006): фикстура выставляет KINLEDGER_DATA_DIR во
временный каталог ДО импорта exe_launcher и восстанавливает env afterward —
прод-каталог %APPDATA%\\KinLedger не трогаем. GUI не запускаем (моки).
"""

from __future__ import annotations

import importlib
import logging
import os
import sys

import pytest

# Env-имена, которые импорт exe_launcher может тронуть (DATA_DIR + ini → env +
# QUIET_SEED; новые + legacy-алиасы — конвенция T7).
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
    при return блок with закрывается сразу и каталог удаляется до тестов
    (урок W4: _log пишет в DATA_DIR/launcher.log, каталог должен существовать).
    """
    import tempfile

    with tempfile.TemporaryDirectory(prefix="kinledger_w4_") as tmp:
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


# ---------------------------------------------------------------------------
# _log: файл в активном DATA_DIR + консоль только при наличии stdout
# ---------------------------------------------------------------------------


def test_log_writes_file_and_console(launcher, capsys):
    """Консоль доступна (pytest): _log печатает на консоль И пишет в launcher.log."""
    launcher._log("W4 probe: console+file")
    assert "W4 probe: console+file" in capsys.readouterr().out
    assert "W4 probe: console+file" in _read_log(launcher)
    # Файл лежит ВНУТРИ активного DATA_DIR (не захардкоженный %APPDATA%).
    assert os.path.dirname(launcher.LOG_PATH) == launcher.DATA_DIR


def test_log_windowed_stdout_none_file_only(launcher, monkeypatch, capsys):
    """Windowed-режим (stdout=None): print пропускается, файл пишется, краха нет."""
    monkeypatch.setattr(sys, "stdout", None)
    launcher._log("W4 probe: windowed file-only")  # не должно упасть
    assert "W4 probe: windowed file-only" not in capsys.readouterr().out
    assert "W4 probe: windowed file-only" in _read_log(launcher)


def test_log_survives_unwritable_dir(launcher, monkeypatch):
    """Ошибка записи лога (каталог не создан) не роняет launcher."""
    monkeypatch.setattr(launcher, "LOG_PATH", os.path.join(launcher.DATA_DIR, "no_such_dir", "x.log"))
    launcher._log("W4 probe: unwritable")  # OSError глотается внутри _log


# ---------------------------------------------------------------------------
# _install_windowless_file_log: fail-open, если launcher.log не пишется
# ---------------------------------------------------------------------------


def test_install_windowless_file_log_fail_open(launcher, tmp_path, monkeypatch, capsys):
    """launcher.log — КАТАЛОГ (открыть нельзя): установка НЕ бросает (fail-open),
    handler'ы root-логгера не изменились, заметка — в консольный вывод."""
    blocked = tmp_path / "launcher.log"
    blocked.mkdir()
    monkeypatch.setattr(launcher, "LOG_PATH", str(blocked))
    handlers_before = list(logging.getLogger().handlers)
    launcher._install_windowless_file_log()  # не должно бросить
    assert logging.getLogger().handlers == handlers_before
    out = capsys.readouterr().out
    assert "[Kin Ledger] NOTE: file logging unavailable: launcher.log not writable" in out


# ---------------------------------------------------------------------------
# show_fatal_error: MessageBox в windowed-режиме, консоль+пауза иначе
# ---------------------------------------------------------------------------


def test_show_fatal_error_windowed_calls_message_box(launcher, monkeypatch):
    """stdout=None (windowed): MessageBox вызван, пауза no-op, краха нет."""
    box_calls: list[str] = []
    monkeypatch.setattr(launcher, "_message_box", lambda msg: box_calls.append(msg))
    monkeypatch.setattr(launcher, "_pause_if_console", lambda: None)
    monkeypatch.setattr(sys, "stdout", None)
    launcher.show_fatal_error("W4 fatal boom")
    assert box_calls == ["W4 fatal boom"]


def test_show_fatal_error_console_no_box(launcher, monkeypatch, capsys):
    """stdout есть (консольный режим): MessageBox НЕ вызван, сообщение на консоль."""
    box_calls: list[str] = []
    monkeypatch.setattr(launcher, "_message_box", lambda msg: box_calls.append(msg))
    monkeypatch.setattr(launcher, "_pause_if_console", lambda: None)
    launcher.show_fatal_error("W4 console boom")
    assert box_calls == []
    assert "W4 console boom" in capsys.readouterr().out


def test_message_box_guard_non_windows(launcher, monkeypatch):
    """_message_box: AttributeError/OSError глотается (не-Windows guard)."""
    calls: list[tuple] = []

    class _FakeUser32:
        @staticmethod
        def MessageBoxW(*args):
            calls.append(args)
            return 1

    class _FakeWindll:
        user32 = _FakeUser32

    monkeypatch.setattr(launcher.ctypes, "windll", _FakeWindll(), raising=False)
    launcher._message_box("guard probe")
    # Вызван с параметрами MB_ICONERROR|MB_OK (MB_ICONERROR=0x10 | MB_OK=0x0 = 0x10)
    # и заголовком окна.
    assert calls == [(0, "guard probe", launcher.WINDOW_TITLE, 0x10)]


# ---------------------------------------------------------------------------
# top-level main_guarded: фатал → лог + MessageBox + exit 1; Ctrl+C → graceful
# ---------------------------------------------------------------------------


def test_main_guarded_fatal_logs_traceback_and_exit_1(launcher, monkeypatch):
    """main() падает: трейс в launcher.log, короткий fatal-message, exit-код 1."""
    def boom():
        raise RuntimeError("W4 fatal-trace-marker")

    monkeypatch.setattr(launcher, "main", boom)
    fatal_seen: list[str] = []
    monkeypatch.setattr(
        launcher, "show_fatal_error", lambda msg: fatal_seen.append(msg)
    )
    code = launcher.main_guarded()
    assert code == 1
    # Короткое человекочитаемое сообщение (не полный трейс).
    assert fatal_seen and "unexpected error" in fatal_seen[0]
    # Полный трейс — в логе.
    log_text = _read_log(launcher)
    assert "W4 fatal-trace-marker" in log_text
    assert "FATAL" in log_text


def test_main_guarded_keyboard_interrupt_graceful(launcher, monkeypatch):
    """Ctrl+C: graceful (exit 0), show_fatal_error НЕ вызван (семантика W2)."""
    def interrupt():
        raise KeyboardInterrupt()

    monkeypatch.setattr(launcher, "main", interrupt)
    fatal_seen: list[str] = []
    monkeypatch.setattr(
        launcher, "show_fatal_error", lambda msg: fatal_seen.append(msg)
    )
    code = launcher.main_guarded()
    assert code == 0
    assert fatal_seen == []


def test_main_guarded_systemexit_passes_through(launcher, monkeypatch):
    """SystemExit-коды main() (порт занят / сервер не готов) проходят как прежде."""
    def exit_two():
        raise SystemExit(2)

    monkeypatch.setattr(launcher, "main", exit_two)
    with pytest.raises(SystemExit) as excinfo:
        launcher.main_guarded()
    assert excinfo.value.code == 2


# ---------------------------------------------------------------------------
# start_server: windowed-режим (stdout=None) — логирование uvicorn не роняет
# ---------------------------------------------------------------------------


def test_start_server_windowed_stdout_none(launcher, monkeypatch):
    """W6-регресс: start_server в windowed-режиме (stdout=None) НЕ падает.

    Старый код: uvicorn.Config с дефолтным LOGGING_CONFIG → ColoredFormatter
    .__init__ зовёт sys.stdout.isatty() без guard → AttributeError при
    stdout=None → ValueError "Unable to configure formatter 'default'" — EXE
    не поднимал сервер вовсе (W6-блокер). Фикс: log_config=None в uvicorn
    .Config (log_level/access_log применяются configure_logging() независимо
    от log_config — uvicorn/config.py:398-407).

    Тест гоняет РЕАЛЬНЫЙ start_server: реальный uvicorn.Config + реальный
    поток сервера (не мок). port=0 — ОС сама назначит свободный порт,
    конфликтов нет; stop_server мягко гасит поток (утечек нет). На старом
    коде тест падает ValueError прямо в start_server (до создания потока —
    очистка не требуется); на новом — проходит и корректно останавливается.
    """

    async def _noop_app(scope, receive, send):  # никогда не вызывается
        return None

    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    server, thread = launcher.start_server(_noop_app, "127.0.0.1", 0)
    assert thread.is_alive()
    assert launcher.stop_server(server, thread, timeout=10)
    assert not thread.is_alive()
