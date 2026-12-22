"""ui_settings — настройки интерфейса «Родового».

Хранение: одна JSON-запись `ui.settings` в таблице meta (key-value),
схема схемы не меняется. Значения валидируются pydantic-моделью
UiSettings (models.py); неизвестные ключи отклоняются (extra="forbid"),
значения вне диапазонов — 422.

Слои доступа (в порядке появления):
  1. REST:   GET /api/ui/settings, PATCH /api/ui/settings (частичное слияние);
  2. MCP:    get_ui_settings / update_ui_settings (прокси через supervisor);
  3. UI:     панель настроек (бэкенд — settings → CSS-переменные на фронте).

Тёмная тема по умолчанию: палитра «архив ночью» зашита в
frontend/css/style.css (:root). Фронт применяет ключи из FRONTEND_APPLIED
при boot (app.js loadUiSettings → data-theme + CSS-переменные + геометрия
layout + семейство шрифта); настройки, которые появятся позже, хранятся
вперёд — UI подхватит их.

mcp_enabled — НЕ фронтенд-ключ: динамический бэкенд-гейт /mcp (см. app.py
_McpMount и mcp_enabled() ниже). Фронтом не применяется, в FRONTEND_APPLIED
не входит; переключение — REST/PATCH /api/ui/settings, эффект мгновенный.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional

from pydantic import ValidationError

from . import db
from .models import UiSettings

META_KEY = "ui.settings"

# Ключи, которые фронтенд уже применяет (для документации и отладки).
# mcp_enabled сюда НЕ входит: это бэкенд-поведение (гейт /mcp).
FRONTEND_APPLIED = (
    "theme",
    "circle_size",
    "font_size",
    "texture_opacity",
    "font_family",
)


def _validated(stored: dict[str, Any]) -> dict[str, Any]:
    """Ревалидация сохранённых значений против UiSettings (защита от битой meta).

    Незнакомые ключи молча игнорируются; каждое поле валидируется по модели —
    невалидный тип/значение (например circle_size="abc") заменяется дефолтом,
    валидные соседние поля сохраняются.
    """
    defaults = UiSettings().model_dump()
    candidates = {**defaults, **{k: v for k, v in stored.items() if k in defaults}}
    try:
        return UiSettings.model_validate(candidates).model_dump()
    except ValidationError as exc:
        # часть полей битая — заменяем только их дефолтами, остальное валидно
        bad = {str(e["loc"][0]) for e in exc.errors() if e.get("loc")}
        for name in bad:
            candidates[name] = defaults[name]
    try:
        return UiSettings.model_validate(candidates).model_dump()
    except ValidationError:  # теоретически недостижимо: дефолты валидны
        return defaults


def get_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    """Полный набор настроек: дефолты, переопределённые сохранёнными.

    Сохранённые значения ревалидируются (см. _validated): при повреждённой
    meta битые поля отдают дефолты, незнакомые ключи игнорируются — GET не
    падает и не отдаёт мусор во фронт.
    """
    raw = db.get_meta(conn, META_KEY)
    stored: dict[str, Any] = {}
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                stored = parsed
        except (ValueError, TypeError):
            stored = {}  # битый JSON — игнорируем, отдаём дефолты
    return _validated(stored)


def patch_settings(
    conn: sqlite3.Connection, patch: dict[str, Any]
) -> dict[str, Any]:
    """Частичное слияние с валидацией. Возвращает полный набор настроек.

    Неизвестные ключи → ValueError (API маппит в 400).

    Read-merge-write атомарен: явный BEGIN IMMEDIATE берёт write-lock в начале
    транзакции, поэтому параллельные писатели (REST на event loop и MCP из
    threadpool) сериализуются на уровне SQLite — потерянных merge не бывает.
    Вызывающий код не должен держать эту транзакцию открытой дольше, чем нужно.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        current = get_settings(conn)
        merged = {**current, **patch}
        validated = UiSettings.model_validate(merged)  # extra="forbid" + диапазоны
        db.set_meta(conn, META_KEY, validated.model_dump_json())
    except Exception:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
    return validated.model_dump()


def mcp_enabled() -> bool:
    """Актуальное значение mcp_enabled — для динамического гейта /mcp (app.py).

    Читает meta на КАЖДЫЙ запрос (без кеша): переключение PATCH'ом
    вступает в силу мгновенно, без рестарта сервера. SQLite-чтение дешёвое,
    write-транзакцию не держим (get_db на чужой коннект-менеджер, чистый read).

    Fail-closed: при сбое хранилища (занятая БД, битый файл БД, отсутствие
    таблицы meta) — False, MCP остаётся выключен. Согласовано с дефолтом
    False: сбой хранилища настроек не должен открывать MCP. Битый JSON в
    значении настройки сюда не ведёт: get_settings его гасит и отдаёт дефолты.
    """
    try:
        with db.get_db() as conn:
            return bool(get_settings(conn).get("mcp_enabled", False))
    except Exception:
        return False
