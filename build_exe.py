"""Сборка KinLedger.exe (PyInstaller --onefile, console) + свежий frontend.

Шаги:
  1. frontend-react: npm run build (tsc --noEmit && vite build) → свежий dist/.
  2. Проверка backend-зависимостей (requirements.txt) и PyInstaller;
     при отсутствии — pip install.
  3. PyInstaller: --onefile --console, dist фронтенда вкладывается по
     относительному пути frontend-react/dist (внутри _MEIPASS резолвится
     как PROJECT_ROOT/frontend-react/dist — см. familytree/config.py),
     collect-submodules для uvicorn/mcp/anyio (динамические импорты).
  4. Проверка dist/KinLedger.exe, путь и размер.

Запуск: python build_exe.py   (из корня kin-ledger)
"""

import os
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

BACKEND_DEPS = ("fastapi", "uvicorn", "mcp", "httpx", "pydantic", "starlette", "anyio")

PYINSTALLER_ARGS = [
    "--noconfirm",
    "--clean",
    "--onefile",
    "--console",
    "--name", "KinLedger",
    # frontend/dist → bundle-root/frontend-react/dist (разделитель — os.pathsep:
    # ';' на Windows). PROJECT_ROOT внутри _MEIPASS = корень бандла.
    "--add-data",
    f"{FRONTEND / 'dist'}{os.pathsep}frontend-react/dist",
    # Динамические импорты: uvicorn (loops/protocols/logging подбираются по
    # имени), mcp (подмодули server.*), anyio (бэкенды).
    "--collect-submodules", "uvicorn",
    "--collect-submodules", "mcp",
    "--collect-submodules", "anyio",
    # Lazy-импорт python-multipart внутри fastapi (Form/UploadFile).
    "--hidden-import", "multipart",
    "--hidden-import", "python_multipart",
    str(ROOT / "exe_launcher.py"),
]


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
    if r.returncode != 0:
        print("[build] PyInstaller не найден — ставлю.")
        run([sys.executable, "-m", "pip", "install", "pyinstaller"])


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

    # 3. PyInstaller.
    run([sys.executable, "-m", "PyInstaller", *PYINSTALLER_ARGS], cwd=ROOT)

    # 4. Проверка результата.
    if not EXE.exists():
        raise SystemExit(f"[build] ОШИБКА: {EXE} не появился.")
    size = EXE.stat().st_size
    print(f"[build] OK: {EXE}", flush=True)
    print(f"[build] Размер: {human_size(size)} ({size} байт)", flush=True)


if __name__ == "__main__":
    main()