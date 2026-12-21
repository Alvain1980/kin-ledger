"""Сборка FastAPI-приложения: REST-роуты + MCP на /mcp + frontend/статика.

Lifespan: создание схемы, авто-сид пустой БД, запуск MCP session manager
(обязателен: смонтированный streamable-апп сам не получает lifespan).

Security-слой (21.12.2026): единый bearer-токен на всё (env FAMILYTREE_TOKEN
приоритетный; network-режим + пустой env → токен из <DATA_DIR>/token).
ASGI-обёртка wrap_auth ставится снаружи FastAPI и отбрасывает запросы без
валидного Authorization ДО роутинга — на /mcp порядок: auth (401) → гейт
mcp_enabled (403). Публичны GET /api/meta и статика фронта.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from . import auth, config, db, ui_settings
from .api import attach_root, register_error_handlers, router as api_router
from .mcp_server import build_mcp
from .seed import seed_if_empty

_MCP_DISABLED_DETAIL = "MCP отключён в настройках интерфейса"


async def _reject_mcp(scope: Scope, send: Send) -> None:
    """Отклоняет запрос к /mcp при mcp_enabled=False: 403 JSON-тело.

    http → {"detail": "MCP отключён в настройках интерфейса"};
    websocket → закрытие без accept (код 1008, policy violation).
    """
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": 1008})
        return
    body = json.dumps({"detail": _MCP_DISABLED_DETAIL}, ensure_ascii=False).encode("utf-8")
    await send({
        "type": "http.response.start",
        "status": 403,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
        ],
    })
    await send({"type": "http.response.body", "body": body})


class _McpMount:
    """Приводит запросы /mcp и /mcp/... к внутренней точке MCP-апп ("/").

    Starlette 1.6: Mount("/mcp") матчит только /mcp/... (regex требует
    хвостовой слэш), поэтому точный /mcp регистрируется отдельным Route.
    Смонтированный Starlette-апп не получает lifespan родителя — session
    manager запускается в lifespan основного приложения (см. ниже).

    Динамический гейт mcp_enabled (20.12.2026): настройка читается из meta
    на КАЖДЫЙ запрос (ui_settings.mcp_enabled, без кеша) — PATCH
    /api/ui/settings вступает в силу мгновенно, без рестарта. При
    mcp_enabled=False ЛЮБОЙ запрос к /mcp и подпутям получает 403
    (_reject_mcp); остальные маршруты гейт не затрагивает.
    """

    def __init__(self, sub_app: ASGIApp):
        self.sub_app = sub_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            if not ui_settings.mcp_enabled():
                await _reject_mcp(scope, send)
                return
            path = scope.get("path", "")
            if path == "/mcp":
                path = "/"
            elif path.startswith("/mcp/"):
                path = path[len("/mcp"):]
            scope = {**scope, "path": path}
        await self.sub_app(scope, receive, send)


def create_app() -> FastAPI:
    mcp = build_mcp()
    mcp_asgi = mcp.streamable_http_app()  # создаёт session manager (лениво)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.init_db()
        seed_if_empty()  # авто-сид на пустой БД, лог «seeded family»
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title="FamilyTree API", version="0.1.0", lifespan=lifespan)

    # Security-слой (21.12.2026): единый bearer-токен. env FAMILYTREE_TOKEN
    # приоритетный; network-режим и пустой env → токен из <DATA_DIR>/token
    # (генерация/переиспользование внутри resolve_token). localhost без env →
    # None = auth выключен. Флаги в app.state читает wrap_auth и /api/meta.
    app.state.network_mode = config.network_mode
    app.state.auth_token = config.resolve_token(network=config.network_mode)
    app.state.auth_required = app.state.auth_token is not None

    app.include_router(api_router)
    register_error_handlers(app)
    mcp_handler = _McpMount(mcp_asgi)
    app.router.routes.append(Route("/mcp", endpoint=mcp_handler, name="mcp-exact"))
    app.mount("/mcp", mcp_handler, name="mcp")  # streamable HTTP, endpoint /mcp
    attach_root(app)  # frontend/ на / или JSON-заглушка (после роутов!)
    return app


def _make_protected_decider(app: FastAPI):
    """Закрытость пути для auth-обёртки (security-слой 21.12.2026).

    Закрыты ВСЕ /api/* (кроме публичного GET /api/meta), весь /mcp (http и
    websocket) и раздача /media. Статика фронта (mount "/" в attach_root:
    index.html, ассеты) — публична: сам UI не секрет, доступ к данным
    закрывает auth.

    auth_required читается из app.state в рантайме: True, когда задан
    env-токен ЛИБО network-режим (токен генерируется при старте).
    """

    def decider(path: str, method: str) -> bool:
        if not getattr(app.state, "auth_required", False):
            return False
        if path == "/api/meta" and method == "GET":
            return False
        if path.startswith("/api/"):
            return True
        if path == "/mcp" or path.startswith("/mcp/"):
            return True
        if path.startswith("/media/") or path == "/media":
            return True
        return False

    return decider


def wrap_auth(app: FastAPI) -> FastAPI:
    """Обернуть приложение auth-проверкой единого bearer-токена.

    Обёртка стоит ПОВЕРХ всего приложения: 401 вычисляется до роутинга
    и раньше гейта mcp_enabled (403) внутри _McpMount — порядок на /mcp
    сохранён (auth сначала). app.state.auth_token задаётся в create_app.
    """
    protected = _make_protected_decider(app)

    def is_protected(path: str, method: str) -> bool:
        return protected(path, method)

    return auth.install_auth(app, is_protected)


# ASGI-обёртка auth ставится СНАРУЖИ FastAPI: 401 отбрасывается до роутинга
# (и до гейта mcp_enabled внутри _McpMount) — на /mcp порядок auth → mcp_gate.
app = wrap_auth(create_app())
