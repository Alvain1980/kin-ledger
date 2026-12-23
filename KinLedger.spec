# -*- mode: python ; coding: utf-8 -*-
"""KinLedger.spec — КАНОНИЧЕСКАЯ сборочная конфигурация Kin Ledger (W6).

Отслеживается git (не артефакт): вся конфигурация PyInstaller живёт здесь,
build_exe.py лишь оркестрирует (frontend → зависимости → запуск спека).
Пути — относительные, через SPECPATH (корень репозитория).

Состав:
  * onefile + windowed (console=False): sys.stdout/stderr внутри frozen-процесса
    None — все логи launcher'а идут в <DATA_DIR>/launcher.log (W4), фатальные
    ошибки — нативный MessageBox.
  * frontend-react/dist вкладывается по относительному пути frontend-react/dist:
    familytree/config.py вычисляет PROJECT_ROOT от __file__ familytree/config.py,
    внутри бандла __file__ лежит в sys._MEIPASS → PROJECT_ROOT = корень бандла,
    путь резолвится корректно (схема W1).
  * UPX запрещён (#1959): ломает бинарные зависимости (pythonnet/WebView2)
    и замедляет старт onefile.
  * version_info.txt — ресурс версии Windows (ProductName/FileDescription).
"""

import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# Динамические импорты: uvicorn (loops/protocols/logging подбираются по имени),
# mcp (подмодули server.*), anyio (бэкенды). Broad-сбор НЕ сужать (решение W6/#2053).
hiddenimports = [
    # Lazy-импорт python-multipart внутри fastapi (Form/UploadFile).
    'multipart',
    'python_multipart',
]
hiddenimports += collect_submodules('uvicorn')
hiddenimports += collect_submodules('mcp')
hiddenimports += collect_submodules('anyio')

# pywebview (W3, оконный режим): hook-webview.py из pyinstaller-hooks-contrib
# собирает ТОЛЬКО webview/lib (DLL WebView2), но webview.util.get_js_dir()
# читает webview/js/*.js с диска (frozen — внутри _MEIPASS); без js/ окно
# повиснет на пустой странице (pywebviewready не дойдёт). collect_data_files
# по умолчанию исключает .py/.pyc — собираются js/, lib/, py.typed
# (lib/ пересечётся с hook-webview — PyInstaller дедуплицирует).
#
# pythonnet/clr/clr_loader отдельно собирать НЕ нужно:
#   * модульный граф трассируется статически: exe_launcher (ленивый import
#     webview) → webview.guilib → platforms.winforms → import clr →
#     pythonnet → clr_loader (все импорты статические, в т.ч. внутри функций);
#   * pythonnet 3.2.1 регистрирует собственную hook-директорию через entry
#     point pyinstaller40/hook-dirs (pythonnet/_pyinstaller/hook-clr.py —
#     собирает Python.Runtime.dll и data-файлы pythonnet);
#   * hooks-contrib hook-clr_loader собирает ClrLoader.dll (clr_loader/ffi/dlls);
#   * импорты System.*/Microsoft.Web.WebView2.* в winforms/edgechromium —
#     CLR-сборки (.NET), не Python-модули: «missing module» в warn-файле
#     ожидаемы и безвредны.
datas = [
    # frontend/dist → bundle-root/frontend-react/dist (см. docstring выше).
    (os.path.join(SPECPATH, 'frontend-react', 'dist'), 'frontend-react/dist'),
    *collect_data_files('webview'),
]

a = Analysis(
    [os.path.join(SPECPATH, 'exe_launcher.py')],
    pathex=[SPECPATH],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # Гигиена сборки: выбросить приманку из ГЛОБАЛЬНОГО окружения (на машине
    # разработчика стоят gradio/ML/pdf-стек для ДРУГИХ проектов — numpy, Pillow,
    # pandas и т.п.). PyInstaller трассит graph по глобальному site-packages и
    # подхватывает опциональные импорты зависимостей (collect_submodules('anyio')
    # → anyio.pytest_plugin → pytest → _pytest → pygments 2 МБ; pygments — ещё
    # и ЖЁСТКАЯ зависимость rich (но рантайм-путь rich.console/logging его не
    # импортирует); bottle лениво → jinja2), хотя рантайм KinLedger их НЕ импортирует
    # (проверено import-трассировкой всей цепи exe_launcher). Без фильтрации EXE
    # раздувается с ~31 МБ до ~46 МБ. В чистом CI-окружении (только
    # requirements.txt) ML-стека и pytest нет — excludes там no-op для них;
    # pygments в CI всё же приходит via mcp[cli]→typer→rich, и excludes срезают
    # его из бандла дополнительно. В любом случае защищает локальные сборки.
    # Штатный GUI-путь Windows (winforms + edgechromium) не
    # затронут: исключаем только чужие платформы/бэкенды.
    excludes=[
        # ML/graphics-стек других проектов (numpy Required-by: gradio, pandas,
        # transformers, onnxruntime; Pillow Required-by: gradio, pytesseract).
        "numpy", "PIL", "pandas", "gradio", "matplotlib", "scipy", "sklearn",
        # Тест-инструменты (рантайму не нужны).
        "pytest", "_pytest", "pygments",
        # bottle (зависимость webview) опционально тянет jinja2 — шаблоны не используются.
        "jinja2",
        # Платформы pywebview не для Windows (работает winforms + edgechromium).
        "webview.platforms.qt", "webview.platforms.gtk", "webview.platforms.cocoa",
        "webview.platforms.android", "webview.platforms.cef",
        # Qt/GTK-биндинги (гигиена; на Windows не нужны).
        "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy", "gi", "kivy", "objc",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='KinLedger',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX запрещён (#1959).
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # windowed: логи — в DATA_DIR/launcher.log (W4).
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=os.path.join(SPECPATH, 'version_info.txt'),
)