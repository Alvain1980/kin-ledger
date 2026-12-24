r"""KinLedger — launcher для single-file Windows exe (PyInstaller --onefile).

Почему отдельный файл: run.py/app.py не изменяются (правило упаковки).

Главная ловушка --onefile: __file__ frozen-модуля лежит во временном
каталоге sys._MEIPASS, который удаляется при выходе приложения.
familytree.config вычисляет PROJECT_ROOT от __file__, поэтому дефолтный
DATA_DIR оказался бы в _MEIPASS/data — данные пользователя пропадали бы
при каждом перезапуске.

Лечение: ДО любого импорта familytree.* выставляем KINLEDGER_DATA_DIR
(legacy-алиас FAMILYTREE_DATA_DIR) на персистентную writable-папку
%APPDATA%\KinLedger (config.py читает эту env при импорте). Тогда DB/media/token живут в AppData и переживают рестарты.

Запуск: uvicorn стартует в отдельном потоке, app-ОБЪЕКТ передаётся напрямую
(не import-string — никаких проблем frozen/multiprocessing). Главный поток
ждёт готовности сервера (HTTP-проба /api/meta — W2), затем открывает браузер
и join'ит поток сервера. Ctrl+C — мягкая остановка (server.should_exit); uvicorn не
ставит signal-обработчики вне главного потока (проверено по исходникам
uvicorn.Server.capture_signals), так что KeyboardInterrupt ловим сами.
Закрытие окна консоли — мгновенное завершение процесса (SQLite пишет
данные per-request, персистентность не зависит от clean shutdown).

main() разобран на именованные этапы (W2, 23.12.2026 — подготовка к W3
desktop-окну, план #1953): start_server → wait_until_http_ready
(HTTP-проба /api/meta, не только TCP-порт) → dispatch_ui (матрица режимов W3:
window — pywebview-окно, browser — системный браузер, server — headless
KINLEDGER_NO_BROWSER) → ожидание потока сервера / Ctrl+C (stop_server).
show_fatal_error — единственная точка фатальных ошибок запуска (W4: MessageBox
в windowed-режиме, консоль + пауза иначе).

W4 (устойчивость к бессонному режиму, план #1953): все сообщения launcher'а
идут через _log — DATA_DIR/launcher.log (+flush) и консоль только при наличии
stdout (pythonw/--windowed: stdout=None). Top-level обработчик main_guarded:
трейс фатальной ошибки → launcher.log → короткий MessageBox → exit 1;
Ctrl+C остаётся graceful (W2), не фатал. В windowed-режиме сторонние логи
(uvicorn/familytree) дублируются FileHandler'ом в launcher.log (risk-watch).

W5 (single instance, план #1953): вторая копия приложения не поднимает второй
сервер/окно. _acquire_single_instance (первый этап main()) создаёт именованный
сессионный мьютекс Local\... через ctypes: CreateMutexW не падает на
существующем мьютексе — признак «уже запущено» это GetLastError() == 183
(ERROR_ALREADY_EXISTS). Заблокированная копия: дружелюбное сообщение (не
«unexpected error») и exit 0 (graceful); не-Windows (нет windll) — проверку
пропускаем. Проверка port-busy (_port_busy_message) сохранена для случая
«порт занят ТРЕТЬИМ приложением»; мьютекс ловит случай «первая копия ещё
стартует» (порт ещё не забинден, но приложение уже работает).

W8 (browser fallback при сбое окна): ВЕСЬ GUI-путь run_desktop_window
(import webview → create_window → start) покрыт обработкой. Ошибка GUI
(Exception) НЕ роняет launcher: работающий backend продолжает жить
(stop_server не вызывается), автоматически открывается системный браузер
(run_browser_fallback, путь W2); dispatch_ui в этом случае возвращает
False — main() ждёт поток сервера (browser-семантика). Если упал сам
fallback — исключение пробрасывается (main_guarded → FATAL).

W9 (жизненный цикл browser-режима, ревью W8): два фикса. (1) Ctrl+C /
SystemExit во время открытого desktop-окна ловятся в run_desktop_window
(ТОЛЬКО чтобы мягко остановить сервер и пробросить дальше — graceful
W2); ранее KeyboardInterrupt пролетал мимо вызова dispatch_ui в main()
(тот вне try/except KeyboardInterrupt) и серверный поток обрывался
на полёте без should_exit. (2) browser-режим и W8-fallback в windowed
EXE не имели способа остановить приложение: нет консоли (Ctrl+C
невозможен), окна нет, закрытие вкладки сервер не останавливает,
перезапуск блокирует single-instance мьютекс. main() показывает
нативный диалог выхода (show_browser_exit_dialog: MessageBox OK →
stop_server). НЕ показывается в server-режиме (KINLEDGER_NO_BROWSER —
CI-смоук убивает процесс извне, зависший MessageBox сломал бы его) и в
консольном режиме (там работает Ctrl+C). Баннер запуска mode-aware:
маркер «Close this window to stop the server.» остаётся ДОСЛОВНО только
в window/server-режимах — lifecycle-контракт ci_smoke; fallback внутри
run_desktop_window дописывает в лог корректирующую строку.

KINLEDGER_NO_BROWSER=1 — не открывать браузер (для headless-тестов).

Release-mode (по требованию владельца): uvicorn запускается с access_log=False
и log_level="warning" — никакого потока "INFO: GET /api/... 200" на каждый
запрос. FastMCP.__init__ вызывает configure_logging(INFO) (root получает
RichHandler на INFO), поэтому после импорта приложения root-logger понижается
до WARNING: консоль показывает только баннер launcher'а и ошибки.
reload/debug нигде не включаются.

Конфиг-файл KinLedger.ini (решения владельца 22.12.2026): создаётся
автоматически в DATA_DIR при первом запуске exe (дефолты — активные строки
port/host), читается при каждом старте. Явные env-переменные KINLEDGER_PORT/
KINLEDGER_HOST (или legacy FAMILYTREE_PORT/FAMILYTREE_HOST) приоритетнее ini
(см. _ini_or_env). Режимы docker/run.py конфиг не используют и не затрагиваются.
"""

import ctypes
import os
import socket
import sys
import time
import traceback
from pathlib import Path
import urllib.error
import urllib.request
import webbrowser

# Перенаправленный вывод (pipe/файл): интерпретатор внутри frozen exe
# игнорирует PYTHONIOENCODING/PYTHONUTF8 (проверено эмпирически), поэтому
# stdout откатывается на кодировку системной локали (cp1251 на ru-Windows).
# Реальная консоль — отдельный путь CPython (WriteConsoleW), кодировка там
# не важна, поэтому реконфигурируем ТОЛЬКО не-tty потоки (pipe/редирект).
# W4: в windowed-режиме (pythonw/--windowed) sys.stdout/sys.stderr — None:
# isatty() бросил бы AttributeError ещё на импорте, поэтому пропуск None
# (проверено эмпирически: print при stdout=None молча не делает ничего,
# а вот None.isatty() — AttributeError).
for _stream in (sys.stdout, sys.stderr):
    if _stream is None:
        continue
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
#    резолвит KINLEDGER_DATA_DIR / legacy FAMILYTREE_DATA_DIR в момент импорта).
# ---------------------------------------------------------------------------


def _default_data_dir() -> str:
    r"""Персистентный каталог пользовательских данных: %APPDATA%\KinLedger."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.join(
            os.path.expanduser("~"), "AppData", "Roaming"
        )
        return os.path.join(base, "KinLedger")
    return os.path.join(os.path.expanduser("~"), ".kinledger")


DATA_DIR = (
    os.environ.get("KINLEDGER_DATA_DIR")
    or os.environ.get("FAMILYTREE_DATA_DIR")
    or _default_data_dir()
)
os.environ.setdefault("KINLEDGER_DATA_DIR", DATA_DIR)

# W4 (пункт 1): лог launcher'а — ВНУТРИ активного DATA_DIR (KINLEDGER_DATA_DIR),
# не захардкоженный %APPDATA%\KinLedger: изолированные прогоны (тесты/CI/qa)
# не трогают прод-каталог (урок W1-инцидента #2006). В проде дефолт даст
# %APPDATA%\KinLedger\launcher.log.
LOG_PATH = os.path.join(DATA_DIR, "launcher.log")


def _log(msg: str) -> None:
    """Дописать msg в DATA_DIR/launcher.log (+flush) и напечатать в консоль.

    Консольный print — только если sys.stdout is not None: в windowed-режиме
    (pythonw/--windowed, W6) stdout=None, а print() в никуда молча уходит;
    явный guard не полагается на это молчание. Ошибка записи лога не роняет
    launcher (например, каталог DATA_DIR не создался).
    """
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(msg + "\n")
    except OSError:
        pass
    if sys.stdout is not None:
        # Консольное эхо — best-effort и НЕ должно ронять launcher: в frozen
        # windowed exe при перенаправленном/non-tty stdio stdout может остаться
        # на legacy-кодировке (cp1251 на ru-Windows) — модульный reconfigure-
        # блок (начало файла) там молча не применяется, и print не-ASCII
        # сообщения («→» в баннере «Running → …») бросает UnicodeEncodeError.
        # Это случалось в CI уже ПОСЛЕ того, как сервер отдал HTTP 200
        # (FATAL + exit 1 на рабочем сервере). Само сообщение надёжно записано
        # в launcher.log (UTF-8) выше — диагностика не теряется.
        # Tuple: ValueError покрывает UnicodeEncodeError (подкласс) и print в
        # закрытый поток; OSError — сломанный пайп / закрытый дескриптор.
        try:
            print(msg, flush=True)
        except (ValueError, OSError):
            pass


try:
    os.makedirs(DATA_DIR, exist_ok=True)
except OSError:
    # Не вставляем str(exc): там OS-strerror на языке системы (например ru-Windows),
    # а консоль релизного exe должна быть чисто английской. Путь и так виден —
    # этого достаточно, чтобы понять, какой каталог не создался.
    # W4: через _log — в windowed-режиме консольного потока нет (запись в
    # launcher.log тоже молча отвалится: каталог не создан).
    _log(
        f"[Kin Ledger] ERROR: cannot create data directory: {DATA_DIR}\n"
        "[Kin Ledger] Check that the path is valid and writable, "
        "or set the KINLEDGER_DATA_DIR environment variable."
    )
    _pause_if_console()
    raise SystemExit(1)

# ---------------------------------------------------------------------------
# 1b) KinLedger.ini — конфиг exe (решения владельца 22.12.2026): создаётся
#     автоматически при первом запуске, дефолты — активными строками.
#     Дефолтный порт exe-режима — 8888 (режим docker/run.py оставляет
#     стандартные 8770 через KINLEDGER_PORT).
#     Env-переменные ПРИОРИТЕТНЕЕ ini: KINLEDGER_* выставляется через setdefault,
#     а FAMILYTREE_* (legacy-алиас) учитывается в _ini_or_env — явно заданная
#     env-переменная любого из двух имён не перебивается значением из файла.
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


def _ini_or_env(new_name: str, legacy_name: str, value: str) -> None:
    """Выставить значение из ini, только если пользователь явно не задал ни
    новое имя env, ни legacy-алиас: plain setdefault нового имени затёр бы
    приоритет legacy-env над ini (порядок KINLEDGER_* > FAMILYTREE_* > ini —
    как в familytree/config.py)."""
    if new_name not in os.environ and legacy_name not in os.environ:
        os.environ[new_name] = value


_port_raw = _ini.get("port")
if _port_raw is not None:
    try:
        _ini_or_env("KINLEDGER_PORT", "FAMILYTREE_PORT", str(int(_port_raw)))
    except ValueError:
        _log(
            f"[Kin Ledger] WARN: invalid port in {INI_PATH}: "
            f"'{_port_raw}' — ignoring."
        )
_host_raw = _ini.get("host")
if _host_raw:
    _ini_or_env("KINLEDGER_HOST", "FAMILYTREE_HOST", _host_raw)

# ---------------------------------------------------------------------------
# 2) Импорт приложения — только после выставления env.
# ---------------------------------------------------------------------------

import logging
import threading

import uvicorn

from familytree import backup, config
from familytree.app import app


def _install_windowless_file_log() -> None:
    """W4 (пункт 4, risk-watch): windowed-режим — FileHandler в launcher.log.

    uvicorn/FastMCP настраивают StreamHandler/RichHandler на sys.stdout/stderr
    в момент создания; под pythonw они могут быть None — сторонние логи исчезают
    в пустоту. FileHandler на root-логгере ловит всё в launcher.log (когда
    консольного потока нет). Реальный риск для W6 — проверить на целевой машине.

    Fail-open: launcher.log может быть не открываем (по пути КАТАЛОГ / нет прав)
    — НЕ падаем (вызов на уровне ИМПОРТА, задолго до main_guarded), сообщаем
    через _log и работаем без file-handler'а.
    """
    try:
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
        )
        logging.getLogger().addHandler(handler)
    except OSError:
        # Best-effort (семантика _log): ошибка лога не роняет launcher. Текст
        # заметки — на английском (конвенция релизной консоли, см. комментарий
        # у создания DATA_DIR).
        _log("[Kin Ledger] NOTE: file logging unavailable: launcher.log not writable")


# FastMCP.__init__ (вызывается при импорте app) запускает configure_logging(INFO):
# root получает RichHandler и уровень INFO. Для release-режима понижаем root до
# WARNING — консоль показывает только баннер launcher'а и ошибки (uvicorn-error
# у нас и так WARNING через log_level="warning", а ERROR о занятом порту
# пробьётся).
logging.getLogger().setLevel(logging.WARNING)

# W4 risk-watch: в windowed-режиме консольного потока нет — дублируем сторонние
# логи (uvicorn/familytree) в launcher.log (минимальный фикс, пункт 4).
if sys.stdout is None or sys.stderr is None:
    _install_windowless_file_log()

HOST = config.HOST
PORT = config.PORT
URL = f"http://{HOST}:{PORT}"

READY_TIMEOUT = 60.0  # сек: сколько ждём готовности сервера
POLL_INTERVAL = 0.25  # сек: шаг поллинга
HTTP_PROBE_TIMEOUT = 1.0  # сек: таймаут одной HTTP-пробы /api/meta

# Desktop-окно (W3, план #1953): размеры — решение владельца 23.12.2026.
WINDOW_TITLE = "Kin Ledger"  # конвенция баннера launcher'а («[Kin Ledger] ...»)
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 850
WINDOW_MIN_SIZE = (900, 600)
# Персистентные cookies/localStorage — ВНУТРИ DATA_DIR (переживают рестарт):
# pywebview 6.2.1 start(private_mode=False, storage_path=...).
STORAGE_DIR_NAME = "webview-storage"


def _port_is_open(host: str, port: int) -> bool:
    """TCP-коннект к порту: сервер реально принимает соединения."""
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def _http_ok(host: str, port: int, path: str = "/api/meta") -> bool:
    """HTTP-проба: сервер отвечает 200 на GET <path>.

    /api/meta публичен под auth-обёрткой (app.py) — отдаёт
    {network_mode, auth_required} без токена. Ждём HTTP-ответ, а не просто
    открытый TCP-порт: готовность подтверждает сам Kin Ledger, а не чужой
    слушатель на порту (W2 — внутреннее улучшение).
    """
    try:
        req = urllib.request.Request(f"http://{host}:{port}{path}", method="GET")
        with urllib.request.urlopen(req, timeout=HTTP_PROBE_TIMEOUT) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ---------------------------------------------------------------------------
# 3) Этапы main() (W2 — подготовка к W3 desktop-окну, план #1953).
# ---------------------------------------------------------------------------


def start_server(app, host: str, port: int) -> tuple[uvicorn.Server, threading.Thread]:
    """Этап: запуск Uvicorn в отдельном потоке.

    app-объект передаётся напрямую (не import-string — никаких проблем
    frozen/multiprocessing). Release-режим: access_log=False,
    log_level="warning".
    """
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            log_level="warning",
            access_log=False,
            # W6-фикс (блокер windowed-смоука): дефолтный LOGGING_CONFIG uvicorn
            # → ColoredFormatter.__init__ зовёт sys.stdout.isatty() без guard →
            # AttributeError при stdout=None (windowed) → ValueError "Unable to
            # configure formatter 'default'" — сервер не поднимался вовсе.
            # log_config=None пропускает dictConfig, но configure_logging()
            # применяет log_level и access_log=False НЕЗАВИСИМО от log_config
            # (uvicorn/config.py:398-407 — проверено по исходникам и эмпирически).
            # Диагностика launcher'а уже идёт через _log→launcher.log; W4 root
            # FileHandler подхватывает uvicorn/familytree-логи под pythonw; при
            # log_level=warning/access_log=False uvicorn INFO-логи не пишет в
            # любом случае.
            log_config=None,
        )
    )
    thread = threading.Thread(target=server.run, name="uvicorn-server", daemon=True)
    thread.start()
    return server, thread


def wait_until_http_ready(
    host: str, port: int, thread: threading.Thread, path: str = "/api/meta"
) -> bool:
    """Этап готовности сервера: HTTP-проба /api/meta (не только TCP-порт).

    Ждём, пока Kin Ledger сам ответит (см. _http_ok); серверный поток умер —
    старт провалился.

    Порт мог открыть ЧУЖОЙ слушатель (вторая копия exe при занятом порту):
    после «готовности» даём нашей bind-ошибке проявиться (поток успевает
    умереть) и только потом объявляем готовность — иначе баннер «Запущен»
    печатался бы до ERROR о занятом порту.
    """
    deadline = time.monotonic() + READY_TIMEOUT
    while time.monotonic() < deadline:
        if not thread.is_alive():
            return False
        if _port_is_open(host, port) and _http_ok(host, port, path):
            time.sleep(POLL_INTERVAL + 0.1)  # grace: bind-error проявляется быстро
            return thread.is_alive()
        time.sleep(POLL_INTERVAL)
    return False


def stop_server(server: uvicorn.Server, thread: threading.Thread, timeout: float = 10.0) -> bool:
    """Этап: мягкая остановка сервера (should_exit + join).

    Возвращает True, если поток завершился за отведённое время.
    """
    server.should_exit = True
    thread.join(timeout=timeout)
    return not thread.is_alive()


def run_browser_fallback(url: str) -> None:
    """Этап: открыть системный браузер (путь W2; W8 — автоматический fallback
    при сбое desktop-окна).

    KINLEDGER_NO_BROWSER=1 — браузер не открывать, напечатать подсказку
    (headless / автоматизированные тесты).
    """
    if os.environ.get("KINLEDGER_NO_BROWSER"):
        _log(
            "[Kin Ledger] Browser was not opened (KINLEDGER_NO_BROWSER). "
            f"Open it manually: {url}"
        )
    else:
        webbrowser.open(url)


class _DesktopJsApi:
    """Мост бэкенд ↔ фронт внутри desktop-окна pywebview (W10, js_api).

    Окно pywebview имеет ОТДЕЛЬНЫЙ localStorage: start(private_mode=False,
    storage_path=DATA_DIR/webview-storage) — профиль внутри DATA_DIR,
    отдельный от системного браузера, поэтому токен, введённый ранее в
    браузере, в desktop-окно не попадает и на первом запуске фронт оставался
    без ключа. Фронт запрашивает актуальный токен через get_token() и
    входит автоматически.

    Безопасность: токен НЕ логируется (ни _log/launcher.log, ни консоль),
    НЕ попадает в URL и HTML — get_token есть in-process мост окно ↔ фронт;
    значение живёт только в памяти страницы и её профиле localStorage.

    Методы НЕ бросают наружу: любая ошибка → None, фронт покажет TokenGate.

    Backup-методы (feat/data-backup, пункт B; additive с feat/import-as-new-
    tree): экспорт/импорт через нативные диалоги pywebview (SAVE/OPEN/
    FOLDER). Импорт разделён на «выбор пути» (backup_pick_archive/
    backup_pick_folder) и «импорт по пути» (backup_import_archive/
    backup_import_folder) — подтверждение в ConfirmDialog делает UI до
    записи в БД. Контракт тот же — методы не бросают наружу, результат —
    dict {"ok": ...} (ошибка → {"ok": False, "error": ...}, отмена диалога
    → {"ok": False, "cancelled": True}).
    """

    # Нативные диалоги (backup, пункт B): create_file_dialog вызывается на
    # объекте окна — run_desktop_window прикрепит окно после create_window.
    # Префикс '_' обязателен: pywebview 6.2.1 (util.get_functions) рекурсивно
    # обходит все публичные не-callable атрибуты js_api — публичный `window`
    # уводил обход в Window → WebView2 COM (AccessibilityObject...) до
    # RecursionError и лавины error-лога (EXE-смоук 0.2.1, 24.12.2026).
    # get_functions пропускает атрибуты с leading '_' — окно невидимо для моста.
    _window = None

    def get_token(self) -> str | None:
        """Актуальный токен сервера; None — если токена нет или ошибка.

        Свежий TokenProvider на каждый вызов (дешёвый, кэш между вызовами
        не нужен): результат совпадает с app.state.token_provider.current()
        сервера — те же env KINLEDGER_TOKEN и тот же файл <DATA_DIR>/token.
        """
        try:
            token, _source = config.TokenProvider().current()
            return token
        except Exception:
            return None

    # -- backup (feat/data-backup, пункт B): нативные диалоги pywebview + сервис backup --
    # pywebview 6.2.1: create_file_dialog(dialog_type, directory, allow_multiple,
    # save_filename, file_types) — возвращает выбранный путь (str), список
    # (allow_multiple=True) или None при отмене диалога пользователем.

    def _pick_path(self, dialog_type, **kwargs):
        """Открыть нативный диалог; пустой результат → None (отмена пользователем)."""
        if self._window is None:
            raise RuntimeError("desktop window is not ready")
        result = self._window.create_file_dialog(dialog_type, **kwargs)
        if not result:
            return None
        if isinstance(result, (list, tuple)):
            result = result[0]
        return str(result) if result else None

    def backup_export(self) -> dict:
        """Экспорт древа: SAVE-диалог → build_export в выбранный файл.

        Успех: {"ok": True, "path": ..., "manifest": {...}};
        отмена: {"ok": False, "cancelled": True};
        ошибка: {"ok": False, "error": "..."} (метод не бросает — контракт класса).
        """
        try:
            import webview

            dest = self._pick_path(
                webview.SAVE_DIALOG,
                directory=DATA_DIR,
                save_filename=backup.default_archive_name(),
                file_types=["Kin Ledger backup (*.kinbackup)"],
            )
            if dest is None:
                return {"ok": False, "cancelled": True}
            manifest = backup.build_export(Path(dest))
            return {"ok": True, "path": dest, "manifest": manifest}
        except Exception as exc:
            _log(f"[Kin Ledger] backup export failed: {exc!r}")
            return {"ok": False, "error": str(exc)}

    def backup_pick_archive(self) -> dict:
        """OPEN-диалог *.kinbackup → путь выбранного архива (без импорта).

        Разделение «выбор → подтверждение UI → импорт» (feat/import-as-new-
        tree): фронт показывает ConfirmDialog с путём и зовёт
        backup_import_archive(path). Успех: {"ok": True, "path": ...};
        отмена: {"ok": False, "cancelled": True}; ошибка: {"ok": False,
        "error": "..."} (метод не бросает — контракт класса).
        """
        try:
            import webview

            dest = self._pick_path(
                webview.OPEN_DIALOG,
                directory=DATA_DIR,
                file_types=["Kin Ledger backup (*.kinbackup)"],
            )
            if dest is None:
                return {"ok": False, "cancelled": True}
            return {"ok": True, "path": dest}
        except Exception as exc:
            _log(f"[Kin Ledger] backup pick (archive) failed: {exc!r}")
            return {"ok": False, "error": str(exc)}

    def backup_pick_folder(self) -> dict:
        """FOLDER-диалог → путь выбранной папки (без импорта); форма та же,
        что у backup_pick_archive."""
        try:
            import webview

            dest = self._pick_path(
                webview.FOLDER_DIALOG,
                directory=DATA_DIR,
            )
            if dest is None:
                return {"ok": False, "cancelled": True}
            return {"ok": True, "path": dest}
        except Exception as exc:
            _log(f"[Kin Ledger] backup pick (folder) failed: {exc!r}")
            return {"ok": False, "error": str(exc)}

    def backup_import_archive(self, path: str = "") -> dict:
        """ADDITIVE-импорт .kinbackup по готовому пути (path — результат
        backup_pick_archive; подтверждение сделал UI).

        Данные цели НЕ заменяются: деревья источника добавляются новыми
        деревьями. Успех: {"ok": True, "trees": ..., "people": ...,
        "families": ..., "media": ..., "needs_restart": False};
        ошибка: {"ok": False, "error": "..."} (метод не бросает).
        """
        try:
            if not path:
                return {"ok": False, "error": "path is empty"}
            result = backup.import_from_archive(Path(path))
            return {"ok": True, **result}
        except Exception as exc:
            _log(f"[Kin Ledger] backup import (archive) failed: {exc!r}")
            return {"ok": False, "error": str(exc)}

    def backup_import_folder(self, path: str = "") -> dict:
        """ADDITIVE-импорт из папки по готовому пути (backup_pick_folder).

        Источник read-only (старая установка не изменяется); форма результата
        та же, что у backup_import_archive.
        """
        try:
            if not path:
                return {"ok": False, "error": "path is empty"}
            result = backup.import_from_folder(Path(path))
            return {"ok": True, **result}
        except Exception as exc:
            _log(f"[Kin Ledger] backup import (folder) failed: {exc!r}")
            return {"ok": False, "error": str(exc)}


def run_desktop_window(url: str, server, thread) -> bool:
    """Этап: desktop-окно через pywebview (W3, план #1953; W8 — browser fallback).

    Блокирующий: webview.start() крутит GUI-цикл и возвращается при закрытии
    окна — тогда сервер останавливается (stop_server) и ждём поток с timeout;
    возврат True = штатный оконный путь.

    W8 (ревью): покрыт ВЕСЬ GUI-путь — import → create_window → start. Ошибка
    GUI (Exception) означает: backend жив, stop_server НЕ вызываем, автоматически
    открываем системный браузер (run_browser_fallback, путь W2) и возвращаем
    False — вызывающий ждёт поток сервера (browser-семантика main()). Исключение
    самого fallback пробрасывается (main_guarded → FATAL).

    W9/P2: KeyboardInterrupt/SystemExit (например, Ctrl+C во время
    webview.start) ловятся ТОЛЬКО чтобы мягко остановить сервер (stop_server)
    и пробросить дальше — graceful-семантика W2. Ранее KI пролетал мимо
    вызова dispatch_ui в main() (тот вне его try/except KeyboardInterrupt) и
    серверный поток обрывался на полёте без should_exit. Микроскопическое
    окно: KI внутри run_browser_fallback (вызывается из except ниже) этой
    клаузулой НЕ покрыт — осознанно, НЕ фиксится.

    Watchdog: серверный поток умер, пока окно открыто — окно уничтожается
    (window.destroy(); на Windows winforms-бэкенд маршалит вызов в UI-поток
    через Control.Invoke), над мёртвым сервером окно не висит.

    Storage: private_mode=False + storage_path внутри DATA_DIR —
    персистентные cookies/localStorage переживают рестарт (параметры
    start() pywebview 6.2.1).

    js_api (W10): _DesktopJsApi с get_token() — автологин первого запуска
    (отдельный профиль окна не знает токен браузера); токен не логируется
    и не передаётся в URL/HTML.
    """
    try:
        import webview  # ленивый импорт: GUI нужен только в оконном режиме

        storage_path = os.path.join(DATA_DIR, STORAGE_DIR_NAME)
        js_api = _DesktopJsApi()
        window = webview.create_window(
            WINDOW_TITLE,
            url,
            width=WINDOW_WIDTH,
            height=WINDOW_HEIGHT,
            min_size=WINDOW_MIN_SIZE,
            js_api=js_api,
        )
        # Нативные backup-диалоги (пункт B): create_file_dialog вызывается на
        # объекте окна — прикрепляем окно к api после создания. Имя '_window'
        # (с подчёркиванием) — чтобы pywebview не обходил окно при генерации
        # JS-моста (util.get_functions рекурсивно идёт по публичным атрибутам).
        js_api._window = window

        stop_watch = threading.Event()

        def _watch_server() -> None:
            # Поток с шагом POLL_INTERVAL: смерть серверного потока → destroy окна.
            while not stop_watch.wait(POLL_INTERVAL):
                if not thread.is_alive():
                    _log(
                        "[Kin Ledger] ERROR: the server thread has exited — closing the window."
                    )
                    try:
                        window.destroy()
                    except Exception:
                        pass
                    return

        watchdog = threading.Thread(target=_watch_server, name="window-watchdog", daemon=True)
        watchdog.start()
        try:
            webview.start(private_mode=False, storage_path=storage_path)
        finally:
            stop_watch.set()
            watchdog.join(timeout=2)
    except (KeyboardInterrupt, SystemExit):
        # W9/P2: Ctrl+C / SystemExit во время открытого окна — dispatch_ui в
        # main() вне его try/except KeyboardInterrupt, KI долетает сюда:
        # мягко останавливаем сервер (should_exit + join), потом ПРОБРАСЫВАЕМ
        # как прежде (main_guarded: KI → exit 0 graceful; SystemExit → его
        # код сохраняется). Сервер не должен умирать на полёте с процессом.
        stop_server(server, thread, timeout=10)
        raise
    except Exception as exc:
        # W8: GUI упал (import / create_window / start) — backend работает,
        # сервер НЕ останавливаем: автоматический системный браузер (путь W2).
        # Если сам fallback бросит — исключение уходит в main_guarded (FATAL).
        _log(
            f"[Kin Ledger] WARNING: desktop window failed ({exc!r}) — "
            "falling back to the system browser."
        )
        run_browser_fallback(url)
        # W9/P1: корректировка window-баннера — приложение теперь работает в
        # браузере, начальный «Close this window...» больше не соответствует.
        _log(
            "[Kin Ledger] Browser mode: the app runs in your system browser — "
            "stop it with Ctrl+C (console) or the exit dialog (windowed)."
        )
        return False

    # Штатный оконный путь: окно закрыто → останавливаем сервер и ждём поток.
    stop_server(server, thread, timeout=10)
    return True


def _ui_mode() -> str:
    """Матрица режимов UI (W3):

    - KINLEDGER_NO_BROWSER=1 → "server": только сервер, ни окна, ни браузера
      (headless CI-smoke, W7); ПРИОРИТЕТНЕЕ FORCE_BROWSER;
    - KINLEDGER_FORCE_BROWSER=1 → "browser": системный браузер (прежнее поведение W2);
    - иначе → "window": desktop-окно pywebview.
    """
    if os.environ.get("KINLEDGER_NO_BROWSER"):
        return "server"
    if os.environ.get("KINLEDGER_FORCE_BROWSER"):
        return "browser"
    return "window"


def dispatch_ui(mode: str, url: str, server, thread) -> bool:
    """Оркестрация UI по матрице режимов.

    Возвращает True, если UI-путь сам останавливает сервер (desktop-окно:
    закрытие окна → stop_server внутри run_desktop_window, поток ожидания
    в main() не нужен); False — сервер продолжает работать и main() ждёт его
    поток: браузерный/серверный путь, а также window-путь с сработавшим W8
    fallback (ошибка GUI → системный браузер, сервер не остановлен UI-путём).
    """
    if mode == "window":
        # W8: True только при штатном завершении оконного пути; при ошибке
        # GUI fallback уже отработал внутри — сервер жив, ждём поток (False).
        return run_desktop_window(url, server, thread)
    if mode == "browser":
        run_browser_fallback(url)
    else:
        # server-only (KINLEDGER_NO_BROWSER=1): ни окна, ни браузера — только
        # сервер; подсказка с URL (семантика W2: браузер не открывать).
        _log(
            f"[Kin Ledger] Headless mode (KINLEDGER_NO_BROWSER). Open it manually: {url}"
        )
    return False


def _message_box(message: str) -> None:
    """Нативный MessageBox MB_ICONERROR|MB_OK (W4, пункт 3); не-Windows — no-op.

    Guard: ctypes.windll есть только на Windows — на других ОС AttributeError
    → только лог (решение W4). Вызывается только из show_fatal_error.
    """
    try:
        # 0x10 = MB_ICONERROR, 0x0 = MB_OK (одна кнопка OK — как в docstring).
        ctypes.windll.user32.MessageBoxW(0, message, WINDOW_TITLE, 0x10)
    except (AttributeError, OSError):
        pass  # не-Windows / нет user32 — только лог


def _message_box_info(message: str) -> None:
    """Нативный MessageBox MB_ICONINFORMATION|MB_OK (W5); не-Windows — no-op.

    Соседняя функция к _message_box (иконка ошибки): «уже запущено» — НЕ ошибка,
    красная иконка сбила бы пользователя с толку. Guard — как в _message_box
    (не-Windows / нет user32 — только лог). Вызывается только из show_already_running.
    """
    try:
        # 0x40 = MB_ICONINFORMATION, 0x0 = MB_OK (MB_ICONERROR здесь неуместен).
        ctypes.windll.user32.MessageBoxW(0, message, WINDOW_TITLE, 0x40)
    except (AttributeError, OSError):
        pass  # не-Windows / нет user32 — только лог


def show_fatal_error(message: str) -> None:
    """Этап: фатальная ошибка запуска — лог + MessageBox (windowed) / консоль + пауза.

    Windowed-режим (pythonw/--windowed, W6): stdout=None — единственная видимая
    реакция пользователя — нативный MessageBox (MB_ICONERROR|MB_OK) + launcher.log;
    пауза no-op (stdin тоже None). Консольный режим: сообщение в консоль + пауза
    (семантика W2 сохранена — диалог не показываем: консоль и так видна).
    show_fatal_error остаётся единственной точкой фатальных ошибок (дизайн W2):
    пути port-busy и «серверный поток умер» уже идут через неё.
    """
    _log(message)
    if sys.stdout is None:
        _message_box(message)
    _pause_if_console()


def show_already_running() -> None:
    """Этап: вторая копия заблокирована мьютексом (W5) — дружелюбно, НЕ фатально.

    В отличие от show_fatal_error (иконка ошибки, exit 1): здесь exit-код 0
    (graceful — «уже запущено» это не ошибка). Режимы: server (KINLEDGER_NO_BROWSER)
    — только лог (headless, ни диалога ни паузы); windowed (stdout=None) —
    информационный MessageBox; консоль — сообщение + пауза. Сообщение — в
    launcher.log всегда (первым делом).
    """
    message = _already_running_message()
    _log(message)
    if os.environ.get("KINLEDGER_NO_BROWSER"):
        return  # headless-режим: лога достаточно
    if sys.stdout is None:
        _message_box_info(message)
    _pause_if_console()


def show_browser_exit_dialog(server, thread) -> None:
    """W9/P1: единственный способ остановить приложение в browser/fallback-
    режиме windowed EXE — нативный MessageBox OK → мягкая остановка сервера.

    В windowed-приложении (stdout=None) нет консоли (Ctrl+C невозможен), нет
    окна, которое можно закрыть, закрытие вкладки браузера сервер НЕ
    останавливает, а перезапуск блокирует single-instance мьютекс — единственный
    выход был бы Диспетчер задач. Диалог: сообщение → launcher.log (ВСЕГДА
    первым делом, паттерн show_already_running) → MessageBox OK → stop_server
    (graceful) → возврат (main завершает процесс).

    KRITIЧНО: НЕ вызывать из server-режима (KINLEDGER_NO_BROWSER) — CI-смоук
    убивает процесс извне, блокирующий MessageBox подвесил бы смоук. Вызывающий
    (main) показывает диалог только при mode != "server" и sys.stdout is None.
    """
    message = (
        "[Kin Ledger] Kin Ledger is running in your browser.\n"
        "[Kin Ledger] Closing the browser tab does not stop the app.\n"
        "[Kin Ledger] Click OK to stop the server and exit."
    )
    _log(message)
    _message_box_info(message)
    stop_server(server, thread, timeout=10)


def _port_busy_message() -> str:
    """Порт занят чужим приложением: дружелюбный английский намёк с путём к ini."""
    return (
        f"[Kin Ledger] Port {PORT} is already in use by another application — "
        "the server was not started.\n"
        "[Kin Ledger] Pick a free port in the settings file:\n"
        f"[Kin Ledger]     {INI_PATH}\n"
        "[Kin Ledger] Example: port=8890. Restart KinLedger.exe after editing it."
    )


def _already_running_message() -> str:
    """Вторая копия обнаружила работающий экземпляр (W5): дружелюбный текст,
    НЕ «unexpected error» (пункт 3 задачи W5) — приложение работает, это не сбой."""
    return (
        "[Kin Ledger] Kin Ledger is already running — this copy was not started.\n"
        "[Kin Ledger] Find the existing Kin Ledger window in the taskbar and use it,\n"
        "[Kin Ledger] or close it and start Kin Ledger again."
    )


# ---------------------------------------------------------------------------
# 3b) Single instance (W5, план #1953): именованный мьютекс через ctypes.
# ---------------------------------------------------------------------------

# Сессионный мьютекс: префикс Local\ (виден процессам ТЕКУЩЕЙ сессии входа —
# вторая копия exe того же пользователя ловится; Global\ требует
# SeCreateGlobalPrivilege — не используем).
SINGLE_INSTANCE_MUTEX = r"Local\KinLedger.SingleInstance"

# HANDLE захваченного мьютекса — держим ВЕСЬ срок жизни процесса (не закрываем:
# ОС освободит его при смерти процесса; см. _acquire_single_instance).
_single_instance_handle = None

_ERROR_ALREADY_EXISTS = 183  # Win32 ERROR_ALREADY_EXISTS: объект с именем уже есть


def _acquire_single_instance() -> bool:
    """Попытка захватить single-instance мьютекс (W5, план #1953).

    True — мьютекс захвачен (ЭТО первая копия приложения);
    False — экземпляр с тем же мьютексом уже работает.

    Windows-идиом: CreateMutexW НЕ падает на существующем именованном мьютексе —
    он возвращает хэндл к нему и ставит код последней ошибки 183
    (ERROR_ALREADY_EXISTS); признак «уже запущено» — ровно этот код
    (GetLastError сразу после вызова, не по «неудаче» CreateMutexW).

    Хэндл успеха держится весь срок жизни процесса (модуль-глобал
    _single_instance_handle) и НЕ закрывается — ОС освободит его при смерти
    процесса. На «уже существует» полученный хэндл закрываем (CloseHandle):
    иначе эта копия держала бы объект мьютекса живым даже после смерти первой
    копии, и третья копия по ошибке получила бы «без ошибки» и сочла себя
    первой.

    Не-Windows (нет ctypes.windll): проверку пропускаем — заметка в лог,
    launcher работает без single-instance-защиты (не падаем).
    """
    global _single_instance_handle
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        _log(
            "[Kin Ledger] NOTE: single-instance check skipped — "
            "no ctypes.windll (non-Windows OS)."
        )
        return True

    kernel32 = windll.kernel32
    # restype обязателен: дефолтный c_int обрезает 64-битный HANDLE на x64.
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    kernel32.SetLastError.argtypes = [ctypes.c_uint32]
    kernel32.GetLastError.restype = ctypes.c_uint32
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]

    kernel32.SetLastError(0)
    handle = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
    if kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
        if handle:
            kernel32.CloseHandle(handle)  # чужой мьютекс — не держим его живым
        return False
    if not handle:
        # CreateMutexW не удался по иной причине — защиты нет, но не блокируем
        # запуск launcher'а из-за защиты: заметка в лог достаточно.
        _log("[Kin Ledger] WARN: single-instance mutex not acquired — continuing without protection.")
        return True
    _single_instance_handle = handle
    return True


def main() -> None:
    """Этапы: single instance → сервер → готовность (HTTP) → dispatch_ui
    (seam W3, матрица режимов) → windowed browser/fallback: нативный диалог
    выхода (W9/P1), иначе ожидание потока / Ctrl+C."""
    # Single instance (W5): вторая копия не поднимает второй сервер/окно —
    # дружелюбное сообщение и exit 0 (graceful, НЕ ошибка). До port-busy-проверки:
    # мьютекс ловит случай «первая копия ещё стартует» (порт ещё не забинден,
    # но приложение уже работает); port-busy остаётся для «порт занят ТРЕТЬИМ
    # приложением» (пункт 4 задачи W5 — не трогаем).
    if not _acquire_single_instance():
        show_already_running()
        raise SystemExit(0)

    _log(f"[Kin Ledger] Data directory: {DATA_DIR}")

    # Порт занят чужим приложением — не запускаем сервер, иначе uvicorn напечатал бы
    # свою bind-ошибку (сообщение ОС на языке системы) в консоль.
    if _port_is_open(HOST, PORT):
        show_fatal_error(_port_busy_message())
        raise SystemExit(1)

    server, thread = start_server(app, HOST, PORT)

    if not wait_until_http_ready(HOST, PORT, thread):
        stop_server(server, thread, timeout=5)
        if _port_is_open(HOST, PORT):
            show_fatal_error(_port_busy_message())
        else:
            show_fatal_error(
                "[Kin Ledger] ERROR: the server did not become ready (is the port taken? "
                f"check with: netstat -ano | findstr :{PORT})."
            )
        raise SystemExit(1)

    # Режим вычисляется ОДИН РАЗ (W9/P1): используется для баннера,
    # dispatch_ui и ветки диалога выхода windowed-browser.
    mode = _ui_mode()

    _log(f"[Kin Ledger] Running → {URL}")
    if mode == "browser":
        # W9/P1: честный баннер — «Close this window» к browser-режиму
        # неприменимо (окна нет). В window/server-режимах маркер остаётся
        # ДОСЛОВНО: это lifecycle-контракт ci_smoke (scripts/ci_smoke.py
        # ждёт его в launcher.log; серверный режим — тот же NO_BROWSER,
        # под которым смоук и работает).
        _log(
            "[Kin Ledger] The app is running in your system browser — "
            "stop it with Ctrl+C in the console or the exit dialog (windowed)."
        )
    else:
        _log("[Kin Ledger] Close this window to stop the server.")

    # Матрица режимов UI (W3): window — desktop-окно (закрытие окна останавливает
    # сервер внутри run_desktop_window); browser — системный браузер (прежнее
    # поведение W2); server — только сервер (KINLEDGER_NO_BROWSER, headless CI).
    if dispatch_ui(mode, URL, server, thread):
        return

    # dispatch_ui вернул False — сервер жив, UI-путь его не остановил: browser-
    # режим, W8-fallback или server-режим.
    # W9/P1: windowed EXE в browser/fallback-режиме не имеет другого способа
    # остановить приложение (нет консоли — Ctrl+C невозможен; окна нет; закрытие
    # вкладки сервер не останавливает; перезапуск блокирует мьютекс) → нативный
    # диалог выхода: OK → stop_server → завершение. server-режим (CI-смоук
    # убивает процесс извне — зависший MessageBox сломал бы его) и консольный
    # режим (работает Ctrl+C) сохраняют прежний цикл ожидания.
    if mode != "server" and sys.stdout is None:
        show_browser_exit_dialog(server, thread)
        return

    # Прежний цикл ожидания потока (browser/server в консольном режиме):
    # Ctrl+C — мягкая остановка.
    graceful = False
    try:
        while thread.is_alive():
            thread.join(timeout=0.5)
    except KeyboardInterrupt:
        _log("\n[Kin Ledger] Ctrl+C — graceful shutdown...")
        stop_server(server, thread, timeout=10)
        if thread.is_alive():
            _log("[Kin Ledger] The server did not stop within 10s — forcing exit.")
        graceful = True

    if not graceful and not thread.is_alive():
        # Поток умер сам (например, порт уже занят — uvicorn напечатал ERROR).
        show_fatal_error(
            "[Kin Ledger] The server thread has exited — see the log above for the reason."
        )
        raise SystemExit(1)


def main_guarded() -> int:
    """Точка входа с top-level обработчиком (W4, пункт 2).

    Windowed-режим (pythonw/--windowed): без консоли трейс фатальной ошибки
    уходит в launcher.log, пользователю — короткий человекочитаемый MessageBox
    (show_fatal_error), exit-код 1. KeyboardInterrupt сохраняет семантику W2:
    graceful-остановка, НЕ фатал (exit 0). SystemExit-коды main() (порт занят /
    сервер не готов / W5: вторая копия — exit 0) проходят как прежде.
    """
    try:
        main()
    except KeyboardInterrupt:
        return 0  # Ctrl+C — graceful (W2), не фатальная ошибка
    except SystemExit:
        raise
    except BaseException:
        _log("[Kin Ledger] FATAL:\n" + traceback.format_exc().rstrip())
        show_fatal_error(
            "[Kin Ledger] The application hit an unexpected error — "
            f"details in {LOG_PATH}."
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main_guarded())