"""Бэкап-сервис: экспорт/импорт данных Kin Ledger (.kinbackup + импорт из папки).

Волна feat/data-backup, пункт A — чистый сервис без HTTP/js_api (обвязка —
пункт B). С ветки feat/import-as-new-tree импорт ADDITIVE: данные источника
добавляются в текущую БД НОВЫМИ деревьями — существующие деревья/люди/семьи
не заменяются и не удаляются; при коллизиях ID создаются копии с новыми ID
(все ссылки remap'ятся), медиафайлы копируются под новые имена.

Формат .kinbackup (zip-контейнер):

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
import uuid
import zipfile
import zlib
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

# Ревью 25.12 (#6): лимиты распаковки .kinbackup — защита от zip-бомб.
# Легитимный архив содержит медиа (на файл: фото до 100 МБ, видео до 500 МБ —
# api.PHOTO_MAX_BYTES/VIDEO_MAX_BYTES), поэтому лимиты мягкие: суммарно 2 ГиБ
# распакованных байт и 50 000 записей. Дополнительно ratio-проверка: у
# легитимного архива сжатие умеренное (медиа уже сжато, снимок БД —
# сжимаемость SQLite), архивы с экстремальным сжатием (классическая zip-бомба
# вроде 42.zip: 42 КБ -> 4.5 ГБ) отклоняются. Ratio считается только для
# архивов >= 64 МиБ распакованных байт — на мелких архивах ratio шумный.
_MAX_EXTRACT_FILES = 50_000
_MAX_EXTRACT_TOTAL_BYTES = 2 * 1024 * 1024 * 1024  # 2 ГиБ
_MAX_EXTRACT_RATIO = 100
_RATIO_CHECK_MIN_BYTES = 64 * 1024 * 1024  # 64 МиБ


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
    # BadZipFile — битый центральный каталог/заголовок; zlib.error — битый
    # deflate-поток внутри testzip() (Python поднимает его наружу, не оборачивая
    # в BadZipFile): без этого ловца повреждённый архив давал бы 500 вместо
    # аккуратного BackupError/400. Найдено тестом test_inspect_corrupted_zip
    # при смене раскладки архива (колонка trees.notes, 25.12.2026).
    except (zipfile.BadZipFile, zlib.error) as exc:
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
    """Распаковка с защитой от zip-slip и zip-бомб (ревью 25.12 #6).

    Zip-slip: абсолютные пути, буквы дисков и '..' в именах — reject
    (BackupError), распаковка НЕ производится.
    Zip-бомба: до распаковки суммируются file_size всех записей и их число;
    превышение _MAX_EXTRACT_FILES / _MAX_EXTRACT_TOTAL_BYTES — reject. Ratio-
    проверка (распакованное/сжатое > _MAX_EXTRACT_RATIO, для архивов >=
    _RATIO_CHECK_MIN_BYTES) отклоняет архивы с экстремальным сжатием,
    укладывающиеся в байтовый лимит. BackupError слой HTTP/MCP маппит в 400 —
    диск/память не исчерпываются.
    """
    with zipfile.ZipFile(archive_path) as zf:
        infos = zf.infolist()
        for info in infos:
            name = info.filename
            if (
                Path(name).is_absolute()
                or Path(name).drive
                or ".." in Path(name).parts
            ):
                raise BackupError(f"archive contains unsafe path: {name!r}")
        total_bytes = sum(info.file_size for info in infos)
        if len(infos) > _MAX_EXTRACT_FILES:
            raise BackupError(
                f"archive has too many entries: {len(infos)} "
                f"(limit {_MAX_EXTRACT_FILES})"
            )
        if total_bytes > _MAX_EXTRACT_TOTAL_BYTES:
            raise BackupError(
                f"archive expands to {total_bytes} bytes "
                f"(limit {_MAX_EXTRACT_TOTAL_BYTES}) — refusing to extract"
            )
        compressed_bytes = sum(info.compress_size for info in infos)
        if (
            total_bytes >= _RATIO_CHECK_MIN_BYTES
            and compressed_bytes > 0
            and total_bytes > _MAX_EXTRACT_RATIO * compressed_bytes
        ):
            ratio = total_bytes / compressed_bytes
            raise BackupError(
                f"archive compression ratio is {ratio:.0f}x "
                f"(limit {_MAX_EXTRACT_RATIO}x) — refusing to extract"
            )
        zf.extractall(dest_dir)


def _safety_backup() -> Optional[Path]:
    """Бэкап текущей БД ПЕРЕД импортом (паттерн миграций db.py):
    DATA_DIR/backups/<имя-БД>.pre-import-<ts> через copy2. None — свежая
    установка (текущей БД нет, бэкапировать нечего).

    С additive-импортом (feat/import-as-new-tree) бэкап — ПРЕДОСТЕРЕЖЕНИЕ, а
    не обязанность: импорт больше не удаляет и не заменяет данные цели.
    """
    if not db.DB_PATH.is_file():
        return None
    backup_dir = db.DATA_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_dir / f"{db.DB_PATH.name}.pre-import-{ts}"
    shutil.copy2(db.DB_PATH, backup_path)
    return backup_path


def _resolve_source_media(rel: str, media_root: Optional[Path]) -> Optional[Path]:
    """Локальный файл источника по значению source_path/photo (относительно
    data/ источника); None — внешнее значение, выход за пределы media_root
    источника или файла нет.

    Паритет db.media_file_for_source_path, но корень — media_root ИСТОЧНИКА
    (у цели свой MEDIA_DIR). Контур строгий: резолвим от media_root.parent и
    требуем СТРОГОГО потомка media_root (сам корень и '../'-выходы отклонены).
    """
    if not rel or _is_external(rel) or media_root is None:
        return None
    try:
        root = Path(media_root).resolve()
        candidate = (root.parent / rel).resolve()
        if candidate == root or root not in candidate.parents:
            return None
        return candidate if candidate.is_file() else None
    except (OSError, ValueError):
        return None


def _sanitize_media_name(name: str) -> str:
    """Безопасное имя файла (паритет api._safe_name, но без зависимости от
    api — backup не импортирует api): только \\w.\\-, без ведущих точек,
    не длиннее 100 символов."""
    clean = re.sub(r"[^\w.\-]+", "_", name, flags=re.UNICODE).lstrip(".")
    return clean[:100] or "file"


def _copy_source_media(
    src_people: list[dict],
    src_media: list[dict],
    media_root: Optional[Path],
    import_dir: str,
) -> dict[str, str]:
    """Копирует медиа-файлы источника в <DATA_DIR>/media/<import_dir>/ с
    сохранением подструктуры; возвращает {исходный rel: НОВЫЙ rel}.

    Копируются ВСЕ локальные ссылки источника (media.source_path +
    people.photo/photo_alt), даже если файла нет на диске — record получает
    новый rel в любом случае (старый rel цели мог указывать на ДРУГОЙ файл —
    удаление скопированной сущности не должно зацепить чужой файл).
    Источник только читается (shutil.copy2); дедупликация по resolved-пути.
    """
    rels: list[str] = []
    for person in src_people:
        for value in (person.get("photo"), person.get("photo_alt")):
            if value:
                rels.append(value)
    for row in src_media:
        value = row.get("source_path")
        if value:
            rels.append(value)
    mapping: dict[str, str] = {}
    if not rels:
        return mapping
    root = Path(media_root).resolve() if media_root else None
    dest_root = db.MEDIA_DIR / import_dir
    seen: set[Path] = set()
    for rel in dict.fromkeys(rels):
        src_file = _resolve_source_media(rel, media_root)
        sub = rel[len("media/"):] if rel.startswith("media/") else Path(rel).name
        new_rel = f"media/{import_dir}/{sub}"
        mapping[rel] = new_rel
        if src_file is None or src_file in seen or root is None:
            continue
        seen.add(src_file)
        dest = dest_root / sub
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists():  # коллизия имён практически невозможна, но не перетираем
            shutil.copy2(src_file, dest)
    return mapping


def _text(value: object) -> str:
    """Текстовое значение для вставки: None/не-строка -> '' (модели Person/
    Media требуют str — NULL из ручной БД источника не должен ломать ответы)."""
    return value if isinstance(value, str) else ""


def _rows(conn: sqlite3.Connection, table: str) -> list[dict]:
    """Все строки таблицы как dict; отсутствующая/нечитаемая таблица (legacy-
    схема источника) -> []."""
    try:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table}").fetchall()]
    except sqlite3.Error:
        return []


def _table_names(conn: sqlite3.Connection) -> set[str]:
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    except sqlite3.Error:
        return set()
    return {r[0] for r in rows}


def _source_family_name(src: sqlite3.Connection) -> str:
    """family_name источника (meta) для имени дерева-сирот; пусто — нет."""
    try:
        row = src.execute(
            "SELECT value FROM meta WHERE key = 'family_name'"
        ).fetchone()
    except sqlite3.Error:
        row = None
    return (row[0] or "") if row else ""


def _target_family_name() -> str:
    """family_name целевой БД (meta) — второй кандидат имени дерева-сирот."""
    try:
        with sqlite3.connect(str(db.DB_PATH), timeout=10) as conn:
            row = conn.execute(
                "SELECT value FROM meta WHERE key = 'family_name'"
            ).fetchone()
    except sqlite3.Error:
        row = None
    return (row[0] or "") if row else ""


def _additive_copy(imported_db: Path, media_root: Optional[Path]) -> dict[str, int]:
    """Additive-копия источника в ЦЕЛУЮ БД: новые деревья, новые ID, remap
    всех ссылок (feat/import-as-new-tree).

    Правило владельца: «пусть даже ID такие же — пусть копия создаётся» —
    КАЖДАЯ копируемая запись получает НОВЫЙ uuid; существующие записи цели не
    перезаписываются и не удаляются НИКОГДА. Коллизий ID внутри цели не
    возникает по построению (uuid4), ссылки переназначаются через maps:
    people.tree_id / families.person_a/person_b/tree_id /
    parent_child.parent_id/child_id / bio_blocks.person_id /
    media.person_id / media.source_path + url / people.photo/photo_alt.

    Медиа: файлы источника копируются в media/<import-dir>/ под НОВЫЕ имена
    (пер-импортный каталог + sanitised basename), source_path/url обновляются.
    meta НЕ копируется (глобальные настройки цели). Люди с tree_id NULL/
    неизвестным (legacy-источник до trees) — в ОДНО новом дерево-сироту.
    Все вставки — в одной транзакции цели: сбой -> полный откат.
    """
    # Свежая цель (схемы НЕТ — файл БД отсутствует или пуста): инициализируем
    # схему ДО копирования (init_db идемпотентен: CREATE IF NOT EXISTS +
    # миграции no-op на initialised БД). Раньше импорт заменял БД целиком —
    # схема цели приходила из архива; additive-импорт добавляет в СУЩЕСТВУЮ
    # схему, а на fresh-install её нужно создать. Файл НЕ создаём до init_db:
    # _rename_legacy_db переименует familytree.db только если целевого файла
    # нет (иначе legacy-данные fresh-install остались бы не подхвачены).
    has_schema = False
    if db.DB_PATH.is_file():
        probe = sqlite3.connect(str(db.DB_PATH))
        try:
            has_schema = probe.execute(
                "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'trees'"
            ).fetchone()[0]
        except sqlite3.Error:
            has_schema = 0
        finally:
            probe.close()
    if not has_schema:
        db.init_db()

    src = sqlite3.connect(str(imported_db))
    src.row_factory = sqlite3.Row  # dict(r) в _rows/_table_names
    dst = sqlite3.connect(str(db.DB_PATH), timeout=10)
    dst.execute("PRAGMA foreign_keys = ON")
    try:
        # Валидация источника до любых записей в цель: файл, не являющийся
        # SQLite («мусор»), падает здесь — цель не тронута. Урезанные схемы
        # (отсутствующие таблицы) читаются как пустые (_rows/_table_names).
        src.execute("SELECT count(*) FROM sqlite_master").fetchone()
        src_tables = _table_names(src)
        src_trees = _rows(src, "trees") if "trees" in src_tables else []
        src_people = _rows(src, "people")
        src_families = _rows(src, "families") if "families" in src_tables else []
        src_links = (
            _rows(src, "parent_child") if "parent_child" in src_tables else []
        )
        src_blocks = _rows(src, "bio_blocks") if "bio_blocks" in src_tables else []
        src_media = _rows(src, "media") if "media" in src_tables else []

        # 1. Карты ID: старое -> НОВОЕ (всегда новое — копия, не замена).
        tree_map = {t["id"]: uuid.uuid4().hex for t in src_trees if t.get("id")}
        person_map = {p["id"]: uuid.uuid4().hex for p in src_people if p.get("id")}
        family_map = {f["id"]: uuid.uuid4().hex for f in src_families if f.get("id")}
        block_map = {b["id"]: uuid.uuid4().hex for b in src_blocks if b.get("id")}
        media_map = {m["id"]: uuid.uuid4().hex for m in src_media if m.get("id")}

        # 2. Люди без дерева (NULL/неизвестный tree_id) -> одно новое дерево.
        orphan_tree_id: Optional[str] = None
        has_orphans = any(
            not p.get("tree_id") or p["tree_id"] not in tree_map
            for p in src_people
        )
        if has_orphans:
            orphan_tree_id = uuid.uuid4().hex
            name = _source_family_name(src) or _target_family_name() or "Семья"
            dst.execute(
                "INSERT INTO trees(id, name, created_at) VALUES(?, ?, ?)",
                (orphan_tree_id, name, db.now_iso()),
            )

        # 3. Медиа-файлы: копирование ДО вставок (сбой копирования не трогает БД).
        import_dir = f"import-{uuid.uuid4().hex[:12]}"
        file_map = _copy_source_media(src_people, src_media, media_root, import_dir)

        def _new_media_rel(rel: object) -> str:
            """Новый rel для локального значения source_path/photo; внешнее/
            пустое — как есть."""
            if not rel or _is_external(rel):
                return rel
            return file_map.get(rel, rel)

        # 4. Деревья источника (строки без id пропускаются — в tree_map их нет).
        for tree in src_trees:
            if not tree.get("id"):
                continue
            dst.execute(
                "INSERT INTO trees(id, name, created_at) VALUES(?, ?, ?)",
                (tree_map[tree["id"]], _text(tree.get("name")),
                 tree.get("created_at")),
            )

        # 5. Люди: tree_id/photo remap; bio-текст без блоков -> legacy-блок
        #    (вставка блока ПОСЛЕ вставки самого человека — FK person_id).
        block_people = {b.get("person_id") for b in src_blocks}
        pending_bio: list[tuple[str, str]] = []
        for person in src_people:
            if not person.get("id"):
                continue
            pid = person_map[person["id"]]
            tree_id = person.get("tree_id")
            if tree_id in tree_map:
                tree_id = tree_map[tree_id]
            elif orphan_tree_id:
                tree_id = orphan_tree_id
            bio = person.get("bio")
            # Источник с урезанной/legacy-схемой может принести NULL в bio:
            # колонка цели NOT NULL с 26.12.2026 — нормализуем в ''.
            if not isinstance(bio, str):
                bio = ""
            if bio.strip() and person["id"] not in block_people:
                # паритет миграции _migrate_bio_blocks: текст живёт в блоках
                pending_bio.append((pid, bio))
                bio = ""
            # photo: Optional[str] (NULL легален); не-строка из ручной БД -> NULL.
            photo = person.get("photo")
            if photo is not None and not isinstance(photo, str):
                photo = _text(photo) or None
            if isinstance(photo, str):
                photo = _new_media_rel(photo)
            # photo_alt: str по модели — None/не-строка -> ''.
            photo_alt = _text(_new_media_rel(person.get("photo_alt")))
            dst.execute(
                "INSERT INTO people(id, name, role, years, bio, gender, photo,"
                " photo_alt, last_name, first_name, middle_name, name_note,"
                " tree_id, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (pid, _text(person.get("name")), _text(person.get("role")),
                 _text(person.get("years")), bio, person.get("gender"),
                 photo, photo_alt,
                 _text(person.get("last_name")), _text(person.get("first_name")),
                 _text(person.get("middle_name")), _text(person.get("name_note")),
                 tree_id, person.get("created_at"), person.get("updated_at")),
            )

        # 5b. Legacy-блоки биографии (people уже вставлены — FK satisfied).
        for pid, bio in pending_bio:
            dst.execute(
                "INSERT INTO bio_blocks(id, person_id, category, ord, text,"
                " created_at, updated_at) VALUES(?, ?, 'legacy', 0, ?, ?, ?)",
                (uuid.uuid4().hex, pid, bio, db.now_iso(), db.now_iso()),
            )

        # 6. Семьи: партнёры remap; tree_id — мапа дерева либо дерево person_a.
        for family in src_families:
            if not family.get("id"):
                continue
            pa = person_map.get(family.get("person_a"))
            pb = person_map.get(family.get("person_b"))
            if pa is None or pb is None:
                continue  # broken-ссылка источника — строку пропускаем
            tree_id = family.get("tree_id")
            if tree_id not in tree_map:
                tree_id = dst.execute(
                    "SELECT tree_id FROM people WHERE id = ?", (pa,)
                ).fetchone()[0]
            dst.execute(
                "INSERT INTO families(id, person_a, person_b, marriage_date,"
                " end_date, end_reason, note, tree_id, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)",
                (family_map[family["id"]], pa, pb,
                 _text(family.get("marriage_date")), _text(family.get("end_date")),
                 _text(family.get("end_reason")), _text(family.get("note")),
                 tree_id, family.get("created_at"), family.get("updated_at")),
            )

        # 7. Рёбра родитель-потомок (INSERT OR IGNORE: дедуп внутри импорта).
        for link in src_links:
            parent = person_map.get(link.get("parent_id"))
            child = person_map.get(link.get("child_id"))
            if parent is None or child is None:
                continue
            dst.execute(
                "INSERT OR IGNORE INTO parent_child(parent_id, child_id)"
                " VALUES(?, ?)",
                (parent, child),
            )

        # 8. Блоки биографии.
        for block in src_blocks:
            if not block.get("id"):
                continue
            person = person_map.get(block.get("person_id"))
            if person is None:
                continue
            dst.execute(
                "INSERT INTO bio_blocks(id, person_id, category, ord, text,"
                " created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                (block_map[block["id"]], person, _text(block.get("category")),
                 block.get("ord"), _text(block.get("text")),
                 block.get("created_at"), block.get("updated_at")),
            )

        # 9. Медиа-записи: person_id remap, файл — новый rel, url паритетно.
        for row in src_media:
            if not row.get("id"):
                continue
            person = person_map.get(row.get("person_id"))
            source_path = row.get("source_path")
            new_rel = _new_media_rel(source_path)
            url = row.get("url")
            if isinstance(url, str) and url.startswith("/media/"):
                url = "/" + _new_media_rel(url[1:])
            if not url and isinstance(new_rel, str) and new_rel:
                url = f"/{new_rel}"  # модель Media требует str url
            dst.execute(
                "INSERT INTO media(id, person_id, kind, title, description,"
                " source_path, url, rotation, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (media_map[row["id"]], person, row.get("kind") or "doc",
                 _text(row.get("title")), _text(row.get("description")),
                 new_rel, url, row.get("rotation"), row.get("created_at")),
            )

        # Ревизия (автообновление фронта, 26.12.2026): импорт пишет своим
        # соединением (dst) в обход get_db — поднимаем счётчик явно, чтобы
        # фронт другого клиента увидел изменения (total_changes-хук get_db
        # сюда не дотягивается).
        db.bump_revision(dst)
        dst.commit()
        return {
            "trees": len(tree_map) + (1 if orphan_tree_id else 0),
            "people": sum(1 for p in src_people if p.get("id")),
            "families": sum(
                1 for f in src_families
                if f.get("id") and f.get("person_a") in person_map
                and f.get("person_b") in person_map
            ),
            "media": sum(1 for m in src_media if m.get("id")),
        }
    except BaseException:
        dst.rollback()
        raise
    finally:
        dst.close()
        src.close()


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
        return  # копия не читается — маркера нет; ошибку даст additive-копия
    if user_version:
        print(
            f"[Kin Ledger] note: source DB user_version={user_version} is not "
            f"comparable with app version {familytree.__version__}; proceeding",
            flush=True,
        )


def _import_common(
    imported_db: Path, media_src: Optional[Path], source_label: str
) -> dict:
    """Общее ядро ADDITIVE-импорта: safety-бэкап (precaution) -> additive-копия.

    Данные цели НЕ заменяются: существующие деревья/люди/семьи остаются на
    месте, источник добавляется НОВЫМИ деревьями (новые ID, remap ссылок).
    Любой сбой — BackupError с подсказкой про бэкап; транзакция additive-
    копии откатана, цель целa. needs_restart=False: additive-вставка видна
    работающему серверу сразу (per-request соединения, кэша нет) — подмены БД
    больше не происходит, перезапуск не требуется.
    """
    try:
        backup_path = _safety_backup()
    except OSError as exc:
        raise BackupError(f"import from {source_label} failed: {exc}") from exc
    detail = (
        f"; current data is safe in backup: {backup_path}" if backup_path else ""
    )
    try:
        stats = _additive_copy(imported_db, media_src)
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(
            f"import from {source_label} failed: {exc}{detail}"
        ) from exc
    return {
        "trees": stats["trees"],
        "people": stats["people"],
        "families": stats["families"],
        "media": stats["media"],
        "needs_restart": False,
    }


def import_from_archive(archive_path: Path) -> dict:
    """Импорт из .kinbackup: version guard -> распаковка в temp -> safety-
    бэкап (precaution) -> ADDITIVE-копия (новые деревья в текущую БД).

    KinLedger.ini, TOKEN_FILE и config НЕ трогаются. Существующие деревья и
    данные цели не изменяются. Возвращает
    {"trees", "people", "families", "media", "needs_restart": False}.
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
    — никаких новых файлов там). Медиа-файлы источника читаются напрямую
    (только чтение) и копируются в цель под НОВЫЕ имена.

    Version guard: манифеста у папки нет — см. _check_folder_marker (proceed +
    документирование). KinLedger.ini, TOKEN_FILE и config НЕ трогаются.

    ADDITIVE: данные цели не заменяются — деревья источника добавляются
    новыми деревьями (см. _additive_copy). Возвращает ту же форму, что
    import_from_archive.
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
