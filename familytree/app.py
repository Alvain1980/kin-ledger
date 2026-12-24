"""Сборка FastAPI-приложения: REST-роуты + MCP на /mcp + frontend/статика.

Lifespan: создание схемы, авто-сид пустой БД, запуск MCP session manager
(обязателен: смонтированный streamable-апп сам не получает lifespan).

Security-слой (21.12.2026, дельта 22.12.2026): единый bearer-токен на всё
(env KINLEDGER_TOKEN приоритетный; иначе файл <DATA_DIR>/token). Presence
токена = auth на всех поверхностях, включая localhost; актуальный токен
определяется на каждый запрос (config.TokenProvider) — live-генерация/
ротация/удаление ключа через /api/auth/token без рестарта. Network-автоген
при старте сохранён. ASGI-обёртка wrap_auth ставится снаружи FastAPI и
отбрасывает запросы без валидного Authorization ДО роутинга — на /mcp
порядок: auth (401) → гейт mcp_enabled (403). Публичны GET /api/meta и
статика фронта.
"""

from __future__ import annotations

import asyncio
import json

import familytree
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
    (_reject_mcp); остальные маршруты гейт не затрагивает. Чтение вынесено
    в поток (asyncio.to_thread, 22.12.2026): синхронный SQLite-read внутри
    async-обработчика не блокирует event loop (занятая БД ждёт коннект до 10s).
    """

    def __init__(self, sub_app: ASGIApp):
        self.sub_app = sub_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            if not await asyncio.to_thread(ui_settings.mcp_enabled):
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

    app = FastAPI(title="FamilyTree API", version=familytree.__version__, lifespan=lifespan)

    # Security-слой (21.12.2026, дельта 22.12.2026): единый bearer-токен.
    # TokenProvider определяет актуальный токен на каждый запрос (env → файл,
    # кэш по mtime+size): live-генерация/ротация/удаление ключа через
    # /api/auth/token действует сразу, без рестарта. auth_token — снимок на
    # старте: network-автоген происходит здесь же, один раз (поведение не
    # меняем); localhost-старт файл не читает (живой учёт файла — в провайдере).
    app.state.network_mode = config.network_mode
    app.state.token_provider = config.TokenProvider()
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

    Нужен ли auth — ЖИВОЙ статус провайдера токена (дельта 22.12.2026):
    env KINLEDGER_TOKEN ЛИБО файл <DATA_DIR>/token на текущий момент.
    Live-генерация ключа через настройки сразу закрывает сервер (в т.ч.
    localhost); stat файла кэшируется по mtime+size (TokenProvider), так
    что per-request дёшево. Удаление ключа (P0-2, 23.12.2026): в сетевом
    режиме запрещено (DELETE → 409) — открытый режим через UI/REST
    недостижим, только ротация; в localhost-режиме удаление работает как
    прежде (нет файла → auth выключен).
    """

    def decider(path: str, method: str) -> bool:
        token, _ = app.state.token_provider.current()
        if token is None:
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
    сохранён (auth сначала). Актуальный токен сервера — на каждый запрос
    из app.state.token_provider (env → файл; дельта 22.12.2026).
    """
    protected = _make_protected_decider(app)

    def is_protected(path: str, method: str) -> bool:
        return protected(path, method)

    def token_provider() -> str | None:
        token, _ = app.state.token_provider.current()
        return token

    return auth.install_auth(app, is_protected, token_provider=token_provider)


# ASGI-обёртка auth ставится СНАРУЖИ FastAPI: 401 отбрасывается до роутинга
# (и до гейта mcp_enabled внутри _McpMount) — на /mcp порядок auth → mcp_gate.
app = wrap_auth(create_app())
