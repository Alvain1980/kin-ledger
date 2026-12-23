"""W7: консольный print в _log() — exception-safe (legacy-кодировка / сломанный поток).

CI-смоук (scripts/ci_smoke.py, W7) вскрыл баг frozen windowed exe: при
перенаправленном/non-tty stdio stdout может остаться на legacy-кодировке
(cp1251 на ru-Windows) — модульный reconfigure-блок молча не применяется там —
и print не-ASCII сообщения («→» в баннере «Running → …») бросает
UnicodeEncodeError. main_guarded ловил его → FATAL + exit 1 ПОСЛЕ того, как
сервер уже отдал HTTP 200.

Фикс: print в _log обёрнут в try/except (ValueError ⊃ UnicodeEncodeError,
OSError — сломанный поток): консольное эхо best-effort, само сообщение надёжно
пишется в launcher.log (UTF-8) — диагностика не теряется.

Изоляция — урок W1-инцидента #2006 (та же фикстура, что в test_exe_launcher_w4):
KINLEDGER_DATA_DIR во временном каталоге ДО импорта exe_launcher, env
восстановлен afterward — прод-каталог %APPDATA%\\KinLedger не трогаем.
"""

from __future__ import annotations

import importlib
import io
import os
import sys
import tempfile

import pytest

# Env-имена, которые импорт exe_launcher может тронуть (DATA_DIR + ini → env +
# QUIET_SEED; новые + legacy-алиасы — конвенция T7). Тот же список, что в W4.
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
    with tempfile.TemporaryDirectory(prefix="kinledger_unicode_") as tmp:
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
# _log: консольный print — best-effort (не роняет launcher)
# ---------------------------------------------------------------------------


def test_log_survives_legacy_encoding_stdout(launcher, monkeypatch):
    """Legacy-кодировка (cp1251, errors=strict) + не-ASCII: _log НЕ падает.

    Ровно CI-сценарий W7: frozen windowed exe с перенаправленным stdio, stdout
    на cp1251, баннер «Running → …» — print бросает UnicodeEncodeError.
    Старый код (print без guard): исключение пролетает сквозь _log — тест КРАСНЫЙ.
    Новый код: глотает; сообщение надёжно в launcher.log (UTF-8).
    """
    legacy = io.TextIOWrapper(io.BytesIO(), encoding="cp1251", errors="strict")
    monkeypatch.setattr(sys, "stdout", legacy)
    launcher._log("Unicode probe → U+2192")  # не должно бросить
    assert "Unicode probe → U+2192" in _read_log(launcher)


def test_log_survives_closed_stdout(launcher, monkeypatch):
    """Сломанный поток (закрытый stdout): print бросает ValueError — _log глотает.

    Старый код: ValueError «I/O operation on closed file» — тест КРАСНЫЙ.
    """
    closed = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    closed.close()
    monkeypatch.setattr(sys, "stdout", closed)
    launcher._log("Unicode probe: closed stdout")  # не должно бросить
    assert "Unicode probe: closed stdout" in _read_log(launcher)


def test_log_console_echo_works_when_encodable(launcher, monkeypatch):
    """Happy path: если stdout кодировку вывозит — сообщение ДОходит до потока
    (guard не глотает всё подряд, консольное эхо остаётся рабочим)."""
    buf = io.BytesIO()
    wrapper = io.TextIOWrapper(buf, encoding="utf-8", errors="strict")
    monkeypatch.setattr(sys, "stdout", wrapper)
    launcher._log("Unicode probe: utf-8 echo")
    wrapper.flush()
    assert "Unicode probe: utf-8 echo" in buf.getvalue().decode("utf-8")