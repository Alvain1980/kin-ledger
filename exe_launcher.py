r"""KinLedger — launcher для single-file Windows exe (PyInstaller --onefile).

Почему отдельный файл: run.py/app.py не изменяются (правило упаковки).

Главная ловушка --onefile: __file__ frozen-модуля лежит во временном
каталоге sys._MEIPASS, который удаляется при выходе приложения.
familytree.config вычисляет PROJECT_ROOT от __file__, поэтому дефолтный
DATA_DIR оказался бы в _MEIPASS/data — данные пользователя пропадали бы
при каждом перезапуске.

Лечение: ДО любого импорта familytree.* выставляем FAMILYTREE_DATA_DIR на
персистентную writable-папку %APPDATA%\KinLedger (config.py читает эту env
при импорте). Тогда DB/media/token живут в AppData и переживают рестарты.

Запуск: uvicorn стартует в отдельном потоке, app-ОБЪЕКТ передаётся напрямую
(не import-string — никаких проблем frozen/multiprocessing). Главный поток
ждёт открытия порта (поллинг socket), затем открывает браузер и join'ит
поток сервера. Ctrl+C — мягкая остановка (server.should_exit); uvicorn не
ставит signal-обработчики вне главного потока (проверено по исходникам
uvicorn.Server.capture_signals), так что KeyboardInterrupt ловим сами.
Закрытие окна консоли — мгновенное завершение процесса (SQLite пишет
данные per-request, персистентность не зависит от clean shutdown).

KINLEDGER_NO_BROWSER=1 — не открывать браузер (для headless-тестов).

Release-mode (по требованию владельца): uvicorn запускается с access_log=False
и log_level="warning" — никакого потока "INFO: GET /api/... 200" на каждый
запрос. FastMCP.__init__ вызывает configure_logging(INFO) (root получает
RichHandler на INFO), поэтому после импорта приложения root-logger понижается
до WARNING: консоль показывает только баннер launcher'а и ошибки.
reload/debug нигде не включаются.

Конфиг-файл KinLedger.ini (решения владельца 22.12.2026): создаётся
автоматически в DATA_DIR при первом запуске exe (дефолты — активные строки
port/host), читается при каждом старте. Явные env-переменные FAMILYTREE_PORT/
FAMILYTREE_HOST приоритетнее ini (выставляются через setdefault). Режимы
docker/run.py конфиг не используют и не затрагиваются.
"""

import os
import socket
import sys
import time
import webbrowser

# Перенаправленный вывод (pipe/файл): интерпретатор внутри frozen exe
# игнорирует PYTHONIOENCODING/PYTHONUTF8 (проверено эмпирически), поэтому
# stdout откатывается на кодировку системной локали (cp1251 на ru-Windows).
# Реальная консоль — отдельный путь CPython (WriteConsoleW), кодировка там
# не важна, поэтому реконфигурируем ТОЛЬКО не-tty потоки (pipe/редирект).
for _stream in (sys.stdout, sys.stderr):
    if not _stream.isatty():
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def _pause_if_console() -> None:
    """Двойной клик по exe: консоль не должна закрыться раньше, чем прочтут ошибку."""
    try:
        if sys.stdin is not None and sys.stdin.isatty():
            input("\nPress Enter to exit...")
    except (EOFError, OSError):
        pass


# ---------------------------------------------------------------------------
# 1) Персистентный каталог данных — ДО импорта familytree.* (config.py
#    резолвит FAMILYTREE_DATA_DIR в момент импорта).
# ---------------------------------------------------------------------------


def _default_data_dir() -> str:
    r"""Персистентный каталог пользовательских данных: %APPDATA%\KinLedger."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
        return os.path.join(base, "KinLedger")
    return os.path.join(os.path.expanduser("~"), ".kinledger")


DATA_DIR = os.environ.get("FAMILYTREE_DATA_DIR") or _default_data_dir()
os.environ.setdefault("FAMILYTREE_DATA_DIR", DATA_DIR)
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    # Не вставляем str(exc): там OS-strerror на языке системы (например ru-Windows),
    # а консоль релизного exe должна быть чисто английской. Путь и так виден —
    # этого достаточно, чтобы понять, какой каталог не создался.
    print(
        f"[Kin Ledger] ERROR: cannot create data directory: {DATA_DIR}\n"
        "[Kin Ledger] Check that the path is valid and writable, "
        "or set the FAMILYTREE_DATA_DIR environment variable.",
        file=sys.stderr,
        flush=True,
    )
    _pause_if_console()
    raise SystemExit(1)

# ---------------------------------------------------------------------------
# 1b) KinLedger.ini — конфиг exe (решения владельца 22.12.2026): создаётся
#     автоматически при первом запуске, дефолты — активными строками.
#     Дефолтный порт exe-режима — 8888 (режим docker/run.py оставляет
#     стандартные 8770 через FAMILYTREE_PORT).
#     Env-переменные ПРИОРИТЕТНЕЕ ini: выставляем через setdefault, чтобы
#     явно заданный FAMILYTREE_PORT/HOST не перебивался значением из файла.
# ---------------------------------------------------------------------------

INI_PATH = os.path.join(DATA_DIR, "KinLedger.ini")

# exe-режим: глушим print из seed.py («seeded demo family» на первом запуске),
# чтобы консоль релизного exe состояла только из баннера launcher'а.
# Флаг выставляется ТОЛЬКО ланчером — docker/run.py его не знают и работают как раньше.
os.environ.setdefault("KINLEDGER_QUIET_SEED", "1")

if not os.path.exists(INI_PATH):
    try:
        with open(INI_PATH, "w", encoding="utf-8") as _fh:
            _fh.write("# KinLedger server settings.\n")
            _fh.write("port=8888\n")
            _fh.write("host=127.0.0.1\n")
    except OSError:
        pass  # не удалось создать — работаем с env/дефолтами config


def _read_ini(path: str) -> dict[str, str]:
    """Ручной парсинг key=value: пустые строки и #/;-комментарии пропускаются,
    ключи регистронезависимы, значение — всё после первого '='. Фильтрацию
    известных ключей делает вызывающий."""
    values: dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#") or line.startswith(";"):
                    continue
                key, sep, value = line.partition("=")
                if not sep:
                    continue
                values[key.strip().lower()] = value.strip()
    except OSError:
        pass
    return values


_ini = _read_ini(INI_PATH)
_port_raw = _ini.get("port")
if _port_raw is not None:
    try:
        os.environ.setdefault("FAMILYTREE_PORT", str(int(_port_raw)))
    except ValueError:
        print(
            f"[Kin Ledger] WARN: invalid port in {INI_PATH}: "
            f"'{_port_raw}' — ignoring.",
            flush=True,
        )
_host_raw = _ini.get("host")
if _host_raw:
    os.environ.setdefault("FAMILYTREE_HOST", _host_raw)

# ---------------------------------------------------------------------------
# 2) Импорт приложения — только после выставления env.
# ---------------------------------------------------------------------------

import logging
import threading

import uvicorn

from familytree import config
from familytree.app import app

# FastMCP.__init__ (вызывается при импорте app) запускает configure_logging(INFO):
# root получает RichHandler и уровень INFO. Для release-режима понижаем root до
# WARNING — консоль показывает только баннер launcher'а и ошибки (uvicorn-error
# у нас и так WARNING через log_level="warning", а ERROR о занятом порту
# пробьётся).
logging.getLogger().setLevel(logging.WARNING)

HOST = config.HOST
PORT = config.PORT
URL = f"http://{HOST}:{PORT}"

READY_TIMEOUT = 60.0  # сек: сколько ждём готовности сервера
POLL_INTERVAL = 0.25  # сек: шаг поллинга порта


def _port_is_open(host: str, port: int) -> bool:
    """TCP-коннект к порту: сервер реально принимает соединения."""
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _wait_until_ready(host: str, port: int, thread: threading.Thread) -> bool:
    """Ждём, пока порт откроется; серверный поток умер — старт провалился.

    Порт мог открыть ЧУЖОЙ слушатель (вторая копия exe при занятом порту):
    после «открытия» порта даём нашей bind-ошибке проявиться (поток успевает
    умереть) и только потом объявляем готовность — иначе баннер «Запущен»
    печатался бы до ERROR о занятом порту.
    """
    deadline = time.monotonic() + READY_TIMEOUT
    while time.monotonic() < deadline:
        if not thread.is_alive():
            return False
        if _port_is_open(host, port):
            time.sleep(POLL_INTERVAL + 0.1)  # grace: bind-error проявляется быстро
            return thread.is_alive()
        time.sleep(POLL_INTERVAL)
    return False


def _print_port_busy() -> None:
    """Порт занят чужим приложением: дружелюбный английский намёк с путём к ini."""
    print(
        f"[Kin Ledger] Port {PORT} is already in use by another application — "
        "the server was not started.\n"
        "[Kin Ledger] Pick a free port in the settings file:\n"
        f"[Kin Ledger]     {INI_PATH}\n"
        "[Kin Ledger] Example: port=8890. Restart KinLedger.exe after editing it.",
        flush=True,
    )


def main() -> None:
    print(f"[Kin Ledger] Data directory: {DATA_DIR}", flush=True)

    # Порт занят чужим приложением — не запускаем сервер, иначе uvicorn напечатал бы
    # свою bind-ошибку (сообщение ОС на языке системы) в консоль.
    if _port_is_open(HOST, PORT):
        _print_port_busy()
        _pause_if_console()
        raise SystemExit(1)

    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=HOST,
            port=PORT,
            log_level="warning",
            access_log=False,
        )
    )
    thread = threading.Thread(target=server.run, name="uvicorn-server", daemon=True)
    thread.start()

    if not _wait_until_ready(HOST, PORT, thread):
        server.should_exit = True
        thread.join(timeout=5)
        if _port_is_open(HOST, PORT):
            _print_port_busy()
        else:
            print(
                "[Kin Ledger] ERROR: the server did not become ready (is the port taken? "
                f"check with: netstat -ano | findstr :{PORT}).",
                flush=True,
            )
        _pause_if_console()
        raise SystemExit(1)

    print(f"[Kin Ledger] Running → {URL}", flush=True)
    print("[Kin Ledger] Close this window to stop the server.", flush=True)

    if os.environ.get("KINLEDGER_NO_BROWSER"):
        print(
            "[Kin Ledger] Browser was not opened (KINLEDGER_NO_BROWSER). "
            f"Open it manually: {URL}",
            flush=True,
        )
    else:
        webbrowser.open(URL)

    # Ждём завершения серверного потока; Ctrl+C — мягкая остановка.
    graceful = False
    try:
        while thread.is_alive():
            thread.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\n[Kin Ledger] Ctrl+C — graceful shutdown...", flush=True)
        server.should_exit = True
        thread.join(timeout=10)
        if thread.is_alive():
            print("[Kin Ledger] The server did not stop within 10s — forcing exit.", flush=True)
        graceful = True

    if not graceful and not thread.is_alive():
        # Поток умер сам (например, порт уже занят — uvicorn напечатал ERROR).
        print("[Kin Ledger] The server thread has exited — see the log above for the reason.", flush=True)
        _pause_if_console()
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except SystemExit:
        raise
    except Exception:
        import traceback

        traceback.print_exc()
        _pause_if_console()
        raise SystemExit(1)