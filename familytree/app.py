"""Сборка FastAPI-приложения: REST-роуты + MCP на /mcp + frontend/статика.

Lifespan: создание схемы, авто-сид пустой БД, запуск MCP session manager
(обязателен: смонтированный streamable-апп сам не получает lifespan).
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from . import db, ui_settings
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
    app.include_router(api_router)
    register_error_handlers(app)
    mcp_handler = _McpMount(mcp_asgi)
    app.router.routes.append(Route("/mcp", endpoint=mcp_handler, name="mcp-exact"))
    app.mount("/mcp", mcp_handler, name="mcp")  # streamable HTTP, endpoint /mcp
    attach_root(app)  # frontend/ на / или JSON-заглушка (после роутов!)
    return app


app = create_app()
