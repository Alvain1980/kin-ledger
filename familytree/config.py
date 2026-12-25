"""Пути и настройки FamilyTree.

Все данные живут под PROJECT_ROOT/data/: БД (метаданные) и медиа-файлы.
Порт по умолчанию 8770, override — env KINLEDGER_PORT (legacy-алиас
FAMILYTREE_PORT). Каталог данных можно переопределить env KINLEDGER_DATA_DIR
(legacy-алиас FAMILYTREE_DATA_DIR; используется smoke-тестом для изоляции;
по умолчанию — <project>/data).

Сетевой доступ (дельта 21.12.2026): HOST — env KINLEDGER_HOST (legacy
FAMILYTREE_HOST), дефолт 127.0.0.1. Хост вне (127.0.0.1, localhost, ::1) = network-режим: для
сетевых запросов требуется bearer-токен (см. familytree/auth.py).

Живой токен (дельта 22.12.2026): presence токена (env KINLEDGER_TOKEN /
legacy FAMILYTREE_TOKEN или файл <DATA_DIR>/token) включает auth на ВСЕХ
поверхностях, включая
localhost. TokenProvider определяет актуальный токен на каждый запрос
(env → файл, кэш по mtime+size) — генерация/ротация/удаление ключа через
настройки (REST /api/auth/token) действует сразу, без рестарта.
"""

import os
import secrets
import socket
from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent


def _env(name: str, default: str = "") -> str:
    """Двухуровневый поиск env-переменной (переименование 23.12.2026).

    KINLEDGER_<name> приоритетнее legacy-алиаса FAMILYTREE_<name>: публичный
    релиз v0.1.0 зафиксировал старые имена в Dockerfile/compose/README, поэтому
    FAMILYTREE_* остаётся поддержанным алиасом. Пустое значение = не задано
    (переход к следующему уровню); оба пусты → default.
    """
    for prefix in ("KINLEDGER", "FAMILYTREE"):
        value = os.environ.get(f"{prefix}_{name}")
        if value:
            return value
    return default


DATA_DIR: Path = Path(_env("DATA_DIR", str(PROJECT_ROOT / "data"))).resolve()

MEDIA_DIR: Path = DATA_DIR / "media"
# Имя файла БД переименовано 24.12.2026 (familytree.db → kinledger.db).
# Установки v0.1.0–0.2.0 хранят данные в <DATA_DIR>/familytree.db: db.py при
# первой инициализации переименовывает legacy-файл в актуальное имя
# (LEGACY_DB_NAME), данные сохраняются (см. _rename_legacy_db).
DB_PATH: Path = DATA_DIR / "kinledger.db"
LEGACY_DB_NAME = "familytree.db"
TOKEN_FILE: Path = DATA_DIR / "token"
FRONTEND_DIR: Path = PROJECT_ROOT / "frontend-react" / "dist"

# Хост binds: env KINLEDGER_HOST (legacy FAMILYTREE_HOST), дефолт —
# локальный (семейное приложение).
HOST: str = _env("HOST", "127.0.0.1")
# P2-8 (ревью 25.12.2026): мусорное значение порта не роняет импорт —
# фолбэк на дефолт 8770 + предупреждение. exe_launcher валидирует порт из
# ini; env-значение (KINLEDGER_PORT/FAMILYTREE_PORT) раньше проходило как
# есть: «abc» → ValueError на старте.
_raw_port = _env("PORT", "8770")
try:
    PORT: int = int(_raw_port)
except ValueError:
    print(f"[Kin Ledger] WARN: invalid KINLEDGER_PORT '{_raw_port}' — using 8770.", flush=True)
    PORT = 8770

# Сетевой режим: binds-адрес не локальный. auth_required — авторизация
# включена в рантайме: задан env-токен ЛИБО сеть (тогда токен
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


def env_token() -> str | None:
    """Env KINLEDGER_TOKEN (или legacy FAMILYTREE_TOKEN), если задан
    (непустой после strip); иначе None."""
    for prefix in ("KINLEDGER", "FAMILYTREE"):
        value = os.environ.get(f"{prefix}_TOKEN", "").strip()
        if value:
            return value
    return None


def new_token() -> str:
    """Новый bearer-токен (secrets.token_urlsafe(24), формат автогена)."""
    return secrets.token_urlsafe(24)


def write_token_file(token: str) -> None:
    """Записать токен в <DATA_DIR>/token (перетирает старый = ротация).

    Атомарно: temp-файл + os.replace (атомарен и на Windows). Обычный
    write_text усёкает файл прежде, чем запишет новое — запрос, заглянувший
    в это окно при ротации, увидел бы пустой файл и (presence-семантика:
    пустой = нет токена) прошёл бы без аутентификации.
    """
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = TOKEN_FILE.with_name(TOKEN_FILE.name + ".tmp")
    tmp.write_text(token, encoding="utf-8")
    os.replace(tmp, TOKEN_FILE)


def delete_token_file() -> None:
    """Удалить файл токена, если он есть (нет файла / гонка — тихо)."""
    try:
        TOKEN_FILE.unlink()
    except OSError:
        pass


def print_token_notice(reason: str) -> None:
    """Печать ключа в консоль — единый стиль с network-автогеном."""
    print(f"[Kin Ledger] {reason}", flush=True)
    print(
        f"[Kin Ledger] Ключ доступа лежит в {TOKEN_FILE} — это bearer-ключ для "
        "Web UI, REST /api/* и MCP /mcp (заголовок Authorization: Bearer <token>). "
        "Не публикуйте его.",
        flush=True,
    )


class TokenProvider:
    """Актуальный bearer-токен на каждый запрос (живой auth, 22.12.2026).

    resolve(): env KINLEDGER_TOKEN (legacy FAMILYTREE_TOKEN) приоритетнее
    → иначе файл
    <DATA_DIR>/token (есть → используется; нет/пустой → None = auth выключен).
    Кэш по (mtime_ns, size): файл перечитывается только при изменении,
    иначе stat на каждый запрос (дешевле чтения; SQLite уже per-request).

    Отличие от resolve_token (стартовый резолв): здесь файл токена
    учитывается ВСЕГДА, не только в network-режиме — presence файла =
    auth везде, включая localhost (решение владельца 21.12.2026, дельта
    генерации ключа через настройки 22.12.2026).
    """

    def __init__(self) -> None:
        self._cache_key: tuple[int, int] | None = None
        self._cache_token: str | None = None

    def _file_token(self) -> str | None:
        try:
            st = TOKEN_FILE.stat()
        except OSError:
            self._cache_key = None
            self._cache_token = None
            return None
        key = (st.st_mtime_ns, st.st_size)
        if self._cache_key == key:
            return self._cache_token
        value = _token_file_reuse()
        self._cache_key = key
        self._cache_token = value
        return value

    def current(self) -> tuple[str | None, str | None]:
        """(токен, источник): источник — 'env', 'file' или None."""
        env = env_token()
        if env:
            return env, "env"
        file_token = self._file_token()
        if file_token:
            return file_token, "file"
        return None, None


def resolve_token(*, network: bool) -> str | None:
    """Резолв единого bearer-токена по правилам владельца (21.12.2026).

    - env KINLEDGER_TOKEN (legacy FAMILYTREE_TOKEN) приоритетный: задан
      (непустой) → используется как есть, файл не читается и не пишется;
    - network и env пуст → файл <DATA_DIR>/token: есть → переиспользуем; нет
      → secrets.token_urlsafe(24), запись в файл и печать в консоль с
      предупреждением;
    - localhost и env пуст → None = auth выключен (как до security-слоя);
      файл токена при этом игнорируется (живой учёт файла — за
      TokenProvider: presence файла включает auth на каждом запросе).
    """
    env = env_token()
    if env:
        return env
    if not network:
        return None
    existing = _token_file_reuse()
    if existing:
        return existing
    token = new_token()
    write_token_file(token)
    print_token_notice("network-режим: сгенерирован токен доступа.")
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
