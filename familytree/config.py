"""Пути и настройки FamilyTree.

Все данные живут под PROJECT_ROOT/data/: БД (метаданные) и медиа-файлы.
Порт по умолчанию 8770, override — env FAMILYTREE_PORT.
Каталог данных можно переопределить env FAMILYTREE_DATA_DIR (используется
smoke-тестом для изоляции; по умолчанию — <project>/data).
"""

import os
from pathlib import Path

PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

DATA_DIR: Path = Path(
    os.environ.get("FAMILYTREE_DATA_DIR", PROJECT_ROOT / "data")
).resolve()

MEDIA_DIR: Path = DATA_DIR / "media"
DB_PATH: Path = DATA_DIR / "familytree.db"
FRONTEND_DIR: Path = PROJECT_ROOT / "frontend-react" / "dist"

HOST: str = "127.0.0.1"  # семейное локальное приложение
PORT: int = int(os.environ.get("FAMILYTREE_PORT", "8770"))
