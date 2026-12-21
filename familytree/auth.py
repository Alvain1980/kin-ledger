"""Единый bearer-токен доступа (security-слой, 21.12.2026).

Правила (решения владельца 21.12.2026):
- ОДИН токен на всё: Web UI + REST /api/* + MCP /mcp + раздача /media.
- Источник: env FAMILYTREE_TOKEN приоритетный; если хост сетевой и env пуст —
  токен генерируется/переиспользуется из <DATA_DIR>/token (config.resolve_token).
- localhost без env → токен None → auth ВЫКЛЮЧЕН (локальный пользователь не
  платит трением); файл токена при этом игнорируется.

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


def install_auth(app: ASGIApp, is_protected: Callable[[str, str], bool]) -> ASGIApp:
    """ASGI-обёртка: защищённые пути (is_protected(path, method)) требуют токен.

    - http: 401 JSON {"detail": "auth required"};
    - websocket: закрытие без accept (код 1008, policy violation) — тот же
      подход, что у гейта _McpMount.
    Источник токена: заголовок Authorization; для путей /media — также ?token=.
    app — внутреннее приложение (FastAPI) с состоянием auth_token.
    """

    async def wrapper(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            path = scope.get("path", "")
            method = scope.get("method", "GET")
            if is_protected(path, method):
                candidate = bearer_from_scope(scope)
                if candidate is None and path.startswith("/media"):
                    candidate = query_token(scope)
                if not timing_safe_equals(candidate, app.state.auth_token):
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
