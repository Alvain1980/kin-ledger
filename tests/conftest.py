"""Pytest-bootstrap для FamilyTree: корень проекта в sys.path + фикстуры изоляции.

smoke_test.py — отдельный скрипт (запуск `python tests/smoke_test.py`), не
pytest-файл: в нём есть функция test_rest, требующая внешнего сервера, поэтому
исключаем его из сбора. qa/ — визуальные харнесы (.mjs), тоже вне pytest.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Автономные скрипты и визуальные харнесы — не pytest-тесты.
collect_ignore = ["smoke_test.py", "qa"]


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """Изолированная kinledger.db в временном data-каталоге (прод не трогаем).

    Монкипатчит модульные глобалы familytree/db.py (DATA_DIR/DB_PATH/MEDIA_DIR, на
    которые ссылаются все db-функции). init_db здесь НЕ вызывается: тест делает
    это сам (тест миграции сначала указывает на скопированную прод-БД).
    """
    from familytree import db

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(db, "DATA_DIR", data_dir)
    monkeypatch.setattr(db, "MEDIA_DIR", data_dir / "media")
    monkeypatch.setattr(db, "DB_PATH", data_dir / "kinledger.db")
    return db
