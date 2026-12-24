"""Тесты backup-сервиса (волна feat/data-backup, пункт A): экспорт/инспекция/
импорт .kinbackup и импорт из папки. Только tmp_path (фикстура temp_db) —
прод и %APPDATA%\\KinLedger не трогаем."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

import familytree
from familytree import backup
from familytree import db as dbmod


# ---------- helpers ----------


def _seed(db, people_photos=(), media_files=()):
    """Минимальный контент: люди (+ их фото), семья, медиа-файлы на диске."""
    with db.get_db() as conn:
        for pid, photo in people_photos:
            conn.execute(
                "INSERT INTO people(id, name, photo) VALUES (?, ?, ?)",
                (pid, f"Person {pid}", photo),
            )
        if len(people_photos) >= 2:
            conn.execute(
                "INSERT INTO families(id, person_a, person_b, tree_id) VALUES (?, ?, ?, 't1')",
                ("f1", people_photos[0][0], people_photos[1][0]),
            )
        for mid, pid, rel in media_files:
            conn.execute(
                "INSERT INTO media(id, person_id, kind, title, source_path) "
                "VALUES (?, ?, 'photo', 'file', ?)",
                (mid, pid, rel),
            )
    for pid, rel in people_photos:
        if rel:
            _write_media_file(db, rel)
    for _mid, _pid, rel in media_files:
        _write_media_file(db, rel)


def _write_media_file(db, rel):
    path = db.DATA_DIR / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"jpeg-bytes")


def _ids(db, table):
    with db.get_db() as conn:
        return {r["id"] for r in conn.execute(f"SELECT id FROM {table}")}


# ---------- default_archive_name ----------


def test_default_archive_name_format():
    name = backup.default_archive_name()
    assert name.startswith(f"KinLedger-backup-{familytree.__version__}-")
    assert name.endswith(".kinbackup")
    assert len(name.split("-")) >= 4


# ---------- build_export ----------


def test_export_validity_counts_and_media_missing(temp_db):
    db = temp_db
    db.init_db()
    _seed(
        db,
        people_photos=[("p1", "media/p1/face.jpg"), ("p2", None)],
        media_files=[("m1", "p1", "media/p1/gallery.jpg")],
    )
    # строка медиа на файл, которого НЕТ на диске -> media_missing, экспорт не падает
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO media(id, person_id, kind, title, source_path) "
            "VALUES ('m2', 'p2', 'photo', 'gone', 'media/p2/broken.jpg')"
        )

    dest = db.DATA_DIR / "exports" / "x.kinbackup"
    manifest = backup.build_export(dest)

    assert zipfile.is_zipfile(dest)
    with zipfile.ZipFile(dest) as zf:
        names = set(zf.namelist())
    assert "manifest.json" in names
    assert "kinledger.db" in names
    assert names >= {"media/p1/face.jpg", "media/p1/gallery.jpg"}
    # медиа, не на диске (broken.jpg удалён), фиксируется и НЕ роняет экспорт
    assert manifest["counts"]["media_missing"] == ["media/p2/broken.jpg"]
    assert manifest["counts"]["people"] == 2
    assert manifest["counts"]["families"] == 1
    assert manifest["counts"]["media_files"] == 2
    assert manifest["app_version"] == familytree.__version__
    assert manifest["exported_at"]
    assert "people" in json.loads(manifest["schema_marker"])["tables"]


def test_export_without_db_raises(temp_db, tmp_path):
    # temp_db создаёт каталог, но БД нет (init_db не вызывался)
    with pytest.raises(backup.BackupError, match="database file not found"):
        backup.build_export(tmp_path / "x.kinbackup")


# ---------- round-trip export -> inspect -> import ----------


def test_roundtrip_export_inspect_import(temp_db, tmp_path):
    db = temp_db
    db.init_db()
    _seed(
        db,
        people_photos=[("p1", "media/p1/face.jpg"), ("p2", None)],
        media_files=[("m1", "p1", "media/p1/gallery.jpg")],
    )
    archive = tmp_path / "round.kinbackup"
    backup.build_export(archive)

    info = backup.inspect_archive(archive)
    assert info["zip_ok"] is True
    assert info["manifest"]["counts"]["people"] == 2
    assert info["manifest"]["app_version"] == familytree.__version__

    # «другая установка»: новые люди + медиафайл, которых не было в архиве
    _seed(db, people_photos=[("p9", None)])
    (db.MEDIA_DIR / "p9" / "extra.jpg").parent.mkdir(parents=True, exist_ok=True)
    (db.MEDIA_DIR / "p9" / "extra.jpg").write_bytes(b"extra")

    result = backup.import_from_archive(archive)
    assert result["needs_restart"] is True
    assert result["people"] == 2
    assert result["families"] == 1
    assert result["media"] == 2  # face.jpg + gallery.jpg из архива
    assert _ids(db, "people") == {"p1", "p2"}  # p9 (не из архива) стёрт заменой БД
    assert _ids(db, "families") == {"f1"}
    assert (db.MEDIA_DIR / "p1" / "face.jpg").is_file()
    assert (db.MEDIA_DIR / "p1" / "gallery.jpg").is_file()
    assert (db.MEDIA_DIR / "p9" / "extra.jpg").is_file()  # ЛИШНЕЕ не удалено
    backups = sorted((db.DATA_DIR / "backups").iterdir())
    assert len(backups) == 1
    assert backups[0].name.startswith("kinledger.db.pre-import-")
    assert backups[0].stat().st_size > 0


# ---------- inspect_archive guard-сценарии ----------


def test_inspect_archive_not_zip_raises(temp_db, tmp_path):
    bad = tmp_path / "bad.kinbackup"
    bad.write_bytes(b"not a zip")
    with pytest.raises(backup.BackupError, match="not a valid zip archive"):
        backup.inspect_archive(bad)


def test_inspect_archive_missing_manifest_raises(temp_db, tmp_path):
    archive = tmp_path / "nomanifest.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("kinledger.db", b"fake")
    with pytest.raises(backup.BackupError, match="has no manifest.json"):
        backup.inspect_archive(archive)


def test_inspect_archive_missing_file_raises(temp_db, tmp_path):
    with pytest.raises(backup.BackupError, match="archive not found"):
        backup.inspect_archive(tmp_path / "nope.kinbackup")


# ---------- version guard ----------


def _make_archive_with_version(archive, version):
    with zipfile.ZipFile(archive, "w") as zf:
        manifest = {"app_version": version, "counts": {"people": 0}}
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("kinledger.db", b"not a real db")


def test_version_guard_newer_rejected(temp_db, tmp_path):
    db = temp_db
    db.init_db()
    archive = tmp_path / "future.kinbackup"
    _make_archive_with_version(archive, "99.0.0")
    with pytest.raises(backup.BackupError, match="newer version"):
        backup.import_from_archive(archive)
    assert not (db.DATA_DIR / "backups").exists()  # guard срабатывает ДО бэкапа


def test_version_guard_older_or_equal_accepted(temp_db, tmp_path):
    db = temp_db
    db.init_db()
    _seed(db, people_photos=[("p1", None)])
    for version in ("0.0.1", familytree.__version__):
        archive = tmp_path / f"old-{version}.kinbackup"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("manifest.json", json.dumps({"app_version": version, "counts": {}}))
            conn = sqlite3.connect(str(tmp_path / f"src-{version}.db"))
            conn.executescript(dbmod.SCHEMA)
            conn.execute("INSERT INTO people(id, name) VALUES ('p1', 'From archive')")
            conn.commit()
            conn.close()
            zf.write(tmp_path / f"src-{version}.db", "kinledger.db")
        result = backup.import_from_archive(archive)
        assert result["needs_restart"] is True
        assert result["people"] == 1
        assert _ids(db, "people") == {"p1"}


@pytest.mark.parametrize("bad", ["abc", "", None, "1.2.x.4"])
def test_version_guard_invalid_rejected(temp_db, tmp_path, bad):
    db = temp_db
    db.init_db()
    archive = tmp_path / "bad-version.kinbackup"
    _make_archive_with_version(archive, bad)
    with pytest.raises(backup.BackupError):
        backup.import_from_archive(archive)
    assert not (db.DATA_DIR / "backups").exists()


# ---------- импорт из папки ----------


def _folder_import_case(temp_db, tmp_path, db_name, media_files):
    db = temp_db
    db.init_db()
    # «живая» цель: свои данные, которые замена сотрёт
    _seed(db, people_photos=[("live1", None)])
    # источник: старая установка с папки
    src = tmp_path / "source"
    (src / "data").mkdir(parents=True)
    conn = sqlite3.connect(str(src / "data" / db_name))
    conn.executescript(dbmod.SCHEMA)
    conn.execute("INSERT INTO people(id, name) VALUES ('p1', 'Old A')")
    conn.execute("INSERT INTO people(id, name) VALUES ('p2', 'Old B')")
    conn.execute("INSERT INTO families(id, person_a, person_b) VALUES ('f1', 'p1', 'p2')")
    conn.commit()
    conn.close()
    media_dir = src / "data" / "media"
    for rel, content in media_files:
        f = media_dir / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(content)

    before = _snapshot_dir(src)
    ini = db.DATA_DIR / "KinLedger.ini"
    ini.write_text("[test]")
    token = db.DATA_DIR / "token"
    token.write_text("secret")

    result = backup.import_from_folder(src)
    assert result["needs_restart"] is True
    assert result["people"] == 2
    assert result["families"] == 1
    assert result["media"] == len(media_files)
    assert _ids(db, "people") == {"p1", "p2"}
    assert _ids(db, "families") == {"f1"}
    for rel, _content in media_files:
        assert (db.MEDIA_DIR / rel).is_file()
    # источник read-only: ни одного нового/изменённого файла
    assert _snapshot_dir(src) == before
    # ini/token не тронуты
    assert ini.read_text() == "[test]"
    assert token.read_text() == "secret"
    # safety-бэкап создан (цель существовала)
    backups = list((db.DATA_DIR / "backups").glob("kinledger.db.pre-import-*"))
    assert len(backups) == 1


def _snapshot_dir(path):
    return {
        str(p.relative_to(path)): p.read_bytes()
        for p in sorted(path.rglob("*"))
        if p.is_file()
    }


def test_import_from_folder_legacy_familytree_name(temp_db, tmp_path):
    _folder_import_case(
        temp_db, tmp_path, "familytree.db", [("p1/old.jpg", b"old1")]
    )


def test_import_from_folder_kinledger_name(temp_db, tmp_path):
    _folder_import_case(
        temp_db,
        tmp_path,
        "kinledger.db",
        [("p1/old.jpg", b"old1"), ("p1/orphan.jpg", b"orphan")],
    )


def test_import_from_folder_copies_media_wholesale(temp_db, tmp_path):
    # лишнее в цели НЕ удаляется; файл-сирота источника копируется целиком
    db = temp_db
    db.init_db()
    src = tmp_path / "source"
    (src / "data" / "media" / "p1").mkdir(parents=True)
    conn = sqlite3.connect(str(src / "data" / "kinledger.db"))
    conn.executescript(dbmod.SCHEMA)
    conn.execute("INSERT INTO people(id, name) VALUES ('p1', 'Old')")
    conn.commit()
    conn.close()
    (src / "data" / "media" / "p1" / "orphan.jpg").write_bytes(b"orphan")
    (db.MEDIA_DIR / "p1" / "local_only.jpg").parent.mkdir(parents=True, exist_ok=True)
    (db.MEDIA_DIR / "p1" / "local_only.jpg").write_bytes(b"local")
    result = backup.import_from_folder(src)
    assert result["media"] == 1  # только файл источника (архивных ссылок нет)
    assert (db.MEDIA_DIR / "p1" / "local_only.jpg").is_file()  # не удалён
    assert (db.MEDIA_DIR / "p1" / "orphan.jpg").is_file()


def test_import_from_folder_wal_source_is_readonly(temp_db, tmp_path):
    # WAL-источник с активным -wal: импорт не создаёт файлов в каталоге источника
    src = tmp_path / "source"
    src.mkdir()
    conn = sqlite3.connect(str(src / "kinledger.db"))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(dbmod.SCHEMA)
    conn.execute("INSERT INTO people(id, name) VALUES ('p1', 'WAL')")
    conn.commit()  # данные остаются в -wal до checkpoint
    before = _snapshot_dir(src)
    result = backup.import_from_folder(src)
    assert result["people"] == 1
    assert _snapshot_dir(src) == before  # ни -wal/-shm не созданы в источнике
    conn.close()


def test_import_from_folder_no_db_raises(temp_db, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(backup.BackupError, match="no database file found"):
        backup.import_from_folder(empty)


def test_import_from_folder_missing_dir_raises(temp_db, tmp_path):
    with pytest.raises(backup.BackupError, match="source folder not found"):
        backup.import_from_folder(tmp_path / "ghost")


# ---------- safety-бэкап ----------


def test_import_creates_safety_backup_before_replace(temp_db, tmp_path):
    db = temp_db
    db.init_db()
    _seed(db, people_photos=[("p1", None)])
    archive = tmp_path / "x.kinbackup"
    backup.build_export(archive)
    # живая БД расходится с архивом: п.2 появится только в бэкапе
    _seed(db, people_photos=[("p2", None)])
    result = backup.import_from_archive(archive)
    assert result["needs_restart"] is True
    assert _ids(db, "people") == {"p1"}  # архив заменил данные
    backups = list((db.DATA_DIR / "backups").glob("kinledger.db.pre-import-*"))
    assert len(backups) == 1
    # бэкап содержит ПРЕДЫДУЩЕЕ состояние (p1 + p2), а не импортированное
    restored = sqlite3.connect(str(backups[0]))
    try:
        ids = {r[0] for r in restored.execute("SELECT id FROM people")}
    finally:
        restored.close()
    assert ids == {"p1", "p2"}


# ---------- zip-slip ----------


def test_zip_slip_rejected(temp_db, tmp_path):
    db = temp_db
    db.init_db()
    archive = tmp_path / "evil.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"app_version": familytree.__version__, "counts": {}}))
        zf.writestr("kinledger.db", b"fake")
        zf.writestr("../evil.txt", b"boom")
    with pytest.raises(backup.BackupError, match="unsafe path"):
        backup.import_from_archive(archive)
    assert not (db.DATA_DIR.parent / "evil.txt").exists()
    assert not (tmp_path / "evil.txt").exists()


# ===========================================================================
# Пограничное покрытие (задача владельца 24.12.2026: null/пустые значения,
# граничные версии/пути/архивы, все поля манифеста и ответа). Стиль — как в
# существующих секциях: temp_db + tmp_path, ясные docstring граничного случая.
# ===========================================================================


def _make_importable_archive(archive, version, people=("p1",)):
    """Архив, который проходит version guard и распаковку: манифест +
    настоящая БД (полная схема dbmod.SCHEMA) с указанными людьми."""
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": version, "counts": {"people": len(people)}}),
        )
        src = archive.with_suffix(".src.db")
        conn = sqlite3.connect(str(src))
        conn.executescript(dbmod.SCHEMA)
        for pid in people:
            conn.execute(
                "INSERT INTO people(id, name) VALUES (?, ?)", (pid, f"From {pid}")
            )
        conn.commit()
        conn.close()
        zf.write(src, "kinledger.db")


# ---------- null и пустые значения ----------


def test_export_empty_db_zero_counts(temp_db, tmp_path):
    """Пустая БД (init_db без контента): экспорт не падает, все counts нулевые,
    media_missing пуст; в архиве только manifest+db (записей media/ нет).
    Пустой архив round-trip'ится: импорт возвращает нули и needs_restart."""
    db = temp_db
    db.init_db()
    dest = tmp_path / "empty.kinbackup"
    manifest = backup.build_export(dest)
    assert manifest["counts"] == {
        "people": 0,
        "families": 0,
        "media_files": 0,
        "media_missing": [],
    }
    with zipfile.ZipFile(dest) as zf:
        assert set(zf.namelist()) == {"manifest.json", "kinledger.db"}
    result = backup.import_from_archive(dest)
    assert result == {"people": 0, "families": 0, "media": 0, "needs_restart": True}


def test_export_null_and_empty_media_values(temp_db):
    """NULL и '' в source_path/photo/photo_alt — НЕ медиа-ссылки и НЕ missing:
    экспорт не падает, media_missing пуст, media_files 0."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO people(id, name, photo, photo_alt) VALUES ('p1', 'P', NULL, '')"
        )
        conn.execute(
            "INSERT INTO media(id, person_id, kind, title, source_path) "
            "VALUES ('m1', 'p1', 'photo', 'null-src', NULL)"
        )
        conn.execute(
            "INSERT INTO media(id, person_id, kind, title, source_path) "
            "VALUES ('m2', 'p1', 'photo', 'empty-src', '')"
        )
    manifest = backup.build_export(db.DATA_DIR / "nulls.kinbackup")
    assert manifest["counts"]["people"] == 1
    assert manifest["counts"]["media_files"] == 0
    assert manifest["counts"]["media_missing"] == []


# ---------- version guard: граничные версии ----------


def test_version_guard_component_padding(temp_db, tmp_path):
    """Выравнивание кортежей по длине: версия с МЕНЬШИМ числом компонентов
    (дополняется нулями) не считается новее — импорт проходит; версия с
    заведомо большим первым компонентом — отклоняется."""
    db = temp_db
    db.init_db()
    parts = [int(p) for p in familytree.__version__.split(".")]
    shorter = ".".join(str(p) for p in parts[:-1]) or "0"
    archive_ok = tmp_path / "shorter.kinbackup"
    _make_importable_archive(archive_ok, shorter, people=("sp1",))
    result = backup.import_from_archive(archive_ok)
    assert result["people"] == 1
    newer = f"{parts[0] + 1}.0"
    archive_new = tmp_path / "newer.kinbackup"
    _make_archive_with_version(archive_new, newer)
    with pytest.raises(backup.BackupError, match="newer version"):
        backup.import_from_archive(archive_new)


@pytest.mark.parametrize("variant", ["whitespace", "leading-zeros", "fewer-parts"])
def test_version_guard_normalization_accepts(temp_db, tmp_path, variant):
    """Нормализация версии в guard: пробелы (' 0.2.2 '), ведущие нули
    ('0.02.02') и меньшее число компонентов — эквивалентны текущей,
    импорт разрешён (guard сравнивает числа, а не строки)."""
    db = temp_db
    db.init_db()
    parts = familytree.__version__.split(".")
    if variant == "whitespace":
        version = " " + familytree.__version__ + " "
    elif variant == "leading-zeros":
        version = ".".join("0" + p for p in parts)
    else:
        version = ".".join(parts[:-1]) or "0"
    archive = tmp_path / f"norm-{variant}.kinbackup"
    _make_importable_archive(archive, version, people=("n1",))
    result = backup.import_from_archive(archive)
    assert result["needs_restart"] is True
    assert _ids(db, "people") == {"n1"}


def test_default_archive_name_odd_version(monkeypatch):
    """Странная версия модуля (пустая строка; версия с пробелом):
    default_archive_name не падает, имя всё ещё заканчивается на .kinbackup."""
    monkeypatch.setattr(familytree, "__version__", "")
    name = backup.default_archive_name()
    assert name.startswith("KinLedger-backup-")
    assert name.endswith(".kinbackup")
    monkeypatch.setattr(familytree, "__version__", "2.0.0-rc 1")
    name = backup.default_archive_name()
    assert "2.0.0-rc 1" in name
    assert name.endswith(".kinbackup")


# ---------- inspect: манифест — все поля ----------


def test_inspect_manifest_missing_counts(temp_db, tmp_path):
    """Манифест без counts (поле обязательно для превью UI) — reject."""
    archive = tmp_path / "nocounts.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"app_version": familytree.__version__}))
        zf.writestr("kinledger.db", b"x")
    with pytest.raises(backup.BackupError, match="no counts object"):
        backup.inspect_archive(archive)


@pytest.mark.parametrize(
    "manifest",
    [
        {"counts": {}},                        # поле app_version отсутствует
        {"app_version": "", "counts": {}},     # пустая строка
        {"app_version": None, "counts": {}},   # null
        {"app_version": 123, "counts": {}},    # не строка
        {"app_version": "   ", "counts": {}},  # только пробелы
    ],
    ids=["missing", "empty", "null", "number", "spaces"],
)
def test_inspect_manifest_invalid_app_version(temp_db, tmp_path, manifest):
    """app_version манифеста: отсутствующий/пустой/null/не-строка/пробелы —
    reject с понятным сообщением (guard по нему работает только по строке)."""
    archive = tmp_path / "bad-version-field.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("kinledger.db", b"x")
    with pytest.raises(backup.BackupError, match="no valid app_version"):
        backup.inspect_archive(archive)


def test_inspect_manifest_not_object(temp_db, tmp_path):
    """manifest.json — JSON-массив, а не объект — reject."""
    archive = tmp_path / "arr.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("manifest.json", "[1, 2, 3]")
    with pytest.raises(backup.BackupError, match="must be a JSON object"):
        backup.inspect_archive(archive)


def test_inspect_manifest_invalid_json(temp_db, tmp_path):
    """manifest.json — битый JSON — reject (не падает неформатированной ошибкой)."""
    archive = tmp_path / "broken-json.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("manifest.json", "{not json at all")
    with pytest.raises(backup.BackupError, match="not valid JSON"):
        backup.inspect_archive(archive)


def test_inspect_corrupted_zip(temp_db, tmp_path):
    """Повреждённые байты внутри zip (CRC/распаковка) — BackupError
    ('corrupted' или 'not a valid zip' — в зависимости от места повреждения)."""
    db = temp_db
    db.init_db()
    _seed(db, people_photos=[("p1", "media/p1/face.jpg")])
    archive = tmp_path / "corrupt.kinbackup"
    backup.build_export(archive)
    raw = bytearray(archive.read_bytes())
    raw[len(raw) // 2] ^= 0xFF  # битый байт в середине файла (сжатый поток записи)
    archive.write_bytes(bytes(raw))
    with pytest.raises(backup.BackupError, match="corrupt|valid zip"):
        backup.inspect_archive(archive)


# ---------- импорт архива: граничные архивы и пути ----------


def test_import_archive_no_db_entry(temp_db, tmp_path):
    """Архив с манифестом, но БЕЗ kinledger.db — reject; данные не задеты,
    safety-бэкап не создан (сбой происходит до него)."""
    db = temp_db
    db.init_db()
    _seed(db, people_photos=[("p1", None)])
    archive = tmp_path / "nodb.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": familytree.__version__, "counts": {}}),
        )
        zf.writestr("readme.txt", b"no db inside")
    with pytest.raises(backup.BackupError, match="has no kinledger.db"):
        backup.import_from_archive(archive)
    assert _ids(db, "people") == {"p1"}
    assert not (db.DATA_DIR / "backups").exists()


def test_import_archive_extra_files_ignored(temp_db, tmp_path):
    """Лишние файлы в архиве (не manifest/db/media) импорту не мешают."""
    db = temp_db
    db.init_db()
    archive = tmp_path / "extra.kinbackup"
    _make_importable_archive(archive, familytree.__version__, people=("e1",))
    with zipfile.ZipFile(archive, "a") as zf:
        zf.writestr("readme.txt", b"extra entry")
    result = backup.import_from_archive(archive)
    assert result["people"] == 1
    assert result["media"] == 0
    assert _ids(db, "people") == {"e1"}


def test_import_archive_missing_raises(temp_db):
    """Путь к архиву не существует — BackupError 'archive not found'
    (а не файл-системная ошибка наружу)."""
    with pytest.raises(backup.BackupError, match="archive not found"):
        backup.import_from_archive(temp_db.DATA_DIR / "ghost.kinbackup")


def test_import_archive_very_long_path_raises(temp_db):
    """Очень длинный путь (300 символов): понятная BackupError без падения ОС."""
    long_name = "L" * 300 + ".kinbackup"
    with pytest.raises(backup.BackupError, match="archive not found"):
        backup.import_from_archive(temp_db.DATA_DIR / long_name)


def test_import_fresh_install_creates_db_without_backup(temp_db, tmp_path):
    """Свежая установка (файла БД НЕТ): импорт создаёт БД из архива;
    safety-бэкап не нужен и не создаётся (_safety_backup -> None)."""
    db = temp_db  # init_db НЕ вызывали — файла БД нет
    assert not db.DB_PATH.is_file()
    archive = tmp_path / "fresh.kinbackup"
    _make_importable_archive(archive, familytree.__version__, people=("f1",))
    result = backup.import_from_archive(archive)
    assert result == {"people": 1, "families": 0, "media": 0, "needs_restart": True}
    assert db.DB_PATH.is_file()
    assert not (db.DATA_DIR / "backups").exists()


# ---------- импорт из папки: граничные источники ----------


def test_import_folder_garbage_db_raises(temp_db, tmp_path):
    """Файл с именем kinledger.db, но НЕ SQLite: BackupError с понятным текстом;
    текущие данные целы (сбой в _replace_db; до бэкапа дело не доходит —
    _db_counts не мутирует данные)."""
    db = temp_db
    db.init_db()
    _seed(db, people_photos=[("live1", None)])
    src = tmp_path / "src"
    src.mkdir()
    (src / "kinledger.db").write_bytes(b"this is definitely not sqlite")
    with pytest.raises(backup.BackupError, match="import from .* failed"):
        backup.import_from_folder(src)
    assert _ids(db, "people") == {"live1"}


def test_import_folder_reduced_schema(temp_db, tmp_path):
    """Источник с урезанной схемой (только people): импорт проходит,
    families=0; полная схема догонит additive-миграциями после рестарта."""
    db = temp_db
    db.init_db()
    src = tmp_path / "src"
    src.mkdir()
    conn = sqlite3.connect(str(src / "kinledger.db"))
    conn.execute("CREATE TABLE people(id TEXT PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO people(id, name) VALUES ('r1', 'R1')")
    conn.execute("INSERT INTO people(id, name) VALUES ('r2', 'R2')")
    conn.commit()
    conn.close()
    result = backup.import_from_folder(src)
    assert result["people"] == 2
    assert result["families"] == 0
    assert result["needs_restart"] is True


# ---------- zip-slip: варианты имён записей ----------


def test_zip_slip_absolute_path_rejected(temp_db, tmp_path):
    """Абсолютный путь в записи архива (платформенно-независимо: путь из
    tempfile.gettempdir()) — reject до распаковки, файл нигде не создан."""
    db = temp_db
    db.init_db()
    evil = str(Path(os.path.join(tempfile.gettempdir(), "kinledger-evil-abs.txt")))
    archive = tmp_path / "abs.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": familytree.__version__, "counts": {}}),
        )
        zf.writestr("kinledger.db", b"fake")
        zf.writestr(evil, b"boom")
    with pytest.raises(backup.BackupError, match="unsafe path"):
        backup.import_from_archive(archive)
    assert not Path(evil).exists()
    assert _ids(db, "people") == set()


@pytest.mark.skipif(
    sys.platform != "win32", reason="семантика drive/обратных слэшей pathlib — Windows"
)
def test_zip_slip_windows_variants_rejected(temp_db, tmp_path):
    """Windows-варианты zip-slip: обратные слеши с '..' и буквы дисков
    (C:\\ и C:/) — reject до распаковки; ни один файл не создан."""
    db = temp_db
    db.init_db()
    for idx, bad in enumerate(("data\\..\\evil.txt", "C:\\evil.txt", "C:/evil.txt")):
        archive = tmp_path / f"win-{idx}.kinbackup"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(
                "manifest.json",
                json.dumps({"app_version": familytree.__version__, "counts": {}}),
            )
            zf.writestr("kinledger.db", b"fake")
            zf.writestr(bad, b"boom")
        with pytest.raises(backup.BackupError, match="unsafe path"):
            backup.import_from_archive(archive)
    assert not (db.DATA_DIR.parent / "evil.txt").exists()
    assert not Path("C:\\evil.txt").exists()


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Known bug (24.12.2026): пустое имя записи zip не покрыто guard'ом "
        "_safe_extract — zipfile.extractall бросает ValueError "
        "('Empty filename'), эндпоинт отвечает 500 вместо 400. Proposed fix: "
        "в guard добавить 'not name' -> BackupError 'unsafe path'. "
        "Строго xfail: после фикса маркер снять (XPASS укажет)."
    ),
)
def test_zip_slip_empty_entry_name_rejected(temp_db, tmp_path):
    """Пустое имя записи ('' в zip) — должно отклоняться как unsafe path
    (сейчас: ValueError из extractall -> 500; см. reason)."""
    db = temp_db
    db.init_db()
    _seed(db, people_photos=[("p1", None)])
    archive = tmp_path / "empty-name.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": familytree.__version__, "counts": {}}),
        )
        zf.writestr("kinledger.db", b"fake")
        zf.writestr("", b"empty-name")
    with pytest.raises(backup.BackupError, match="unsafe path"):
        backup.import_from_archive(archive)
    assert _ids(db, "people") == {"p1"}
