"""Сборка KinLedger.exe (PyInstaller onefile, windowed) + свежий frontend.

Шаги:
  1. frontend-react: npm run build (tsc --noEmit && vite build) → свежий dist/.
  2. Проверка backend-runtime-зависимостей (requirements.txt) и PyInstaller;
     при отсутствии — pip install (PyInstaller — запиненная версия PYINSTALLER_PIN).
  3. Синхронизация version-ресурса: version_info.txt ГЕНЕРИРУЕТСЯ из
     familytree.__version__ (единый источник версии) перед запуском PyInstaller
     — версия EXE не может отстать от __version__ при bump (24.12.2026).
  4. PyInstaller: вся конфигурация сборки — в KinLedger.spec (каноническая
     отслеживаемая конфигурация, W6): onefile, windowed (console=False — логи
     в DATA_DIR/launcher.log, W4), version-ресурс version_info.txt (сгенерирован
     на шаге 3), dist фронтенда вкладывается по относительному пути
     frontend-react/dist (внутри _MEIPASS резолвится как
     PROJECT_ROOT/frontend-react/dist — см. familytree/config.py),
     collect-submodules для uvicorn/mcp/anyio (динамические импорты) и
     data-файлы webview (js/). CLI-аргументы PyInstaller
     (--onefile/--console/--add-data/...) из этого скрипта убраны.
  5. Проверка dist/KinLedger.exe, путь и размер.

Запуск: python build_exe.py   (из корня kin-ledger)
"""

import re
import shutil
import subprocess
import sys
from pathlib import Path

# Консоль Windows-раннера (CI) может быть cp1252, а не UTF-8 — русские
# сообщения сборки падают с UnicodeEncodeError. Принудительно UTF-8 для
# stdout/stderr, чтобы кириллица печаталась в любом окружении.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend-react"
DIST = ROOT / "dist"
EXE = DIST / "KinLedger.exe"

# Runtime-зависимости бэкенда (requirements.txt). webview (pywebview) и clr
# (pythonnet) лениво импортируются в оконном режиме (exe_launcher
# run_desktop_window → webview.platforms.winforms → clr): сборка не имеет
# права молча пройти без них — иначе окно упадёт на машине пользователя.
BACKEND_DEPS = (
    "fastapi", "uvicorn", "mcp", "httpx", "pydantic", "starlette", "anyio",
    "websockets", "multipart", "webview", "clr",
)

# Запиненный PyInstaller (W6): воспроизводимая сборка. 6.22.3 — проверенная
# версия для Python 3.14 (ставится и работает); pyinstaller-hooks-contrib
# тянется как зависимость (hooks для webview/clr_loader — внутри него).
PYINSTALLER_PIN = "pyinstaller==6.22.3"
PYINSTALLER_VERSION = PYINSTALLER_PIN.split("==", 1)[1]


def run(cmd, cwd=None, shell=False) -> None:
    printable = cmd if shell else " ".join(str(c) for c in cmd)
    print(f"[build] $ {printable}", flush=True)
    result = subprocess.run(cmd, cwd=cwd, shell=shell)
    if result.returncode != 0:
        raise SystemExit(f"[build] Команда завершилась с ошибкой (код {result.returncode})")


def check_backend_deps() -> None:
    missing = []
    for dep in BACKEND_DEPS:
        r = subprocess.run(
            [sys.executable, "-c", f"import {dep}"], capture_output=True
        )
        if r.returncode != 0:
            missing.append(dep)
    if missing:
        print(f"[build] Не хватает зависимостей: {', '.join(missing)} — ставлю requirements.txt")
        run([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
    else:
        print("[build] Backend-зависимости на месте.")


def check_pyinstaller() -> None:
    r = subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--version"], capture_output=True
    )
    installed = r.stdout.decode("utf-8", errors="replace").strip() if r.returncode == 0 else ""
    if installed == PYINSTALLER_VERSION:
        print(f"[build] PyInstaller {installed} (пин) на месте.")
        return
    print(f"[build] PyInstaller {installed or 'не найден'} — ставлю запиненный {PYINSTALLER_PIN}.")
    run([sys.executable, "-m", "pip", "install", PYINSTALLER_PIN])


# Шаблон version-ресурса Windows: структура как в каноническом
# version_info.txt (FFI-кортеж + StringTable 040904b0), версия подставляется
# из familytree.__version__. Генерация — ЕДИНСТВЕННЫЙ способ получить этот
# файл: при bump __version__ EXE-ресурс не отстаёт (24.12.2026).
_VERSION_INFO_TEMPLATE = """# UTF-8
#
# For more details about fixed file info 'ffi' see:
# http://msdn.microsoft.com/en-us/library/ms646997.aspx
VSVersionInfo(
  ffi=FixedFileInfo(
    # filevers and prodvers should be always a tuple with four items: (1, 2, 3, 4)
    # Set to 0, 0, 0, 1 to indicate a development version
    filevers=({filevers}),
    prodvers=({prodvers}),
    # Contains a bitmask that specifies the valid bits 'flags'r
    mask=0x3f,
    # Contains a bitmask that specifies the Boolean attributes of the file.
    flags=0x0,
    # The operating system for which this file was designed.
    # 0x4 - NT and there is no need to change it.
    OS=0x40004,
    # The general type of file.
    # 0x1 - the file is an application.
    fileType=0x1,
    # The function of the file.
    # 0x0 - the function is not defined for this fileType
    subtype=0x0,
    # Creation date and time stamp.
    date=(0, 0)
    ),
  kids=[
    StringFileInfo(
      [
      StringTable(
        '040904b0',
        [StringStruct('FileDescription', 'Kin Ledger — семейное дерево'),
        StringStruct('FileVersion', '{file_version}'),
        StringStruct('InternalName', 'KinLedger'),
        StringStruct('OriginalFilename', 'KinLedger.exe'),
        StringStruct('ProductName', 'Kin Ledger'),
        StringStruct('ProductVersion', '{product_version}')])
      ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)"""


def sync_version_info() -> None:
    """Сгенерировать version_info.txt из familytree.__version__ (единый источник).

    __version__ вида 'X.Y.Z' → FFI-кортежи (X, Y, Z, 0) и строки 'X.Y.Z.0'.
    Файл ПЕРЕЗАПИСЫВАЕТСЯ на каждой сборке: версия ресурса EXE всегда равна
    __version__, отставание при bump исключено. Неразобранная версия —
    фатальная ошибка сборки (не собираем EXE со СТАРОЙ версией молча).
    """
    sys.path.insert(0, str(ROOT))
    try:
        import familytree
    except ImportError as exc:
        raise SystemExit(
            f"[build] Не удалось импортировать familytree ({exc}) — "
            "version_info.txt не сгенерирован."
        ) from exc
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)(?:[.\-+].*)?", familytree.__version__.strip())
    if not m:
        raise SystemExit(
            f"[build] familytree.__version__ = {familytree.__version__!r} не "
            "разбирается как 'X.Y.Z' — version_info.txt не сгенерирован "
            "(сборка остановлена, чтобы EXE не ушёл со СТАРОЙ версией)."
        )
    parts = (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0)
    dotted = ".".join(str(p) for p in parts)
    content = _VERSION_INFO_TEMPLATE.format(
        filevers=", ".join(str(p) for p in parts),
        prodvers=", ".join(str(p) for p in parts),
        file_version=dotted,
        product_version=dotted,
    )
    version_file = ROOT / "version_info.txt"
    version_file.write_text(content, encoding="utf-8")
    print(f"[build] version_info.txt сгенерирован из familytree.__version__ = {dotted}.")


def human_size(n: int) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.1f} {unit}" if unit != "Б" else f"{n} Б"
        n /= 1024
    return f"{n} Б"


def main() -> None:
    # 1. Frontend: свежий dist.
    npm = shutil.which("npm")
    if not npm:
        raise SystemExit("[build] npm не найден — нужен Node.js (проверь PATH).")
    run(f'"{npm}" run build', cwd=FRONTEND, shell=True)
    if not (FRONTEND / "dist" / "index.html").exists():
        raise SystemExit("[build] frontend-react/dist/index.html не появился.")

    # 2. Зависимости сборщика и рантайма.
    check_backend_deps()
    check_pyinstaller()

    # 3. Version-ресурс EXE из единого источника версии (familytree.__version__).
    sync_version_info()

    # 4. PyInstaller: конфигурация — в KinLedger.spec (канон, W6).
    run(
        [sys.executable, "-m", "PyInstaller", "KinLedger.spec", "--noconfirm", "--clean"],
        cwd=ROOT,
    )

    # 5. Проверка результата.
    if not EXE.exists():
        raise SystemExit(f"[build] ОШИБКА: {EXE} не появился.")
    size = EXE.stat().st_size
    print(f"[build] OK: {EXE}", flush=True)
    print(f"[build] Размер: {human_size(size)} ({size} байт)", flush=True)


if __name__ == "__main__":
    main()