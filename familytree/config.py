"""Пути и настройки FamilyTree.

Все данные живут под PROJECT_ROOT/data/: БД (метаданные) и медиа-файлы.
Порт по умолчанию 8770, override — env FAMILYTREE_PORT.
Каталог данных можно переопределить env FAMILYTREE_DATA_DIR (используется
smoke-тестом для изоляции; по умолчанию — <project>/data).

Сетевой доступ (дельта 21.12.2026): HOST — env FAMILYTREE_HOST, дефолт
127.0.0.1. Хост вне (127.0.0.1, localhost, ::1) = network-режим: для
сетевых запросов требуется bearer-токен (см. familytree/auth.py).
"""

import os
import secrets
import socket
from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

DATA_DIR: Path = Path(
    os.environ.get("FAMILYTREE_DATA_DIR", PROJECT_ROOT / "data")
).resolve()

MEDIA_DIR: Path = DATA_DIR / "media"
DB_PATH: Path = DATA_DIR / "familytree.db"
TOKEN_FILE: Path = DATA_DIR / "token"
FRONTEND_DIR: Path = PROJECT_ROOT / "frontend-react" / "dist"

# Хост binds: env FAMILYTREE_HOST, дефолт — локальный (семейное приложение).
HOST: str = os.environ.get("FAMILYTREE_HOST", "127.0.0.1")
PORT: int = int(os.environ.get("FAMILYTREE_PORT", "8770"))

# Сетевой режим: binds-адрес не локальный. auth_required — авторизация
# включена в рантайме: задан env FAMILYTREE_TOKEN ЛИБО сеть (тогда токен
# генерируется при старте; см. auth.resolve_token).
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
network_mode: bool = HOST not in LOCAL_HOSTS


def _token_file_reuse() -> str | None:
    """Токен из файла <DATA_DIR>/token, если он уже есть (переиспользование).

    Пустой/нечитаемый файл → None (тогда будет сгенерирован новый)."""
    try:
        value = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return value or None


def resolve_token(*, network: bool) -> str | None:
    """Резолв единого bearer-токена по правилам владельца (21.12.2026).

    - env FAMILYTREE_TOKEN приоритетный: задан (непустой) → используется как
      есть, файл не читается и не пишется;
    - network и env пуст → файл <DATA_DIR>/token: есть → переиспользуем; нет
      → secrets.token_urlsafe(24), запись в файл и печать в консоль с
      предупреждением;
    - localhost и env пуст → None = auth выключен (как до security-слоя);
      файл токена при этом игнорируется.
    """
    env_token = os.environ.get("FAMILYTREE_TOKEN", "").strip()
    if env_token:
        return env_token
    if not network:
        return None
    existing = _token_file_reuse()
    if existing:
        return existing
    token = secrets.token_urlsafe(24)
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(token, encoding="utf-8")
    print(
        "[FamilyTree] network-режим: сгенерирован токен доступа.",
        flush=True,
    )
    print(
        f"[FamilyTree] Ключ доступа лежит в {TOKEN_FILE} — это bearer-ключ для "
        "Web UI, REST /api/* и MCP /mcp (заголовок Authorization: Bearer <token>). "
        "Не публикуйте его.",
        flush=True,
    )
    return token


# Имена виртуальных/туннельных адаптеров, которые НЕ считаются «сетевыми»
# для отчёта о доступности: loopback/Hyper-V/WSL/Docker, VPN-оверлеи
# (TAP/Tunnel/Radmin/Happ/xray/ZeroTier/Tailscale/WireGuard), Bluetooth.
_VIRTUAL_ADAPTER_PATTERNS = (
    "loopback", "pseudo", "vethernet", "virtual", "wsl", "hyper-v",
    "tunnel", "tap", "vpn", "teredo", "pptp", "bluetooth",
    "docker", "vmware", "virtualbox", "happ", "radmin", "outline",
    "xray", "zerotier", "tailscale", "wireguard",
)


def lan_addresses() -> list[str]:
    """IPv4-адреса физических адаптеров, по которым сервер доступен из сети.

    Основной путь — psutil.net_if_addrs() с фильтрацией имён адаптеров
    (виртуальные/туннельные отбрасываются). Fallback без psutil — UDP-connect
    к внешнему адресу (маршрут наружу) + resolve hostname'а. Loopback
    (127.*) и link-local (169.254.*) отбрасываются всегда.
    """
    ips: set[str] = set()
    try:
        import psutil

        for name, addrs in psutil.net_if_addrs().items():
            low = name.lower()
            if any(p in low for p in _VIRTUAL_ADAPTER_PATTERNS):
                continue
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith(
                    ("127.", "169.254.")
                ):
                    ips.add(a.address)
        if ips:
            return sorted(ips)
    except ImportError:
        pass
    sock = None
    try:
        # UDP-connect использует только локальный маршрут наружу: пакет НЕ
        # отправляется, поэтому перехват/блокировки внешних серверов (в т.ч.
        # DNS 1.1.1.1/8.8.8.8 у роскомнадзора) на такой запрос не влияют.
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ips.add(sock.getsockname()[0])
    except OSError:
        pass
    finally:
        if sock is not None:
            sock.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith(("127.", "169.254.")))
