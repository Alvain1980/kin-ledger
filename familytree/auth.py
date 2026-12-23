"""Единый bearer-токен доступа (security-слой, 21.12.2026).

Правила (решения владельца 21.12.2026, дельта 22.12.2026):
- ОДИН токен на всё: Web UI + REST /api/* + MCP /mcp + раздача /media.
- Источник: env KINLEDGER_TOKEN (legacy FAMILYTREE_TOKEN) приоритетный; иначе файл <DATA_DIR>/token.
- Presence токена (env ИЛИ файл) = auth на ВСЕХ поверхностях, включая
  localhost. Токен определяется на каждый запрос (config.TokenProvider,
  кэш по mtime+size): live-генерация/ротация/удаление ключа через настройки
  (REST /api/auth/token) действует сразу, без рестарта.
- Токена нет → localhost открыт без трения (dev-дефолт); network-бинд
  по-прежнему автогенерит токен при старте (config.resolve_token).

Подключение (app.py::wrap_auth): ASGI-обёртка, которая для защищённых путей
проверяет заголовок `Authorization: Bearer <token>`, иначе отвечает
401 {"detail": "auth required"}. Публичны: GET /api/meta и статика фронта
(mount "/" в attach_root). Для путей /media токен принимается также ?token=-параметром
запроса — <img>/<iframe>/<a> заголовки отправить не могут (фронт доклеивает
его в resolveMediaUrl).

Порядок на /mcp: auth (401) происходит РАНЬШЕ гейта mcp_enabled (403,
_McpMount) — обёртка стоит поверх всего приложения, до роутинга.
"""

from __future__ import annotations

import secrets
from typing import Callable
from urllib.parse import parse_qs

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


def timing_safe_equals(left: str | None, right: str | None) -> bool:
    """Сравнение секретов с защитой от timing-атак; пусто/None → False."""
    if not left or not right:
        return False
    return secrets.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


def bearer_from_scope(scope: Scope) -> str | None:
    """Bearer-токен из ASGI-заголовков scope (http и websocket).

    Принимает только схему `Authorization: Bearer <token>` (регистронезависимо);
    всё остальное → None. Заголовки ASGI: имена — нижний регистр, байты."""
    for raw_name, raw_value in scope.get("headers", ()):
        if raw_name.lower() != b"authorization":
            continue
        value = raw_value.decode("latin-1", errors="replace")
        scheme, _, token = value.partition(" ")
        if scheme.lower() != "bearer":
            return None
        token = token.strip()
        return token or None
    return None


def query_token(scope: Scope) -> str | None:
    """?token=-параметр строки запроса (допустим только для путей /media)."""
    try:
        parsed = parse_qs(scope.get("query_string", b"").decode("latin-1"))
    except UnicodeDecodeError:
        return None
    values = parsed.get("token")
    if not values:
        return None
    token = values[0].strip()
    return token or None


def install_auth(
    app: ASGIApp,
    is_protected: Callable[[str, str], bool],
    token_provider: Callable[[], str | None] | None = None,
) -> ASGIApp:
    """ASGI-обёртка: защищённые пути (is_protected(path, method)) требуют токен.

    - http: 401 JSON {"detail": "auth required"};
    - websocket: закрытие без accept (код 1008, policy violation) — тот же
      подход, что у гейта _McpMount.
    Источник токена: заголовок Authorization; для путей /media — также ?token=.
    app — внутреннее приложение (FastAPI) с состоянием auth_token.

    Актуальный токен СЕРВЕРА определяется на каждый запрос (дельта
    22.12.2026): token_provider() (env → файл <DATA_DIR>/token, кэш по
    mtime+size) — live-генерация/ротация/удаление ключа через настройки
    действует сразу, без рестарта. Без token_provider — снимок
    app.state.auth_token на старте (старое поведение).
    """

    async def wrapper(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            method = scope.get("method", "GET")
            if is_protected(path, method):
                if token_provider is not None:
                    server_token = token_provider()
                else:
                    server_token = getattr(app.state, "auth_token", None)
                candidate = bearer_from_scope(scope)
                if candidate is None and path.startswith("/media"):
                    candidate = query_token(scope)
                if not timing_safe_equals(candidate, server_token):
                    if scope["type"] == "websocket":
                        await send({"type": "websocket.close", "code": 1008})
                        return
                    response = JSONResponse(
                        {"detail": "auth required"}, status_code=401
                    )
                    await response(scope, receive, send)
                    return
        await app(scope, receive, send)

    return wrapper
