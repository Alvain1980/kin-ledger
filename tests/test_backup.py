"""Тесты backup-сервиса (волна feat/data-backup, пункт A): экспорт/инспекция/
импорт .kinbackup и импорт из папки. Только tmp_path (фикстура temp_db) —
прод и %APPDATA%\\KinLedger не трогаем."""

from __future__ import annotations

import json
import sqlite3
import zipfile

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
