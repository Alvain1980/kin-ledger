"""Env-алиасы FAMILYTREE_* → KINLEDGER_* (переименование 23.12.2026).

Порядок приоритетов: KINLEDGER_X > FAMILYTREE_X (legacy — публичный релиз
v0.1.0 зафиксировал старые имена в Dockerfile/compose/README) > дефолт.
Пустое значение = «не задано» (переход к следующему уровню).

Единственный источник истины по чтению env — familytree/config.py (хелпер
_env + env_token); PROJECT_DIR живёт только в familytree_mcp/mcp_supervisor.py
(его копия _env — тот же порядок). Логика проверяется importlib.reload
над изолированным os.environ; после теста модульные константы config
восстанавливаются фикстурой (иначе reload протёк бы в соседние тесты).
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# Все пять переменных (решение владельца 23.12.2026): DATA_DIR, PORT, HOST,
# TOKEN — в config.py; PROJECT_DIR — в mcp_supervisor.py.
ALL_NAMES = ("DATA_DIR", "PORT", "HOST", "TOKEN", "PROJECT_DIR")


def _purge_env(monkeypatch) -> None:
    """Убрать из окружения все KINLEDGER_*/FAMILYTREE_* (новые + legacy
    имена — иначе хост-окружение протечёт в тест)."""
    for name in list(os.environ):
        if name.startswith(("KINLEDGER_", "FAMILYTREE_")):
            monkeypatch.delenv(name, raising=False)


@pytest.fixture
def config_env(monkeypatch):
    """Изолированный os.environ + возврат модульных констант config после
    теста (reload внутри теста их меняет)."""
    _purge_env(monkeypatch)
    import familytree.config as config

    # PROJECT_DIR в config.py нет (живёт только в mcp_supervisor)
    saved = {
        key: getattr(config, key)
        for key in ("DATA_DIR", "HOST", "PORT", "network_mode")
    }
    yield config
    for key, value in saved.items():
        setattr(config, key, value)


@pytest.fixture
def supervisor_env(monkeypatch):
    """То же для mcp_supervisor (читает PROJECT_DIR при импорте модуля)."""
    _purge_env(monkeypatch)
    import familytree_mcp.mcp_supervisor as supervisor

    saved = {
        key: getattr(supervisor, key)
        for key in ("HOST", "PORT", "BASE_URL", "PROJECT_DIR", "TOKEN")
    }
    yield supervisor
    for key, value in saved.items():
        setattr(supervisor, key, value)


def _read_config(config, name: str):
    """Значение настройки config под имя переменной (модульные константы
    вычисляются при импорте — читать надо после reload)."""
    if name == "DATA_DIR":
        return str(config.DATA_DIR)
    if name == "PORT":
        return config.PORT
    if name == "HOST":
        return config.HOST
    if name == "PROJECT_DIR":
        return str(config.PROJECT_DIR) if hasattr(config, "PROJECT_DIR") else None
    if name == "TOKEN":
        return config.env_token()
    raise AssertionError(f"неизвестное имя: {name}")


def _reload(monkeypatch, module_name: str):
    """Переимпортировать модуль с текущим os.environ (константы пересчитаются)."""
    import importlib

    module = importlib.import_module(module_name)
    return importlib.reload(module)


def test_priority_new_over_legacy(tmp_path, monkeypatch, config_env):
    """(1) Заданы оба имени → приоритет у KINLEDGER_* (DATA_DIR/PORT/HOST/TOKEN)."""
    cases = {
        "DATA_DIR": (str(tmp_path / "new"), str(tmp_path / "legacy")),
        "PORT": ("9101", "9102"),
        "HOST": ("0.0.0.0", "192.168.1.1"),
        "TOKEN": ("tok-new", "tok-legacy"),
    }
    for name, (new_val, legacy_val) in cases.items():
        monkeypatch.setenv(f"KINLEDGER_{name}", new_val)
        monkeypatch.setenv(f"FAMILYTREE_{name}", legacy_val)
        cfg = _reload(monkeypatch, "familytree.config")
        got = _read_config(cfg, name)
        expected = int(new_val) if name == "PORT" else new_val
        assert got == expected, f"{name}: KINLEDGER_* должен побеждать, получено {got!r}"


def test_legacy_fallback_only_legacy(tmp_path, monkeypatch, config_env):
    """(2) Задан только FAMILYTREE_* → значение используется (legacy-режим
    публичного релиза v0.1.0)."""
    cases = {
        "DATA_DIR": str(tmp_path / "legacy-only"),
        "PORT": "9201",
        "HOST": "192.168.0.5",
        "TOKEN": "tok-legacy-only",
    }
    for name, legacy_val in cases.items():
        monkeypatch.setenv(f"FAMILYTREE_{name}", legacy_val)
        cfg = _reload(monkeypatch, "familytree.config")
        got = _read_config(cfg, name)
        expected = int(legacy_val) if name == "PORT" else legacy_val
        assert got == expected, f"{name}: legacy-алиас должен читаться, получено {got!r}"


def test_defaults_when_both_absent(monkeypatch, config_env):
    """(3) Оба имени пусты → дефолты config (8770/127.0.0.1/<repo>/data,
    env-токен отсутствует)."""
    cfg = _reload(monkeypatch, "familytree.config")
    assert cfg.PORT == 8770
    assert cfg.HOST == "127.0.0.1"
    assert cfg.DATA_DIR == (ROOT / "data").resolve()
    assert cfg.env_token() is None


def test_empty_new_falls_back_to_legacy(monkeypatch, config_env):
    """KINLEDGER_X='' (пусто = не задано) → читается FAMILYTREE_X, а не дефолт."""
    monkeypatch.setenv("KINLEDGER_PORT", "")
    monkeypatch.setenv("FAMILYTREE_PORT", "9301")
    cfg = _reload(monkeypatch, "familytree.config")
    assert cfg.PORT == 9301


def test_project_dir_alias(tmp_path, monkeypatch, supervisor_env):
    """PROJECT_DIR (живёт в mcp_supervisor): приоритет KINLEDGER_*, затем
    FAMILYTREE_*, затем дефолт <корень репо>."""
    sup = _reload(monkeypatch, "familytree_mcp.mcp_supervisor")
    assert sup.PROJECT_DIR == ROOT  # дефолт при пустом окружении

    monkeypatch.setenv("FAMILYTREE_PROJECT_DIR", str(tmp_path / "legacy"))
    sup = _reload(monkeypatch, "familytree_mcp.mcp_supervisor")
    assert sup.PROJECT_DIR == (tmp_path / "legacy")  # legacy-алиас

    monkeypatch.setenv("KINLEDGER_PROJECT_DIR", str(tmp_path / "new"))
    sup = _reload(monkeypatch, "familytree_mcp.mcp_supervisor")
    assert sup.PROJECT_DIR == (tmp_path / "new")  # новое имя приоритетнее


def test_supervisor_token_alias(monkeypatch, supervisor_env):
    """TOKEN в supervisor: KINLEDGER_TOKEN приоритетнее FAMILYTREE_TOKEN."""
    monkeypatch.setenv("FAMILYTREE_TOKEN", "tok-legacy")
    sup = _reload(monkeypatch, "familytree_mcp.mcp_supervisor")
    assert sup.TOKEN == "tok-legacy"

    monkeypatch.setenv("KINLEDGER_TOKEN", "tok-new")
    sup = _reload(monkeypatch, "familytree_mcp.mcp_supervisor")
    assert sup.TOKEN == "tok-new"
