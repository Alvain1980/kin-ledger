"""Бэкап-сервис: экспорт/импорт данных Kin Ledger (.kinbackup + импорт из папки).

Волна feat/data-backup, пункт A — чистый сервис без HTTP/js_api (обвязка —
пункт B). Формат .kinbackup (zip-контейнер):

- manifest.json — app_version (версия экспортирующего приложения),
  exported_at (ISO), counts {people, families, media_files, media_missing},
  schema_marker (отпечаток схемы — см. _schema_marker);
- kinledger.db — консистентный снимок БД (sqlite3 backup API);
- media/<person_id>/... — медиафайлы, на которые есть ссылки в БД
  (media.source_path + people.photo/photo_alt), относительные пути под data/.

Правило доступа к путям (урок пункта 0, память #2197): пути ТОЛЬКО через
модульные атрибуты familytree.db (db.DB_PATH/db.DATA_DIR/db.MEDIA_DIR) —
фикстура temp_db патчит именно их; from-import копий в рантайме НЕ делаем.
Сообщения об ошибках — на английском, по стилю существующего кода (details
в api.py: "person not found", "local file not found"); слой HTTP/MCP (пункт B)
маппит BackupError в свои ответы.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import familytree
from familytree import db


class BackupError(RuntimeError):
    """Ошибка операции с бэкапом с понятным сообщением (уровень сервиса)."""


# Имя файла БД внутри архива (всегда актуальное, даже если источник — legacy).
_DB_ENTRY = "kinledger.db"
_MANIFEST_ENTRY = "manifest.json"
# Порядок поиска БД при импорте из папки (legacy-имена установок v0.1.0–0.2.0).
_FOLDER_DB_CANDIDATES = (
    "kinledger.db",
    os.path.join("data", "kinledger.db"),
    "familytree.db",
    os.path.join("data", "familytree.db"),
)


def default_archive_name() -> str:
    """Дефолтное имя .kinbackup: KinLedger-backup-<version>-<date>.kinbackup.

    version — familytree.__version__ (читается при вызове), date — ISO
    (YYYY-MM-DD, локальная дата). Несколько экспортов в один день дают одно
    имя — коллизию разрешает вызывающий (пункт B).
    """
    return (
        f"KinLedger-backup-{familytree.__version__}-"
        f"{datetime.now():%Y-%m-%d}.kinbackup"
    )


def _parse_version(text: str) -> tuple[int, ...]:
    "'0.2.0' -> (0, 2, 0); каждая компонента — [0-9]+; пусто/нечисло -> ValueError."
    if not isinstance(text, str) or not text.strip():
        raise ValueError("empty version")
    nums = []
    for part in text.strip().split("."):
        if not re.fullmatch(r"[0-9]+", part):
            raise ValueError(f"invalid version component: {part!r}")
        nums.append(int(part))
    return tuple(nums)


def _check_version_guard(app_version: str) -> None:
    """Version guard: архив от БОЛЕЕ НОВОЙ версии — reject.

    manifest.app_version > текущей версии -> BackupError («обновите
    приложение»); <= -> импорт (additive-миграции поднимутся на следующем
    старте). Некорректная версия в манифесте -> reject.
    """
    try:
        given = _parse_version(app_version)
        current = _parse_version(familytree.__version__)
    except ValueError as exc:
        raise BackupError(
            f"invalid app_version in manifest: {app_version!r} ({exc})"
        ) from exc
    width = max(len(given), len(current))
    given += (0,) * (width - len(given))
    current += (0,) * (width - len(current))
    if given > current:
        raise BackupError(
            f"archive is from a newer version ({app_version}); this application "
            f"is {familytree.__version__} — update the application to import it"
        )


def _snapshot_db(snapshot: Path) -> None:
    """Консистентный снимок живой БД через sqlite3 backup API.

    Свежее соединение на db.DB_PATH: сервер может писать в БД одновременно —
    backup API работает под локом, запись не блокируется. Снимок
    нормализуется в журнал DELETE: живая БД в WAL-режиме, и его флаг в
    заголовке persistent — снимок с WAL-флагом и без -wal хрупки для
    потребителя.
    """
    source = sqlite3.connect(str(db.DB_PATH), timeout=10)
    try:
        target = sqlite3.connect(str(snapshot))
        try:
            source.backup(target)
            target.commit()
            target.execute("PRAGMA journal_mode=DELETE")
        finally:
            target.close()
    finally:
        source.close()


def _count_table(conn: sqlite3.Connection, table: str) -> int:
    """Число строк таблицы; отсутствующая таблица (legacy-схема) -> 0."""
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    except sqlite3.Error:
        return 0


def _schema_marker(conn: sqlite3.Connection) -> str:
    """Схема-маркер для манифеста (выбор задокументирован здесь и в отчёте).

    db.py НЕ ставит PRAGMA user_version, а миграции additive (новые
    таблицы/колонки) — поэтому отпечаток таблиц + колонок ключевых таблиц
    (people/families/media) отражает фактическое состояние схемы снимка без
    правок db.py. При импорте маркер информационный: version guard работает
    по app_version, additive-миграции догоняют при рестарте.
    """
    tables = sorted(
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    )
    columns: dict[str, list[str]] = {}
    for table in ("people", "families", "media"):
        try:
            columns[table] = sorted(
                row[1] for row in conn.execute(f"PRAGMA table_info({table})")
            )
        except sqlite3.Error:
            columns[table] = []
    return json.dumps({"tables": tables, "columns": columns}, sort_keys=True)


def _is_external(value: str) -> bool:
    return value.lower().startswith(("http://", "https://"))


def _media_references(conn: sqlite3.Connection) -> tuple[list[Path], list[str]]:
    """Медиафайлы, на которые есть ссылки в БД.

    Источники ссылок: media.source_path (локальные файлы под data/, внешние
    URL отбрасываются) + people.photo/photo_alt (относительный путь под data/
    ИЛИ http(s) URL — модели.py). Строгий резолв через
    db.media_file_for_source_path (СТРОГО внутри MEDIA_DIR).

    Возвращает (существующие файлы, отсутствующие пути как в БД): файла нет
    на диске или значение вне media/ — в missing; экспорт на этом НЕ падает.
    """
    refs: list[str] = []
    try:
        rows = conn.execute(
            "SELECT source_path FROM media "
            "WHERE source_path IS NOT NULL AND source_path != ''"
        ).fetchall()
        refs.extend(row[0] for row in rows)
    except sqlite3.Error:
        pass  # legacy-схема без таблицы media
    try:
        rows = conn.execute("SELECT photo, photo_alt FROM people").fetchall()
    except sqlite3.Error:
        rows = []
    for row in rows:
        for value in row:
            if value and not _is_external(value):
                refs.append(value)
    existing: list[Path] = []
    seen: set[Path] = set()
    missing: list[str] = []
    for rel in refs:
        resolved = db.media_file_for_source_path(rel)
        if resolved is None or not resolved.is_file():
            if rel not in missing:
                missing.append(rel)
            continue
        if resolved not in seen:
            seen.add(resolved)
            existing.append(resolved)
    return existing, sorted(missing)


def build_export(dest_path: Path) -> dict:
    """Экспорт текущих данных в .kinbackup (zip: manifest.json + kinledger.db + media/).

    БД — консистентный снимок через sqlite3 backup API из свежего соединения
    (сервер может работать во время экспорта). Медиа — ТОЛЬКО файлы, на
    которые есть ссылки в БД; отсутствующих на диске файлов — в
    counts.media_missing, экспорт при этом НЕ падает. Возвращает манифест
    (он же пишется в manifest.json внутри архива).
    """
    if not db.DB_PATH.is_file():
        raise BackupError(f"database file not found: {db.DB_PATH} — nothing to export")
    dest_path = Path(dest_path)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kinledger_export_") as tmp:
        tmpdir = Path(tmp)
        snapshot = tmpdir / _DB_ENTRY
        _snapshot_db(snapshot)
        conn = sqlite3.connect(str(snapshot))
        try:
            existing, missing = _media_references(conn)
            manifest = {
                "app_version": familytree.__version__,
                "exported_at": db.now_iso(),
                "schema_marker": _schema_marker(conn),
                "counts": {
                    "people": _count_table(conn, "people"),
                    "families": _count_table(conn, "families"),
                    "media_files": len(existing),
                    "media_missing": missing,
                },
            }
        finally:
            conn.close()
        media_root = db.MEDIA_DIR.resolve()
        with zipfile.ZipFile(dest_path, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                _MANIFEST_ENTRY, json.dumps(manifest, ensure_ascii=False, indent=2)
            )
            zf.write(snapshot, _DB_ENTRY)
            for resolved in existing:
                zf.write(
                    resolved, "media/" + resolved.relative_to(media_root).as_posix()
                )
    return manifest


def inspect_archive(archive_path: Path) -> dict:
    """Инспекция архива для превью UI и version guard: манифест + целостность zip.

    БЕЗ полной распаковки — только testzip() (CRC-проверка всех файлов) и
    чтение manifest.json. Возвращает {"manifest": {...}, "zip_ok": True,
    "archive": <путь>}.
    """
    path = Path(archive_path)
    if not path.is_file():
        raise BackupError(f"archive not found: {path}")
    try:
        with zipfile.ZipFile(path) as zf:
            bad = zf.testzip()
            if bad is not None:
                raise BackupError(f"archive is corrupted (first bad file: {bad})")
            names = zf.namelist()
            if _MANIFEST_ENTRY not in names:
                raise BackupError(f"archive has no {_MANIFEST_ENTRY}")
            raw = zf.read(_MANIFEST_ENTRY)
    except zipfile.BadZipFile as exc:
        raise BackupError(f"not a valid zip archive: {path} ({exc})") from exc
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BackupError(f"{_MANIFEST_ENTRY} is not valid JSON: {exc}") from exc
    if not isinstance(manifest, dict):
        raise BackupError(f"{_MANIFEST_ENTRY} must be a JSON object")
    version = manifest.get("app_version")
    if not isinstance(version, str) or not version.strip():
        raise BackupError(f"{_MANIFEST_ENTRY} has no valid app_version")
    if not isinstance(manifest.get("counts"), dict):
        raise BackupError(f"{_MANIFEST_ENTRY} has no counts object")
    return {"manifest": manifest, "zip_ok": True, "archive": str(path)}


def _safe_extract(archive_path: Path, dest_dir: Path) -> None:
    """Распаковка с защитой от zip-slip: абсолютные пути, буквы дисков и '..'
    в именах — reject (BackupError), распаковка НЕ производится."""
    with zipfile.ZipFile(archive_path) as zf:
        for info in zf.infolist():
            name = info.filename
            if (
                Path(name).is_absolute()
                or Path(name).drive
                or ".." in Path(name).parts
            ):
                raise BackupError(f"archive contains unsafe path: {name!r}")
        zf.extractall(dest_dir)


def _safety_backup() -> Optional[Path]:
    """Бэкап текущей БД ПЕРЕД заменой (паттерн миграций db.py):
    DATA_DIR/backups/<имя-БД>.pre-import-<ts> через copy2. None — свежая
    установка (текущей БД нет, бэкапировать нечего)."""
    if not db.DB_PATH.is_file():
        return None
    backup_dir = db.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"{db.DB_PATH.name}.pre-import-{ts}"
    shutil.copy2(db.DB_PATH, backup_path)
    return backup_path


def _replace_db(imported_db: Path) -> None:
    """Замена содержимого БД на месте через sqlite backup API.

    Почему не os.replace/rename: импорт может вызываться при работающем
    сервере (browser-режим) — на Windows живое соединение держит лок на
    db.DB_PATH, и файловая замена упала бы с PermissionError. С локами НЕ
    воюем: пишем постранично через целевое соединение (timeout=10, как в
    db._connect), затем TRUNCATE-чекпоинт.
    """
    target = sqlite3.connect(str(db.DB_PATH), timeout=10)
    try:
        source = sqlite3.connect(str(imported_db))
        try:
            source.backup(target)
            target.commit()
            target.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            source.close()
    finally:
        target.close()


def _overlay_dir(src_dir: Path, dst_root: Path) -> int:
    """Overlay-копия всех файлов src_dir в dst_root: одноимённые —
    перезапись, ЛИШНИЕ файлы в dst_root НЕ удаляются. Возвращает число
    скопированных файлов."""
    dst_root.mkdir(parents=True, exist_ok=True)
    count = 0
    for dirpath, _dirnames, filenames in os.walk(src_dir):
        for name in filenames:
            src_file = Path(dirpath) / name
            dst_file = dst_root / src_file.relative_to(src_dir)
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            count += 1
    return count


def _db_counts(db_path: Path) -> dict[str, int]:
    """counts people/families импортируемой БД (отсутствующая таблица — 0)."""
    conn = sqlite3.connect(str(db_path))
    try:
        return {
            "people": _count_table(conn, "people"),
            "families": _count_table(conn, "families"),
        }
    finally:
        conn.close()


def _check_folder_marker(copied_db: Path) -> None:
    """Version guard для импорта из папки (манифеста нет — app_version неизвестен).

    Единственный доступный маркер — PRAGMA user_version (в текущей схеме он 0:
    db.py его не ставит) — сравнивать не с чем, Proceed молча; ненулевое
    значение — БД из внешнего инструмента со своей нумерацией,
    несопоставимой с версией приложения: логируем и proceed. Сценарий по
    определению «новая версия приложения <- старая папка», additive-миграции
    догонят при рестарте. Открываем КОПИЮ (не источник!): ro-открытие WAL-БД
    могло бы создать -shm/-wal в каталоге источника.
    """
    try:
        conn = sqlite3.connect(str(copied_db))
        try:
            user_version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return  # копия не читается — маркера нет; ошибку даст _replace_db
    if user_version:
        print(
            f"[Kin Ledger] note: source DB user_version={user_version} is not "
            f"comparable with app version {familytree.__version__}; proceeding",
            flush=True,
        )


def _import_common(
    imported_db: Path, media_src: Optional[Path], source_label: str
) -> dict:
    """Общее ядро импорта: counts -> safety-бэкап -> замена БД на месте ->
    overlay медиа. Любой сбой ПОСЛЕ создания бэкапа — BackupError с подсказкой
    про бэкап (текущие данные восстановимы); до бэкапа ничего не задето."""
    backup_path: Optional[Path] = None
    try:
        counts = _db_counts(imported_db)
        backup_path = _safety_backup()
        _replace_db(imported_db)
        media_count = (
            _overlay_dir(media_src, db.MEDIA_DIR)
            if media_src is not None and media_src.is_dir()
            else 0
        )
    except (OSError, sqlite3.Error) as exc:
        detail = (
            f"; current data is safe in backup: {backup_path}" if backup_path else ""
        )
        raise BackupError(f"import from {source_label} failed: {exc}{detail}") from exc
    return {
        "people": counts["people"],
        "families": counts["families"],
        "media": media_count,
        "needs_restart": True,
    }


def import_from_archive(archive_path: Path) -> dict:
    """Импорт из .kinbackup: version guard -> распаковка в temp -> safety-бэкап
    -> замена БД на месте -> overlay медиа.

    KinLedger.ini, TOKEN_FILE и config НЕ трогаются. Возвращает
    {"people", "families", "media", "needs_restart": True}.
    """
    info = inspect_archive(archive_path)
    _check_version_guard(info["manifest"]["app_version"])
    path = Path(archive_path)
    with tempfile.TemporaryDirectory(prefix="kinledger_import_") as tmp:
        tmpdir = Path(tmp)
        _safe_extract(path, tmpdir)
        imported_db = tmpdir / _DB_ENTRY
        if not imported_db.is_file():
            raise BackupError(f"archive has no {_DB_ENTRY}")
        return _import_common(
            imported_db, tmpdir / "media", source_label=str(path)
        )


def import_from_folder(source_path: Path) -> dict:
    """Импорт из папки существующей установки (v0.1.0–0.2.0 или новее).

    Поиск БД по порядку: <path>/kinledger.db, <path>/data/kinledger.db,
    <path>/familytree.db, <path>/data/familytree.db (legacy-имена).

    Источник READ-ONLY: БД + WAL-спутники (-wal/-shm) копируются в temp и
    открывается копия — само открытие источника (даже read-only) недопустимо:
    для WAL-БД оно могло бы создать -shm/-wal в каталоге источника (требование
    — никаких новых файлов там).

    Version guard: манифеста у папки нет — см. _check_folder_marker (proceed +
    документирование). Медиа: каталог media рядом с найденной БД (в <path>/ или
    в <path>/data/) копируется ЦЕЛИКОМ (overlay, лишнее в цели не удаляется).
    KinLedger.ini, TOKEN_FILE и config НЕ трогаются.

    Возвращает ту же форму, что import_from_archive.
    """
    src = Path(source_path)
    if not src.is_dir():
        raise BackupError(f"source folder not found: {src}")
    db_file: Optional[Path] = None
    for rel in _FOLDER_DB_CANDIDATES:
        candidate = src / rel
        if candidate.is_file():
            db_file = candidate
            break
    if db_file is None:
        raise BackupError(
            f"no database file found in {src} (looked for: "
            + ", ".join(_FOLDER_DB_CANDIDATES)
            + ")"
        )
    with tempfile.TemporaryDirectory(prefix="kinledger_folder_") as tmp:
        tmpdir = Path(tmp)
        copied_db = tmpdir / db_file.name
        shutil.copy2(db_file, copied_db)
        for suffix in ("-wal", "-shm"):
            companion = db_file.with_name(db_file.name + suffix)
            if companion.is_file():
                shutil.copy2(companion, tmpdir / (db_file.name + suffix))
        _check_folder_marker(copied_db)
        media_src = db_file.parent / "media"
        return _import_common(
            copied_db,
            media_src if media_src.is_dir() else None,
            source_label=str(src),
        )
