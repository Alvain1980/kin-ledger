r"""CI smoke-тест KinLedger.exe (W7): запуск → HTTP 200 /api/meta → чистое убийство.

Назначение: постоянная верификация (GitHub Actions, .github/workflows/ci-smoke.yml),
что сборка даёт РАБОЧИЙ exe — БЕЗ публикации релиза (релиз — работа release.yml,
триггер по тегу 'v*'). Скрипт самодостаточен и запускается одинаково в CI
(свежий windows-latest runner) и локально (против dist/KinLedger.exe):

  1. Пре-чек: рядом не должно работать других копий KinLedger.exe — single-instance
     мьютекс (exe_launcher W5) заблокировал бы старт новой копии (exit 0 «already
     running» — для смоука это провал, а не успех).
  2. Изолированный KINLEDGER_DATA_DIR (temp-каталог): launcher.log, KinLedger.ini
     и БД пишутся туда; прод-каталог %APPDATA%\KinLedger не затрагивается.
  3. Запуск exe с env: KINLEDGER_NO_BROWSER=1 (server-only режим, без webview-окна
     — headless CI), KINLEDGER_QUIET_SEED=1 (быстрый seed), KINLEDGER_PORT/HOST
     (явные — приоритетнее KinLedger.ini, см. exe_launcher _ini_or_env).
  4. Поллинг GET /api/meta до HTTP 200 (таймаут ~90 с; первый запуск в свежем
     DATA_DIR с QUIET_SEED ~1.5-2 с, но onefile-распаковка добавляет время).
     Ранний выход процесса (краш/порт занят/«уже запущено») — провал с
     диагностикой по launcher.log.
  5. Валидация ответа: JSON {"network_mode": bool, "auth_required": bool}.
  6. STRICT (W7, adversarial-ревью): post-ready краш = ПРОВАЛ, без FALSE GREEN:
     (а) happens-before: ждём lifecycle-маркер «Close this window to stop the
     server.» в launcher.log (≤10 с) вместо вероятностного sleep — процесс,
     умерший до/во время ожидания, fail с кодом; (б) контрольный re-check
     /api/meta — серверный поток, умерший post-ready, роняет re-check;
     (в) скан launcher.log до kill на FATAL/UnicodeEncodeError/"The server
     thread has exited" (controlled-путь SystemExit(1) БЕЗ FATAL-маркера);
     (г) на момент kill процесс уже мёртв → post-ready краш, а не cleanup;
     (д) финальный скан лога ПОСЛЕ taskkill+wait — ловит поздние маркеры.
     Затем убийство ВСЕХ процессов KinLedger.exe по образу (taskkill /IM /F):
     onefile — слушающий PID есть потомок bootloader-родителя, по образу
     добиваются оба; порт освобождается сразу с убийством потомка.
  7. Провал: печать launcher.log из изолированного DATA_DIR, каталог сохраняется
     для диагностики, non-zero exit. Ошибка чтения launcher.log = провал
     (детекторы обязательны, fail-open запрещён).

Коды выхода: 0 — смоук пройден; 1 — провал (сервер не ответил / ответ невалиден /
lifecycle-маркер не появился / процесс умер сам до или ПОСЛЕ готовности / re-check
не прошёл / маркер провала в логе / cleanup не подтверждён / лог не читается);
2 — окружение (нет exe / tasklist упал / уже запущенная копия).

Запуск: python scripts/ci_smoke.py [--exe PATH] [--port N] [--timeout SEC] [--keep-data]
"""

from __future__ import annotations

import argparse
import json
import locale
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

# Консоль Windows-раннера (CI) может быть cp1252 — русские сообщения падают с
# UnicodeEncodeError. Принудительно UTF-8 (та же практика, что в build_exe.py).
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = ROOT / "dist" / "KinLedger.exe"
DEFAULT_TIMEOUT = 90.0  # сек: сколько ждём HTTP 200 /api/meta
POLL_INTERVAL = 0.5     # сек: шаг поллинга
PROBE_TIMEOUT = 2.0     # сек: таймаут одной HTTP-пробы
IMAGE_NAME = "KinLedger.exe"
META_URL_PATH = "/api/meta"

# Happens-before точка «launcher дошёл до post-ready»: exe_launcher сразу после
# HTTP-ready безусловно пишет этот баннер (exe_launcher.py, строка «Close this
# window to stop the server.»). ЖДЁМ его появления в launcher.log вместо
# вероятностного sleep — смерть/поздний FATAL между проверкой и kill больше не
# дают FALSE GREEN (adversarial-ревью W7, BLOCKING 2).
LIFECYCLE_MARKER = "Close this window to stop the server."
LIFECYCLE_TIMEOUT = 10.0  # сек: ждём маркер после HTTP 200
LIFECYCLE_POLL = 0.25     # сек: шаг поллинга лога

# Контролируемые post-ready маркеры ПРОВАЛА в launcher.log (скан ДО и ПОСЛЕ kill):
#   "FATAL"                       — traceback от main_guarded (except BaseException);
#   "UnicodeEncodeError"          — тот же краш на «→» до фикса 0e57c92 (поверх FATAL);
#   "The server thread has exited" —controlled-путь: show_fatal_error + SystemExit(1),
#     маркер FATAL там НЕТ (main_guarded: except SystemExit: raise) — именно эта
#     дыра давала FALSE GREEN (adversarial-ревью W7, BLOCKING 1).
BAD_LOG_MARKERS = ("FATAL", "UnicodeEncodeError", "The server thread has exited")


def _free_port() -> int:
    """Свободный порт: bind на 0 → ОС выдаёт незанятый (гонка ничтожна для смоука)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _running_pids() -> list[str]:
    """PIDs всех процессов KinLedger.exe (tasklist CSV; пусто — процессов нет).

    Образ — ASCII, поэтому кодировка вывода tasklist (cp866/cp1251 на ru-Windows)
    не важна: декодируем с errors="replace" и ищем точное имя в первой CSV-колонке.

    ОШИБКА tasklist НЕ смешивается с «процессов нет» (adversarial-ревью W7, C):
    nonzero returncode / отсутствие CSV-колонок → RuntimeError, иначе сбой
    инструменталии молча выглядел бы как «чисто» (и в пре-чеке, и в cleanup-
    проверке).
    """
    result = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {IMAGE_NAME}", "/FO", "CSV", "/NH"],
        capture_output=True,
    )
    if result.returncode != 0:
        encoding = locale.getpreferredencoding(False)
        err = result.stderr.decode(encoding, errors="replace").strip()
        raise RuntimeError(
            f"tasklist вернул код {result.returncode}: {err or '(без stderr)'}"
        )
    output = result.stdout.decode("utf-8", errors="replace")
    pids: list[str] = []
    for line in output.splitlines():
        parts = [part.strip().strip('"') for part in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == IMAGE_NAME.lower():
            pids.append(parts[1])
    return pids


def _read_log_text(data_dir: Path) -> str:
    """Текст launcher.log; при ошибке чтения — RuntimeError (НЕ fail-open).

    Молчаливый fail-open (log_text="" при OSError) отключал скан-детекторы
    незаметно (adversarial-ревью W7, C): обязательную проверку нельзя
    выполнить → смоук обязан провалиться.
    """
    log_path = data_dir / "launcher.log"
    try:
        return log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise RuntimeError(f"launcher.log не читается ({exc}) — скан-детектор не выполнен") from exc


def _scan_log(data_dir: Path, stage: str) -> tuple[bool, str]:
    """Скан launcher.log на BAD_LOG_MARKERS; (False, сообщение) при находке."""
    try:
        log_text = _read_log_text(data_dir)
    except RuntimeError as exc:
        return False, f"{stage}: {exc}"
    for marker in BAD_LOG_MARKERS:
        if marker in log_text:
            return False, (
                f"{stage}: launcher.log содержит '{marker}' — post-ready краш "
                "launcher'а (см. launcher.log ниже)"
            )
    return True, ""


def _terminate_all(retries: int = 3) -> bool:
    """Убить ВСЕ процессы KinLedger.exe по образу и убедиться, что список пуст.

    onefile: слушающий PID — потомок bootloader-родителя; taskkill /IM /F берёт
    весь образ сразу (родитель может пережить смерть потомка — по образу добивается).
    Цикл — страховка: если после прохода что-то осталось (например, потомок ещё
    не до конца создан на момент kill), повторяем. Возвращает True — список пуст.
    """
    for attempt in range(1, retries + 1):
        pids = _running_pids()
        if not pids:
            return True
        print(f"[smoke] kill-попытка {attempt}: PIDs {', '.join(pids)}")
        result = subprocess.run(["taskkill", "/IM", IMAGE_NAME, "/F"], capture_output=True)
        # taskkill пишет на кодировке консоли (cp866 на ru-Windows, cp1252 на
        # en-US runner'е) — декодируем preferred-кодировкой системы, иначе
        # «Успешно: процесс остановлен» превращается в кракозябры в CI-логе.
        encoding = locale.getpreferredencoding(False)
        output = (
            result.stdout.decode(encoding, errors="replace")
            + result.stderr.decode(encoding, errors="replace")
        ).strip()
        if output:
            print(output)
        time.sleep(1.0)
    return not _running_pids()


def _dump_launcher_log(data_dir: Path) -> None:
    """Печать launcher.log из изолированного DATA_DIR (диагностика провала/успеха)."""
    log_path = data_dir / "launcher.log"
    print(f"--- {log_path} ---")
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"(launcher.log не читается: {exc})")
        print("--- end launcher.log ---")
        return
    print(text if text.strip() else "(launcher.log пуст)")
    print("--- end launcher.log ---")


def _fail(data_dir: Path, message: str) -> int:
    """Общий путь провала: сообщение → launcher.log → убийство → сохранить DATA_DIR."""
    print(f"[smoke] FAIL: {message}")
    _dump_launcher_log(data_dir)
    try:
        _terminate_all()
    except RuntimeError as exc:
        # Провал уже зафиксирован — сбой tasklist не должен маскировать его
        # трейсбеком (exit-код и сообщение остаются главными).
        print(f"[smoke] WARN: cleanup после FAIL не подтверждён: {exc}")
    print(f"[smoke] DATA_DIR сохранён для диагностики: {data_dir}")
    return 1


def _check_meta(body: str) -> tuple[bool, str]:
    """Валидный ли ответ /api/meta: JSON-dict с bool network_mode/auth_required."""
    try:
        meta = json.loads(body)
    except json.JSONDecodeError as exc:
        return False, f"ответ не является валидным JSON: {exc}"
    if not isinstance(meta, dict):
        return False, f"ожидался JSON-объект, получен {type(meta).__name__}"
    for key in ("network_mode", "auth_required"):
        if key not in meta:
            return False, f"в ответе нет ключа '{key}': {meta!r}"
        if not isinstance(meta[key], bool):
            return False, f"'{key}' не bool: {meta[key]!r}"
    return True, f"network_mode={meta['network_mode']}, auth_required={meta['auth_required']}"


def run_smoke(exe: Path, port: int, timeout: float, keep_data: bool) -> int:
    """Полный цикл: запуск → поллинг /api/meta → валидация → чистое убийство."""
    data_dir = Path(tempfile.mkdtemp(prefix="kinledger-smoke-"))
    env = os.environ.copy()
    env.update(
        {
            "KINLEDGER_NO_BROWSER": "1",  # server-only: ни webview-окна, ни браузера
            "KINLEDGER_DATA_DIR": str(data_dir),  # изоляция от прод-каталога
            "KINLEDGER_QUIET_SEED": "1",  # быстрый seed (иначе ~30-40 с на первом запуске)
            "KINLEDGER_PORT": str(port),  # env приоритетнее KinLedger.ini
            "KINLEDGER_HOST": "127.0.0.1",
        }
    )
    url = f"http://127.0.0.1:{port}{META_URL_PATH}"
    print(f"[smoke] exe:     {exe}")
    print(f"[smoke] DATA_DIR: {data_dir}")
    print(f"[smoke] URL:     {url}")
    print(f"[smoke] timeout: {timeout:.0f} с")

    # stdout/stderr/stdin — DEVNULL (условия CI-раннера): диагностика launcher'а
    # идёт через launcher.log в DATA_DIR, консольный вывод exe для смоука не
    # нужен. stdin=DEVNULL важен: при tty-stdin процесс после фатальной ошибки
    # висит на input() (_pause_if_console) вместо выхода — с DEVNULL локальный
    # прогон идентичен CI.
    proc = subprocess.Popen(
        [str(exe)],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    started = time.monotonic()
    deadline = started + timeout
    probes = 0
    next_progress = 5.0
    body: str | None = None
    while True:
        elapsed = time.monotonic() - started
        exit_code = proc.poll()
        if exit_code is not None:
            return _fail(
                data_dir,
                f"процесс exited рано (код {exit_code}) через {elapsed:.1f} с — "
                "сервер не поднялся (краш / порт занят / «уже запущено»?)",
            )
        probes += 1
        try:
            request = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(request, timeout=PROBE_TIMEOUT) as response:
                if response.status == 200:
                    body = response.read().decode("utf-8", errors="replace")
                    break
        except (urllib.error.URLError, OSError, ValueError):
            pass  # не готов — продолжаем поллинг
        if time.monotonic() - started >= next_progress:
            print(f"[smoke] ожидание... {elapsed:.0f} с / {timeout:.0f} с (проб: {probes})")
            next_progress += 5.0
        if time.monotonic() >= deadline:
            return _fail(data_dir, f"HTTP 200 {META_URL_PATH} не получен за {timeout:.0f} с")
        time.sleep(POLL_INTERVAL)

    elapsed = time.monotonic() - started
    print(f"[smoke] HTTP 200 {META_URL_PATH} через {elapsed:.1f} с ({probes} проб)")
    print(f"[smoke] тело ответа: {body}")
    ok, detail = _check_meta(body)
    if not ok:
        return _fail(data_dir, f"невалидный ответ {META_URL_PATH}: {detail}")
    print(f"[smoke] meta OK: {detail}")

    # ------------------------------------------------------------------
    # STRICT (W7, adversarial-ревью): post-ready верификация.
    # Happens-before вместо вероятностного sleep(2): launcher сразу после
    # HTTP-ready пишет lifecycle-баннер — ЖДЁМ его появления в launcher.log.
    # Одноразовые проверки до taskkill давали гонку (FALSE GREEN): смерть /
    # поздний FATAL между проверкой и убийством смоук не замечал.
    # ------------------------------------------------------------------
    lifecycle_deadline = time.monotonic() + LIFECYCLE_TIMEOUT
    marker_seen = False
    while time.monotonic() < lifecycle_deadline:
        exit_code = proc.poll()
        if exit_code is not None:
            return _fail(
                data_dir,
                f"post-ready краш: процесс завершился сам с кодом {exit_code} "
                "во время ожидания lifecycle-маркера (сервер уже отдал HTTP 200; "
                "см. launcher.log ниже)",
            )
        try:
            if LIFECYCLE_MARKER in _read_log_text(data_dir):
                marker_seen = True
                break
        except RuntimeError:
            pass  # лог ещё не записан — продолжаем ждать
        time.sleep(LIFECYCLE_POLL)
    if not marker_seen:
        return _fail(
            data_dir,
            f"lifecycle-маркер '{LIFECYCLE_MARKER}' не появился в launcher.log "
            f"за {LIFECYCLE_TIMEOUT:.0f} с — launcher не дошёл до post-ready "
            "(см. launcher.log ниже)",
        )
    print("[smoke] lifecycle-маркер в launcher.log — launcher дошёл до post-ready")

    # Контрольный повторный запрос /api/meta (BLOCKING 1): если серверный поток
    # умер после готовности (controlled-путь «The server thread has exited» +
    # SystemExit(1) — БЕЗ FATAL-маркера в логе), re-check падает
    # (connection refused/timeout). Re-check НЕ заменяет скан лога (в
    # unicode-сценарии сервер жил, а launcher умирал), и скан НЕ заменяет
    # re-check — нужны оба.
    try:
        request = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(request, timeout=PROBE_TIMEOUT) as response:
            if response.status != 200:
                return _fail(
                    data_dir,
                    f"re-check {META_URL_PATH} после готовности вернул HTTP "
                    f"{response.status} — сервер перестал отвечать",
                )
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return _fail(
            data_dir,
            f"re-check {META_URL_PATH} после готовности не прошёл ({exc}) — "
            "серверный поток умер post-ready (см. launcher.log ниже)",
        )

    # Скан лога №1 (до kill): контролируемые post-ready маркеры провала.
    ok, msg = _scan_log(data_dir, "скан до kill")
    if not ok:
        return _fail(data_dir, msg)

    # Убийство ВСЕХ процессов образа (родитель bootloader + слушающий потомок).
    # Явное различение «умер сам» vs «убит смоуком» (BLOCKING 2): если на момент
    # kill процесс уже мёртв — это post-ready краш (смерть между сканом и kill),
    # а не cleanup. Коды фиксируем ДО taskkill, иначе «добитие» уже мёртвого
    # образа выглядело бы как успех.
    pre_kill_exit = proc.poll()
    if pre_kill_exit is not None:
        return _fail(
            data_dir,
            f"post-ready краш: процесс завершился сам с кодом {pre_kill_exit} "
            "между сканом до kill и убийством (см. launcher.log ниже)",
        )
    # Пустой список образов В МОМЕНТ убийства = процесс умер между poll и
    # tasklist-выборкой — тот же post-ready краш, а не «cleanup success»
    # (adversarial-ревью W7, BLOCKING 2).
    try:
        pids_at_kill = _running_pids()
    except RuntimeError as exc:
        return _fail(data_dir, f"проверка образов перед убийством не выполнена: {exc}")
    if not pids_at_kill:
        return _fail(
            data_dir,
            "post-ready краш: на момент убийства процессов KinLedger.exe уже нет "
            "(умер между сканом до kill и tasklist-выборкой; см. launcher.log ниже)",
        )
    try:
        killed = _terminate_all()
    except RuntimeError as exc:
        return _fail(data_dir, f"cleanup не подтверждён: {exc}")
    if not killed:
        return _fail(data_dir, "после taskkill остались процессы KinLedger.exe")
    try:
        proc.wait(timeout=10)  # похоронить Popen-родитель (убит taskkill'ом)
    except subprocess.TimeoutExpired:
        # Неподтверждённый cleanup — НЕ успех (adversarial-ревью W7, C).
        return _fail(
            data_dir,
            "Popen-родитель не завершился за 10 с после taskkill — cleanup не подтверждён",
        )

    # Финальный скан лога ПОСЛЕ taskkill+wait (BLOCKING 2): ловит ПОЗДНИЕ
    # маркеры, записанные между сканом до kill и убийством (гонка FALSE GREEN
    # под CI). Лог свежий: DATA_DIR создаётся на этот прогон.
    ok, msg = _scan_log(data_dir, "финальный скан после kill")
    if not ok:
        return _fail(data_dir, msg)
    print("[smoke] OK: сервер ответил, все процессы KinLedger.exe добиты, порт освобождён.")
    _dump_launcher_log(data_dir)  # в CI-лог — жизненный цикл launcher'а
    if keep_data:
        print(f"[smoke] DATA_DIR сохранён (--keep-data): {data_dir}")
    else:
        shutil.rmtree(data_dir, ignore_errors=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Smoke-тест dist/KinLedger.exe: запуск → HTTP 200 /api/meta → чистое убийство."
    )
    parser.add_argument("--exe", type=Path, default=DEFAULT_EXE, help="путь к exe (по умолчанию dist/KinLedger.exe)")
    parser.add_argument("--port", type=int, default=None, help="порт (по умолчанию — свободный, autodetect)")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="таймаут поллинга, сек (по умолчанию 90)")
    parser.add_argument("--keep-data", action="store_true", help="сохранить изолированный DATA_DIR после успешного смоука")
    args = parser.parse_args()

    if not args.exe.exists():
        print(f"[smoke] FAIL: exe не найден: {args.exe} — сначала запусти python build_exe.py")
        return 2

    try:
        existing = _running_pids()
    except RuntimeError as exc:
        print(f"[smoke] FAIL: пре-чек запущенных копий не выполнен: {exc}")
        return 2
    if existing:
        print(f"[smoke] FAIL: KinLedger.exe уже запущен (PIDs {', '.join(existing)}).")
        print("[smoke] Single-instance мьютекс заблокировал бы новую копию — "
              "закрой существующий экземпляр и повтори.")
        return 2

    port = args.port if args.port is not None else _free_port()
    return run_smoke(args.exe.resolve(), port, args.timeout, args.keep_data)


if __name__ == "__main__":
    raise SystemExit(main())