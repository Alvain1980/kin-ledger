r"""W7: юнит-тесты CI-смоука (scripts/ci_smoke.py) — регрессии находок Кима.

Headless-проверки без запуска exe: валидация /api/meta, список bad-маркеров
launcher.log (включая controlled-путь «The server thread has exited», который
НЕ содержит FATAL — именно эта дыра давала FALSE GREEN), fail-поведение при
недоступном логе (fail-open запрещён) и проверка returncode tasklist.

Импорт ci_smoke — по пути (scripts/ не пакет); модуль не имеет side-эффектов
при импорте (только константы + reconfigure stdio), DATA_DIR не резолвится.
Эмпирические сценарии с фейк-серверами (.cmd-обёртки) — вне pytest, гоняются
вручную против dist/KinLedger.exe и фейков (см. историю ветки feat/ci-smoke).
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent
_SMOKE_PATH = _ROOT / "scripts" / "ci_smoke.py"


def _load_ci_smoke():
    spec = importlib.util.spec_from_file_location("ci_smoke_under_test", _SMOKE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def smoke():
    return _load_ci_smoke()


class TestCheckMeta:
    """Валидация ответа /api/meta (контракт exe_launcher: строго два bool)."""

    def test_valid_meta(self, smoke):
        ok, detail = smoke._check_meta('{"network_mode": false, "auth_required": false}')
        assert ok
        assert "network_mode=False" in detail

    def test_invalid_json(self, smoke):
        ok, detail = smoke._check_meta("not json at all")
        assert not ok
        assert "JSON" in detail

    def test_missing_key(self, smoke):
        ok, _ = smoke._check_meta('{"network_mode": false}')
        assert not ok

    def test_non_bool_value(self, smoke):
        ok, _ = smoke._check_meta('{"network_mode": 0, "auth_required": false}')
        assert not ok


class TestBadLogMarkers:
    """BLOCKING 1 (adversarial-ревью W7): controlled-путь «The server thread
    has exited» (show_fatal_error + SystemExit(1), БЕЗ FATAL-маркера) обязан
    ловиться сканом лога."""

    def test_thread_exited_marker_in_scan_list(self, smoke):
        assert "The server thread has exited" in smoke.BAD_LOG_MARKERS

    def test_fatal_markers_in_scan_list(self, smoke):
        assert "FATAL" in smoke.BAD_LOG_MARKERS
        assert "UnicodeEncodeError" in smoke.BAD_LOG_MARKERS

    def test_lifecycle_marker_matches_launcher(self, smoke):
        # Happens-before точка: точная подстрока баннера exe_launcher'а
        # («Close this window to stop the server.»).
        assert smoke.LIFECYCLE_MARKER == "Close this window to stop the server."


class TestScanLog:
    """Скан launcher.log: находка → (False, msg); чисто → (True, "");
    недоступный лог → провал, НЕ fail-open (adversarial-ревью W7, C)."""

    def test_clean_log_passes(self, smoke, tmp_path):
        (tmp_path / "launcher.log").write_text(
            "[Kin Ledger] Running → http://127.0.0.1:1234\n"
            "[Kin Ledger] Close this window to stop the server.\n",
            encoding="utf-8",
        )
        ok, msg = smoke._scan_log(tmp_path, "тест")
        assert ok
        assert msg == ""

    def test_bad_marker_detected(self, smoke, tmp_path):
        (tmp_path / "launcher.log").write_text(
            "[Kin Ledger] FATAL:\nTraceback...\n", encoding="utf-8"
        )
        ok, msg = smoke._scan_log(tmp_path, "тест")
        assert not ok
        assert "FATAL" in msg

    def test_thread_exited_marker_detected_without_fatal(self, smoke, tmp_path):
        # Ровно сценарий Кима: маркер без FATAL — старый скан (только FATAL)
        # пропускал его → FALSE GREEN.
        (tmp_path / "launcher.log").write_text(
            "[Kin Ledger] Close this window to stop the server.\n"
            "[Kin Ledger] The server thread has exited — see the log above.\n",
            encoding="utf-8",
        )
        ok, msg = smoke._scan_log(tmp_path, "тест")
        assert not ok
        assert "The server thread has exited" in msg

    def test_missing_log_is_failure_not_fail_open(self, smoke, tmp_path):
        # launcher.log отсутствует (лаунчер упал до создания) — скан НЕ может
        # молча вернуть (True, ""): обязательная проверка → провал.
        ok, msg = smoke._scan_log(tmp_path, "тест")
        assert not ok
        assert "не читается" in msg


class TestRunningPidsErrors:
    """C (adversarial-ревью): ошибка tasklist НЕ смешивается с «процессов нет»."""

    def test_nonzero_returncode_raises(self, smoke, monkeypatch):
        class _Result:
            returncode = 1
            stdout = b""
            stderr = b"access denied"

        def _fake_run(*args, **kwargs):
            return _Result()

        monkeypatch.setattr(smoke.subprocess, "run", _fake_run)
        with pytest.raises(RuntimeError, match="tasklist"):
            smoke._running_pids()


class TestFreePort:
    def test_free_port_is_valid(self, smoke):
        port = smoke._free_port()
        assert 1024 <= port <= 65535
