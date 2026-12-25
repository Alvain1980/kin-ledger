"""Тесты backup-сервиса (волна feat/data-backup, пункт A): экспорт/инспекция/
импорт .kinbackup и импорт из папки. ADDITIVE-импорт (feat/import-as-new-tree):
импорт ДОБАВЛЯЕТ деревья источника в текущую БД (новые ID, remap ссылок),
существующие данные не заменяются. Только tmp_path (фикстура temp_db) —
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


def _rows(db, table):
    """Все строки таблицы как dict (проверки additive-копии)."""
    with db.get_db() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table}")]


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

    # ADDITIVE (feat/import-as-new-tree): цель НЕ заменяется — p9 остаётся,
    # данные архива добавляются новыми деревьями (новые ID, remap ссылок).
    result = backup.import_from_archive(archive)
    assert result["needs_restart"] is False
    assert result["trees"] == 1  # люди архива без дерева -> одно дерево-сирота
    assert result["people"] == 2
    assert result["families"] == 1
    assert result["media"] == 1  # одна media-запись (gallery.jpg); face.jpg — photo people
    ids = _ids(db, "people")
    assert {"p1", "p2", "p9"} <= ids  # p9 (не из архива) НЕ стёрт
    assert len(ids) == 5  # 3 своих + 2 скопированных (новые ID)
    assert _ids(db, "families") >= {"f1"}
    # медиа цели на месте; скопированные файлы — под НОВЫМИ именами
    assert (db.MEDIA_DIR / "p1" / "face.jpg").is_file()
    assert (db.MEDIA_DIR / "p1" / "gallery.jpg").is_file()
    assert (db.MEDIA_DIR / "p9" / "extra.jpg").is_file()  # ЛИШНЕЕ не удалено
    copied = [
        r["source_path"]
        for r in _rows(db, "media")
        if r["source_path"] and r["source_path"].startswith("media/import-")
    ]
    assert len(copied) == 1  # media-записьgallery.jpg
    for rel in copied:
        # source_path — относительный от DATA_DIR (семантика store_upload)
        assert (db.DATA_DIR / rel).is_file()
    # photo скопированного человека — тоже новый файл (байты целы)
    copied_person = next(
        r for r in _rows(db, "people") if r["name"] == "Person p1" and r["id"] != "p1"
    )
    assert copied_person["photo"].startswith("media/import-")
    assert (db.DATA_DIR / copied_person["photo"]).read_bytes() == b"jpeg-bytes"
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
        assert result["needs_restart"] is False
        assert result["people"] == 1
        # ADDITIVE: цель (p1) сохранена; каждый прогон цикла добавляет копию.
        assert {"p1"} <= _ids(db, "people")
        assert len(_ids(db, "people")) >= 2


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
    """ADDITIVE-импорт из папки: цель не заменяется, источник добавляется.

    Источник: дерево t-src с людьми p1/p2 (семья f1); первый медиа-файл
    референсится фото p1 (импортируются ТОЛЬКО файлы, на которые есть ссылки
    из БД — инвариант экспорта; нессылочные файлы источника не копируются).
    Цель: живые данные (live1), которые импорт не трогает.
    """
    db = temp_db
    db.init_db()
    # «живая» цель: свои данные, которые импорт НЕ трогает
    _seed(db, people_photos=[("live1", None)])
    # источник: старая установка с папки
    src = tmp_path / "source"
    (src / "data").mkdir(parents=True)
    conn = sqlite3.connect(str(src / "data" / db_name))
    conn.executescript(dbmod.SCHEMA)
    conn.execute("INSERT INTO trees(id, name) VALUES ('t-src', 'Старое дерево')")
    first_photo = f"media/{media_files[0][0]}" if media_files else None
    conn.execute(
        "INSERT INTO people(id, name, tree_id, photo) VALUES ('p1', 'Old A', 't-src', ?)",
        (first_photo,),
    )
    conn.execute(
        "INSERT INTO people(id, name, tree_id) VALUES ('p2', 'Old B', 't-src')"
    )
    conn.execute(
        "INSERT INTO families(id, person_a, person_b, tree_id) VALUES ('f1', 'p1', 'p2', 't-src')"
    )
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
    assert result["needs_restart"] is False
    assert result["trees"] == 1
    assert result["people"] == 2
    assert result["families"] == 1
    assert result["media"] == 0  # media-строк в источнике нет (фото — поле people)
    # цель: live1 на месте; добавились 2 НОВЫХ id (копии p1/p2)
    ids = _ids(db, "people")
    assert "live1" in ids
    assert len(ids) == 3
    # семьи: добавленная копия f1 (у цели с одним человеком семьи нет)
    assert len(_ids(db, "families")) == 1
    # медиа: скопированный файл — под НОВЫМ именем в media/import-*/
    copied = [
        r["source_path"]
        for r in _rows(db, "media")
        if r["source_path"] and r["source_path"].startswith("media/import-")
    ]
    # в этом кейсе медиа-записей в источнике нет — копируется только фото p1
    # (один файл, записанный как people.photo, а не media-строка)
    assert len(copied) == 0
    if media_files:
        person_p1 = next(
            r for r in _rows(db, "people") if r["name"] == "Old A"
        )
        assert person_p1["photo"].startswith("media/import-")
        # source_path — относительный от DATA_DIR (семантика store_upload)
        assert (db.DATA_DIR / person_p1["photo"]).is_file()
        assert (db.DATA_DIR / person_p1["photo"]).read_bytes() == media_files[0][1]
    # источник read-only: ни одного нового/изменённого файла
    assert _snapshot_dir(src) == before
    # ini/token не тронуты
    assert ini.read_text() == "[test]"
    assert token.read_text() == "secret"
    # safety-бэкап создан как предостережение (цель существовала)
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


def test_import_from_folder_copies_only_referenced_media(temp_db, tmp_path):
    # ADDITIVE: копируются ТОЛЬКО файлы, на которые есть ссылки из БД
    # источника; ЛИШНЕЕ в цели НЕ удаляется; нессылочный файл источника
    # (orphan.jpg) НЕ импортируется (инвариант «медиа по ссылкам БД»).
    db = temp_db
    db.init_db()
    src = tmp_path / "source"
    (src / "data" / "media" / "p1").mkdir(parents=True)
    conn = sqlite3.connect(str(src / "data" / "kinledger.db"))
    conn.executescript(dbmod.SCHEMA)
    conn.execute(
        "INSERT INTO people(id, name, photo) VALUES ('p1', 'Old', 'media/p1/old.jpg')"
    )
    conn.commit()
    conn.close()
    (src / "data" / "media" / "p1" / "old.jpg").write_bytes(b"old1")
    (src / "data" / "media" / "p1" / "orphan.jpg").write_bytes(b"orphan")
    (db.MEDIA_DIR / "p1" / "local_only.jpg").parent.mkdir(parents=True, exist_ok=True)
    (db.MEDIA_DIR / "p1" / "local_only.jpg").write_bytes(b"local")
    result = backup.import_from_folder(src)
    assert result["people"] == 1
    assert result["media"] == 0  # медиа-строк нет; photo — люди-поле, не media
    assert (db.MEDIA_DIR / "p1" / "local_only.jpg").is_file()  # не удалён
    # orphan.jpg источника НЕ скопирован (нет ссылки из БД); glob может
    # зацепить каталоги — читаем только файлы
    imported = [
        p for p in db.MEDIA_DIR.glob("import-*/*")
        if p.is_file() and p.read_bytes() == b"orphan"
    ]
    assert imported == []
    # photo цели переназначен на новый файл с байтами old.jpg
    person = next(r for r in _rows(db, "people") if r["name"] == "Old")
    assert (db.DATA_DIR / person["photo"]).read_bytes() == b"old1"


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


def test_import_creates_safety_backup_before_import(temp_db, tmp_path):
    db = temp_db
    db.init_db()
    _seed(db, people_photos=[("p1", None)])
    archive = tmp_path / "x.kinbackup"
    backup.build_export(archive)
    # живая БД расходится с архивом: п.2 появится только в бэкапе
    _seed(db, people_photos=[("p2", None)])
    result = backup.import_from_archive(archive)
    assert result["needs_restart"] is False
    # ADDITIVE: цель (p1+p2) НЕ заменена — p1 архива добавлен копией сверх
    ids = _ids(db, "people")
    assert {"p1", "p2"} <= ids
    assert len(ids) == 3  # 2 своих + 1 копия из архива (в архиве был только p1)
    backups = list((db.DATA_DIR / "backups").glob("kinledger.db.pre-import-*"))
    assert len(backups) == 1
    # бэкап содержит ПРЕДЫДУЩЕЕ состояние (p1 + p2)
    restored = sqlite3.connect(str(backups[0]))
    try:
        restored_ids = {r[0] for r in restored.execute("SELECT id FROM people")}
    finally:
        restored.close()
    assert restored_ids == {"p1", "p2"}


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
    assert result == {
        "trees": 0,
        "people": 0,
        "families": 0,
        "media": 0,
        "needs_restart": False,
    }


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
    assert result["needs_restart"] is False
    # ADDITIVE: n1 добавлен копией с НОВЫМ id (старый id цели не используется)
    assert len(_ids(db, "people")) == 1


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
    # ADDITIVE: цель была пуста — добавился один человек с НОВЫМ id (не "e1")
    assert len(_ids(db, "people")) == 1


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
    """Свежая установка (файла БД НЕТ): additive-импорт сам инициализирует
    схему цели и добавляет данные архива; safety-бэкап не нужен и не
    создаётся (_safety_backup -> None — бэкапировать нечего)."""
    db = temp_db  # init_db НЕ вызывали — файла БД нет
    assert not db.DB_PATH.is_file()
    archive = tmp_path / "fresh.kinbackup"
    _make_importable_archive(archive, familytree.__version__, people=("f1",))
    result = backup.import_from_archive(archive)
    # f1 без tree_id -> одно дерево-сирота; БД создана (схема инициализирована)
    assert result == {
        "trees": 1,
        "people": 1,
        "families": 0,
        "media": 0,
        "needs_restart": False,
    }
    assert db.DB_PATH.is_file()
    assert len(_ids(db, "people")) == 1
    assert not (db.DATA_DIR / "backups").exists()


# ---------- импорт из папки: граничные источники ----------


def test_import_folder_garbage_db_raises(temp_db, tmp_path):
    """Файл с именем kinledger.db, но НЕ SQLite: BackupError с понятным текстом;
    текущие данные целы (валидация источника в _additive_copy — до каких-либо
    записей в цель; сбой в единой транзакции откатан)."""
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
    """Источник с урезанной схемой (только people): additive-импорт проходит —
    люди добавляются в одно дерево-сироту (tree_id в источнике отсутствует),
    families=0."""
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
    assert result["trees"] == 1  # сироты -> одно новое дерево
    assert result["needs_restart"] is False
    assert len(_ids(db, "people")) == 2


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


# ---------- zip-бомба: лимиты распаковки (ревью 25.12 #6) ----------


def test_zip_bomb_too_many_entries_rejected(temp_db, tmp_path, monkeypatch):
    """Число записей > _MAX_EXTRACT_FILES — reject до распаковки
    (BackupError -> 400), импорт не состоялся."""
    db = temp_db
    db.init_db()
    monkeypatch.setattr(backup, "_MAX_EXTRACT_FILES", 5)
    archive = tmp_path / "many.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": familytree.__version__, "counts": {}}),
        )
        zf.writestr("kinledger.db", b"fake")
        for i in range(5):
            zf.writestr(f"media/p1/f{i}.jpg", b"x")
    # 7 записей > лимита 5
    with pytest.raises(backup.BackupError, match="too many entries"):
        backup.import_from_archive(archive)
    assert _ids(db, "people") == set()


def test_zip_bomb_total_size_rejected(temp_db, tmp_path, monkeypatch):
    """Суммарный распакованный размер > _MAX_EXTRACT_TOTAL_BYTES — reject до
    распаковки (BackupError -> 400), импорт не состоялся."""
    db = temp_db
    db.init_db()
    monkeypatch.setattr(backup, "_MAX_EXTRACT_TOTAL_BYTES", 100)
    archive = tmp_path / "big.kinbackup"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": familytree.__version__, "counts": {}}),
        )
        zf.writestr("kinledger.db", b"fake")
        zf.writestr("media/p1/huge.jpg", b"x" * 200)
    with pytest.raises(backup.BackupError, match="expands to"):
        backup.import_from_archive(archive)
    assert _ids(db, "people") == set()


def test_zip_bomb_high_ratio_rejected(temp_db, tmp_path):
    """Классическая zip-бомба: 80 МиБ нулей, сжатие ~1000:1 — архив укладывается
    в байтовый лимит (2 ГиБ), но отклоняется ratio-проверкой; распаковка НЕ
    производится (BackupError -> 400)."""
    db = temp_db
    db.init_db()
    archive = tmp_path / "bomb.kinbackup"
    chunk = b"\x00" * (1024 * 1024)  # 1 МиБ нулей
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": familytree.__version__, "counts": {}}),
        )
        zf.writestr("kinledger.db", b"fake")
        with zf.open("media/p1/zero.bin", "w") as fh:
            for _ in range(80):  # 80 МиБ распакованных > ratio-floor 64 МиБ
                fh.write(chunk)
    with pytest.raises(backup.BackupError, match="compression ratio"):
        backup.import_from_archive(archive)
    assert _ids(db, "people") == set()


# ===========================================================================
# ADDITIVE-импорт (feat/import-as-new-tree): добавление новых деревьев,
# remap ID при коллизиях, медиа под новыми именами, read-only источник.
# ===========================================================================


def _write_source_install(root: Path, db_name: str = "kinledger.db") -> Path:
    """Источник-установка с двумя деревьями и контентом с ФИКСИРОВАННЫМИ id
    (коллизии с целью): деревья t1/t2, люди p1/p2/p3, семья f1(p1,p2),
    ребро p1->p2, bio-блок b1(p2), медиа-строка m1(p1) + файлы на диске.
    Возвращает путь к каталогу источника."""
    src = root
    (src / "data" / "media" / "p1").mkdir(parents=True)
    (src / "data" / "media" / "p2").mkdir(parents=True)
    (src / "data" / "media" / "p1" / "face.jpg").write_bytes(b"SRC-FACE")
    (src / "data" / "media" / "p2" / "doc.pdf").write_bytes(b"SRC-DOC")
    conn = sqlite3.connect(str(src / "data" / db_name))
    conn.executescript(dbmod.SCHEMA)
    conn.execute("INSERT INTO trees(id, name) VALUES ('t1', 'Реальны')")
    conn.execute("INSERT INTO trees(id, name) VALUES ('t2', 'Друзья')")
    conn.execute(
        "INSERT INTO people(id, name, tree_id, photo) VALUES ('p1', 'Реал', 't1', 'media/p1/face.jpg')"
    )
    conn.execute(
        "INSERT INTO people(id, name, tree_id) VALUES ('p2', 'Друг', 't2')"
    )
    conn.execute(
        "INSERT INTO people(id, name) VALUES ('p3', 'Сирота')"
    )  # без дерева -> дерево-сирота при импорте
    conn.execute(
        "INSERT INTO families(id, person_a, person_b, tree_id) VALUES ('f1', 'p1', 'p2', 't1')"
    )
    conn.execute("INSERT INTO parent_child(id, parent_id, child_id) VALUES (1, 'p1', 'p2')")
    conn.execute(
        "INSERT INTO bio_blocks(id, person_id, category, ord, text) VALUES ('b1', 'p2', 'life', 0, 'Блок p2')"
    )
    conn.execute(
        "INSERT INTO media(id, person_id, kind, title, source_path, url, rotation) "
        "VALUES ('m1', 'p1', 'photo', 'face', 'media/p1/face.jpg', '/media/p1/face.jpg', 90)"
    )
    conn.commit()
    conn.close()
    return src


def test_additive_import_preserves_existing_and_adds_trees(temp_db, tmp_path):
    """Цель с СУЩЕСТВУЮЩИМ деревом не тронута; деревья источника добавлены
    ОТДЕЛЬНЫМИ новыми деревьями (несколько деревьев источника — несколько
    деревьев цели); люди/семьи цели на месте."""
    db = temp_db
    db.init_db()
    # цель: своё дерево со своим контентом
    with db.get_db() as conn:
        conn.execute("INSERT INTO trees(id, name) VALUES ('t-live', 'Ивановы — Кузнецовы')")
        conn.execute(
            "INSERT INTO people(id, name, tree_id) VALUES ('p-live', 'Живой', 't-live')"
        )
    src = _write_source_install(tmp_path / "src")
    before = _snapshot_dir(src)

    result = backup.import_from_folder(src)
    # источник: 2 дерева + сирота p3 -> 3 новых дерева; 3 человека; 1 семья
    assert result["trees"] == 3
    assert result["people"] == 3
    assert result["families"] == 1
    assert result["needs_restart"] is False

    trees = {r["name"] for r in _rows(db, "trees")}
    assert "Ивановы — Кузнецовы" in trees  # дерево цели НА МЕСТЕ
    assert {"Реальны", "Друзья"} <= trees  # деревья источника добавлены
    people = {r["name"] for r in _rows(db, "people")}
    assert "Живой" in people  # человек цели НЕ стёрт
    assert {"Реал", "Друг", "Сирота"} <= people
    # семьи цели нет (один человек — _seed семью не создаёт) + копия f1
    assert len(_ids(db, "families")) == 1
    # источник read-only
    assert _snapshot_dir(src) == before


def test_additive_import_id_collision_remaps(temp_db, tmp_path):
    """Коллизия ID источника с целью: создаются КОПИИ с новыми ID;
    существующие записи НЕ перезаписываются; все ссылки remap'нуты
    (parent_child, families, bio_blocks, media, people.tree_id, photo)."""
    db = temp_db
    db.init_db()
    # цель: те же id, что будут в источнике (t1/p1/p2/f1/b1/m1)
    with db.get_db() as conn:
        conn.execute("INSERT INTO trees(id, name) VALUES ('t1', 'Целевое t1')")
        conn.execute(
            "INSERT INTO people(id, name, tree_id) VALUES ('p1', 'Целевой p1', 't1')"
        )
        conn.execute(
            "INSERT INTO people(id, name, tree_id) VALUES ('p2', 'Целевой p2', 't1')"
        )
        conn.execute(
            "INSERT INTO families(id, person_a, person_b, tree_id) VALUES ('f1', 'p1', 'p2', 't1')"
        )
        conn.execute(
            "INSERT INTO parent_child(id, parent_id, child_id) VALUES (1, 'p1', 'p2')"
        )
        conn.execute(
            "INSERT INTO bio_blocks(id, person_id, category, ord, text) VALUES ('b1', 'p1', 'life', 0, 'Целевой блок')"
        )
        conn.execute(
            "INSERT INTO media(id, person_id, kind, title, source_path, url) "
            "VALUES ('m1', 'p1', 'photo', 'Целевое медиа', NULL, NULL)"
        )
    src = _write_source_install(tmp_path / "src")

    result = backup.import_from_folder(src)
    assert result["trees"] == 3
    assert result["people"] == 3

    # существующие записи НЕ перезаписаны (id цели сохранили свои имена)
    by_id = {r["id"]: r for r in _rows(db, "people")}
    assert by_id["p1"]["name"] == "Целевой p1"
    assert by_id["p2"]["name"] == "Целевой p2"
    trees = {r["id"]: r["name"] for r in _rows(db, "trees")}
    assert trees["t1"] == "Целевое t1"
    fam = next(r for r in _rows(db, "families") if r["id"] == "f1")
    assert {fam["person_a"], fam["person_b"]} == {"p1", "p2"}
    block = next(r for r in _rows(db, "bio_blocks") if r["id"] == "b1")
    assert block["text"] == "Целевой блок"
    media = next(r for r in _rows(db, "media") if r["id"] == "m1")
    assert media["title"] == "Целевое медиа"

    # копии источника: новые id, те же имена
    names = {r["name"] for r in _rows(db, "people")}
    assert {"Реал", "Друг", "Сирота"} <= names
    copied = {r["name"]: r for r in _rows(db, "people") if r["id"] not in ("p1", "p2")}
    assert copied["Реал"]["id"] not in ("p1", "p2")
    # семьи: копия f1 ссылается на НОВЫЕ id
    new_fams = [r for r in _rows(db, "families") if r["id"] != "f1"]
    assert len(new_fams) == 1
    assert new_fams[0]["person_a"] == copied["Реал"]["id"]
    assert new_fams[0]["person_b"] == copied["Друг"]["id"]
    # ребро: копия p1->p2 среди НОВЫХ id
    links = {(r["parent_id"], r["child_id"]) for r in _rows(db, "parent_child")}
    assert (copied["Реал"]["id"], copied["Друг"]["id"]) in links
    # bio-блок: копия для НОВОГО p2 (в источнике блок у p2)
    blocks = [r for r in _rows(db, "bio_blocks") if r["id"] != "b1"]
    assert any(b["person_id"] == copied["Друг"]["id"] and b["text"] == "Блок p2" for b in blocks)
    # медиа: копия m1 -> новый person_id + НОВЫЙ source_path/url
    new_media = [r for r in _rows(db, "media") if r["id"] != "m1"]
    assert len(new_media) == 1
    assert new_media[0]["person_id"] == copied["Реал"]["id"]
    assert new_media[0]["source_path"].startswith("media/import-")
    assert new_media[0]["url"] == "/" + new_media[0]["source_path"]
    # people.photo копии переназначен на новый файл
    assert copied["Реал"]["photo"].startswith("media/import-")


def test_additive_import_media_new_names_readonly(temp_db, tmp_path):
    """Медиа копируются в media/import-*/ под НОВЫМИ именами (байты целы),
    source_path/url обновлены; источник read-only байт-в-байт."""
    db = temp_db
    db.init_db()
    src = _write_source_install(tmp_path / "src")
    before = _snapshot_dir(src)

    result = backup.import_from_folder(src)
    assert result["media"] == 1  # одна медиа-строка источника

    new_media = [
        r for r in _rows(db, "media")
        if r["source_path"] and r["source_path"].startswith("media/import-")
    ]
    assert len(new_media) == 1
    rel = new_media[0]["source_path"]
    # НОВОЕ имя: не совпадает с исходным rel источника
    assert rel != "media/p1/face.jpg"
    # source_path — относительный от DATA_DIR (семантика store_upload)
    copied_file = db.DATA_DIR / rel
    assert copied_file.is_file()
    assert copied_file.read_bytes() == b"SRC-FACE"
    assert new_media[0]["url"] == "/" + rel
    # файлы цели не перезаписаны/не удалены (цель была пуста — проверяем,
    # что новый каталог импорта изолирован от per-person каталогов)
    assert not (db.MEDIA_DIR / "p1" / "face.jpg").exists()
    # источник read-only: ни нового, ни изменённого файла
    assert _snapshot_dir(src) == before


def test_additive_import_double_import_creates_two_copies(temp_db, tmp_path):
    """Повторный импорт ТОГО ЖЕ источника: второй набор деревьев/людей,
    коллизий нет (все id новые), данные цели и первого импорта целы."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        conn.execute("INSERT INTO trees(id, name) VALUES ('t-live', 'Живое')")
    src = _write_source_install(tmp_path / "src")

    first = backup.import_from_folder(src)
    second = backup.import_from_folder(src)
    assert first["trees"] == second["trees"] == 3
    # 1 живое дерево (без людей) + 3 + 3 = 7 деревьев; 3 + 3 = 6 человек
    assert len(_rows(db, "trees")) == 7
    assert len(_rows(db, "people")) == 6
    # люди цели и первого импорта не перезаписаны
    names = [r["name"] for r in _rows(db, "people")]
    assert sum(1 for n in names if n == "Реал") == 2  # два набора из двух импортов
    assert sum(1 for n in names if n == "Живой") == 0  # у цели было дерево без людей
