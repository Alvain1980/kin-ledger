"""HTTP-обвязка backup-сервиса (волна feat/data-backup, пункт B).

Эндпоинты /api/backup/{export,import,inspect} под единой auth (ASGI-обёртка
wrap_auth поверх create_app — тот же слой, что и в проде). ADDITIVE-импорт
(feat/import-as-new-tree): /api/backup/import ДОБАВЛЯЕТ деревья источника в
текущую БД (существующие данные не заменяются; ответ — сколько добавилось).
Функциональные тесты — in-process TestClient без токена (конвенция
test_p2_uploads / test_p2_hardening); auth-тесты — wrap_auth + env
KINLEDGER_TOKEN (паттерн test_media_security).

Все данные — в tmp_path (фикстура temp_db): прод и %APPDATA%\\KinLedger
не трогаем. Ручной round-trip через живые эндпоинты — см. отчёт пункта B.
"""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile

import pytest

import familytree


# ---------- helpers ----------


def _seed_person(db, pid="p1", photo_rel=None, media_rel=None):
    """Минимальный контент: один человек (+ фото и медиа-файл на диске)."""
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO people(id, name, photo) VALUES (?, ?, ?)",
            (pid, "Person P1", photo_rel),
        )
        if media_rel:
            conn.execute(
                "INSERT INTO media(id, person_id, kind, title, source_path) "
                "VALUES (?, ?, 'photo', 'file', ?)",
                ("m1", pid, media_rel),
            )
    for rel in (photo_rel, media_rel):
        if rel:
            path = db.DATA_DIR / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"jpeg-bytes")


def _people_ids(db):
    with db.get_db() as conn:
        return {r["id"] for r in conn.execute("SELECT id FROM people")}


def _client(db):
    """In-process TestClient поверх create_app (lifespan: init_db + seed)."""
    from fastapi.testclient import TestClient
    from familytree.app import create_app

    return TestClient(create_app())


def _export_bytes(client) -> bytes:
    """GET /api/backup/export → байты архива (assert 200 внутри)."""
    r = client.get("/api/backup/export")
    assert r.status_code == 200, r.text
    return r.content


@pytest.fixture
def seeded(temp_db):
    """Temp БД с инициализацией и одним человеком с медиа."""
    db = temp_db
    db.init_db()
    _seed_person(db, photo_rel="media/p1/face.jpg", media_rel="media/p1/gallery.jpg")
    return db


# ---------- GET /api/backup/export ----------


def test_export_endpoint_download_valid_zip(seeded):
    """Экспорт = валидный zip: manifest.json + kinledger.db + медиа по ссылкам."""
    with _client(seeded) as client:
        r = client.get("/api/backup/export")
    assert r.status_code == 200, r.text
    content = r.content
    assert zipfile.is_zipfile(io.BytesIO(content))
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        names = set(zf.namelist())
        manifest = json.loads(zf.read("manifest.json"))
    assert "kinledger.db" in names
    assert names >= {"media/p1/face.jpg", "media/p1/gallery.jpg"}
    assert manifest["app_version"] == familytree.__version__
    assert manifest["counts"]["people"] == 1
    assert manifest["counts"]["media_files"] == 2
    assert manifest["counts"]["media_missing"] == []
    assert manifest["schema_marker"]  # отпечаток схемы непустой


def test_export_endpoint_filename_header(seeded):
    """Content-Disposition: attachment с именем KinLedger-backup-<version>-<date>
    и media_type application/zip."""
    with _client(seeded) as client:
        r = client.get("/api/backup/export")
    assert r.status_code == 200, r.text
    disp = r.headers.get("content-disposition", "")
    assert "attachment" in disp
    assert f"KinLedger-backup-{familytree.__version__}-" in disp
    assert ".kinbackup" in disp
    assert r.headers["content-type"].startswith("application/zip")


def test_export_endpoint_no_db_409(temp_db):
    """БД ещё не инициализирована → 409 с понятным сообщением (lifespan не гоняли)."""
    client = _client(temp_db)  # без контекста: lifespan (init_db) не выполняется
    r = client.get("/api/backup/export")
    assert r.status_code == 409, r.text
    assert "not initialized" in r.json()["error"]


# ---------- POST /api/backup/inspect ----------


def test_inspect_endpoint_manifest(seeded, tmp_path):
    """Инспекция архива: манифест + zip_ok без полной распаковки."""
    with _client(seeded) as client:
        content = _export_bytes(client)
    archive = tmp_path / "preview.kinbackup"
    archive.write_bytes(content)

    with _client(seeded) as client:
        r = client.post("/api/backup/inspect", json={"path": str(archive)})
    assert r.status_code == 200, r.text
    body = r.json()
    # все 3 поля ответа присутствуют
    assert body["zip_ok"] is True
    assert body["archive"] == str(archive)
    assert body["manifest"]["counts"]["people"] == 1
    assert body["manifest"]["app_version"] == familytree.__version__
    # манифест — все поля формата .kinbackup
    assert body["manifest"]["exported_at"]
    assert body["manifest"]["schema_marker"]
    assert body["manifest"]["counts"]["media_missing"] == []


def test_inspect_endpoint_missing_file_400(seeded):
    """Несуществующий путь → 400 (BackupError → ApiError в стиле маппинга)."""
    with _client(seeded) as client:
        r = client.post("/api/backup/inspect", json={"path": "C:/no/such/file.kinbackup"})
    assert r.status_code == 400, r.text
    assert r.json()["error"]


def test_inspect_endpoint_empty_path_400(seeded):
    """Пустой path → 400."""
    with _client(seeded) as client:
        r = client.post("/api/backup/inspect", json={"path": "  "})
    assert r.status_code == 400, r.text


# ---------- POST /api/backup/import ----------


def test_import_archive_endpoint_round_trip(seeded, tmp_path):
    """Round-trip через эндпоинты: экспорт → изменение БД → ADDITIVE-импорт.

    ADDITIVE (feat/import-as-new-tree): данные цели НЕ заменяются — p2
    остаётся, человек архива добавляется новым деревом с новым ID; counts в
    ответе = сколько ДОБАВИЛОСЬ; needs_restart=False; safety-бэкап с
    ПРЕДЫДУЩИМ состоянием (p1+p2) создан как предостережение.
    """
    with _client(seeded) as client:
        content = _export_bytes(client)
        # меняем состояние после экспорта: добавляем человека
        with seeded.get_db() as conn:
            conn.execute(
                "INSERT INTO people(id, name) VALUES ('p2', 'Person P2')"
            )
        assert _people_ids(seeded) == {"p1", "p2"}

        archive = tmp_path / "rt.kinbackup"
        archive.write_bytes(content)
        r = client.post(
            "/api/backup/import", json={"mode": "archive", "path": str(archive)}
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["needs_restart"] is False
    assert body["people"] == 1  # добавился один человек архива
    assert body["trees"] == 1  # p1 архива без дерева -> дерево-сирота
    assert body["media"] == 1  # одна media-запись архива (gallery.jpg)
    # все поля ответа присутствуют, осмысленны и типизированы
    assert body["families"] == 0  # в сиде нет семей
    assert isinstance(body["trees"], int)
    assert isinstance(body["people"], int)
    assert isinstance(body["families"], int)
    assert isinstance(body["media"], int)
    assert isinstance(body["needs_restart"], bool)
    ids = _people_ids(seeded)
    assert {"p1", "p2"} <= ids, "существующие данные не должны заменяться"
    assert len(ids) == 3  # p1 + p2 + копия человека архива (новый ID)
    # safety-бэкап создан до импорта (содержит ПРЕДЫДУЩЕЕ состояние p1+p2)
    backups = sorted((seeded.DATA_DIR / "backups").glob("kinledger.db.pre-import-*"))
    assert backups, "safety-бэкап не создан"
    with sqlite3.connect(backups[-1]) as conn:
        conn.row_factory = sqlite3.Row
        ids = {r["id"] for r in conn.execute("SELECT id FROM people")}
    assert ids == {"p1", "p2"}


def test_import_folder_endpoint_legacy_source(seeded, tmp_path):
    """Импорт из папки со СТАРЫМ именем familytree.db: ADDITIVE-добавление +
    источник read-only. Медиа копируется под НОВЫМ именем (source_path —
    относительный от DATA_DIR); скопированный файл — в media/import-*/."""
    old = tmp_path / "old-install"
    (old / "data").mkdir(parents=True)
    # старая установка: familytree.db с человеком (+ фото, референсится в БД)
    with sqlite3.connect(old / "data" / "familytree.db") as conn:
        conn.execute(
            "CREATE TABLE people(id TEXT PRIMARY KEY, name TEXT, photo TEXT)"
        )
        conn.execute(
            "INSERT INTO people(id, name, photo) VALUES ('old1', 'Old Person', 'media/old1/face.jpg')"
        )
    (old / "data" / "media" / "old1").mkdir(parents=True)
    (old / "data" / "media" / "old1" / "face.jpg").write_bytes(b"OLD-JPEG")

    before = {
        p.relative_to(old): p.read_bytes()
        for p in old.rglob("*")
        if p.is_file()
    }

    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "folder", "path": str(old)}
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["needs_restart"] is False
    assert body["people"] == 1  # old1 — единственный человек источника
    with seeded.get_db() as conn:
        conn.row_factory = sqlite3.Row
        ids = {row["id"] for row in conn.execute("SELECT id FROM people")}
        person = dict(
            conn.execute("SELECT * FROM people WHERE name = 'Old Person'").fetchone()
        )
    assert "p1" in ids, "существующие данные не должны заменяться"
    assert len(ids) == 2  # p1 цели + копия old1 (новый ID)
    # медиа источника скопировано под НОВЫМ именем (пер-импортный каталог)
    assert person["photo"].startswith("media/import-")
    copied = seeded.DATA_DIR / person["photo"]
    assert copied.is_file()
    assert copied.read_bytes() == b"OLD-JPEG"

    after = {
        p.relative_to(old): p.read_bytes()
        for p in old.rglob("*")
        if p.is_file()
    }
    assert after == before, "источник должен остаться read-only"


def test_import_endpoint_bad_mode_400(seeded):
    """Неизвестный mode → 400 с перечислением допустимых значений."""
    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "nope", "path": "C:/whatever"}
        )
    assert r.status_code == 400, r.text
    assert "mode" in r.json()["error"]


def test_import_endpoint_empty_path_400(seeded):
    """Пустой path → 400."""
    with _client(seeded) as client:
        r = client.post("/api/backup/import", json={"mode": "archive", "path": ""})
    assert r.status_code == 400, r.text


# ---------- auth (wrap_auth поверх create_app, паттерн test_media_security) ----------


@pytest.fixture
def authed(temp_db, monkeypatch):
    """Temp БД с контентом + wrap_auth-клиент + токен в env (presence = auth)."""
    db = temp_db
    db.init_db()
    _seed_person(db)
    monkeypatch.setenv("KINLEDGER_TOKEN", "test-token-backup")
    from fastapi.testclient import TestClient
    from familytree.app import create_app, wrap_auth

    client = TestClient(wrap_auth(create_app()))
    return client, {"Authorization": "Bearer test-token-backup"}


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("get", "/api/backup/export", None),
        ("post", "/api/backup/import", {"mode": "archive", "path": "x"}),
        ("post", "/api/backup/inspect", {"path": "x"}),
    ],
)
def test_backup_endpoints_401_without_token(authed, method, path, body):
    """Все три backup-эндпоинта закрыты auth: без заголовка → 401."""
    client, _headers = authed
    with client:
        if method == "get":
            r = client.get(path)
        else:
            r = client.post(path, json=body)
    assert r.status_code == 401, r.text


def test_backup_export_with_token_200(authed):
    """С валидным токеном экспорт работает (auth не ломает эндпоинт)."""
    client, headers = authed
    with client:
        r = client.get("/api/backup/export", headers=headers)
    assert r.status_code == 200, r.text
    assert zipfile.is_zipfile(io.BytesIO(r.content))


def test_backup_import_token_not_touched(seeded, tmp_path):
    """Импорт НЕ трогает файл токена и config (token/ini — не входят в импортируемые данные)."""
    (seeded.DATA_DIR / "token").write_text("SECRET-TOKEN", encoding="utf-8")
    before_token = (seeded.DATA_DIR / "token").read_bytes()

    # архив с одним человеком
    with _client(seeded) as client:
        content = _export_bytes(client)
    archive = tmp_path / "no-token-touch.kinbackup"
    archive.write_bytes(content)

    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "archive", "path": str(archive)}
        )
    assert r.status_code == 200, r.text
    assert (seeded.DATA_DIR / "token").read_bytes() == before_token


# ===========================================================================
# Пограничное покрытие эндпоинтов (задача владельца 24.12.2026: null/пустые/
# отсутствующие поля тел, неизвестные mode/пути, регистр, каталог вместо
# архива, все поля ответов). Стиль — как в существующих секциях.
# ===========================================================================


@pytest.mark.parametrize(
    "body,needle",
    [
        ({}, "path"),                     # ни mode, ни path -> path is empty
        ({"path": "x"}, "mode"),         # без mode -> unknown mode ''
        ({"mode": "archive"}, "path"),   # без path -> path is empty
    ],
    ids=["no-keys", "no-mode", "no-path"],
)
def test_import_endpoint_missing_keys_400(seeded, body, needle):
    """Тело без обязательных ключей: pydantic-дефолты (''), ручная проверка
    mode/path -> 400 с понятным текстом (не 500)."""
    with _client(seeded) as client:
        r = client.post("/api/backup/import", json=body)
    assert r.status_code == 400, r.text
    assert needle in r.json()["error"]


@pytest.mark.parametrize(
    "body",
    [
        {"mode": None, "path": "x"},
        {"mode": "archive", "path": None},
    ],
    ids=["null-mode", "null-path"],
)
def test_import_endpoint_null_fields_422(seeded, body):
    """null в строковом поле — ошибка валидации pydantic (422):
    задокументированное поведение (UI null не отправляет; 422 — стандарт FastAPI
    для несовпадения типа)."""
    with _client(seeded) as client:
        r = client.post("/api/backup/import", json=body)
    assert r.status_code == 422, r.text


def test_import_endpoint_whitespace_path_400(seeded):
    """path из одних пробелов -> strip -> 400 (как пустой)."""
    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "archive", "path": "   "}
        )
    assert r.status_code == 400, r.text
    assert "path" in r.json()["error"]


def test_import_endpoint_mode_case_sensitive_400(seeded):
    """mode регистрозависим: 'ARCHIVE' -> unknown mode 400 (задокументировано;
    клиент отправляет только 'archive'/'folder')."""
    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "ARCHIVE", "path": "C:/whatever"}
        )
    assert r.status_code == 400, r.text
    assert "mode" in r.json()["error"]


def test_import_endpoint_missing_file_400(seeded, tmp_path):
    """Путь к архиву не существует -> 400 (archive not found), не 500."""
    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import",
            json={"mode": "archive", "path": str(tmp_path / "ghost.kinbackup")},
        )
    assert r.status_code == 400, r.text
    assert r.json()["error"]


def test_import_endpoint_not_zip_400(seeded, tmp_path):
    """Файл существует, но не zip -> 400 (not a valid zip archive)."""
    bad = tmp_path / "bad.kinbackup"
    bad.write_bytes(b"plain text, not zip")
    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "archive", "path": str(bad)}
        )
    assert r.status_code == 400, r.text


def test_import_endpoint_zip_bomb_400(seeded, tmp_path):
    """Zip-бомба (очень сжатый архив) -> 400 (лимиты распаковки _safe_extract,
    ревью 25.12 #6), не 500 и не исчерпание диска; цель не тронута."""
    bomb = tmp_path / "bomb.kinbackup"
    chunk = b"\x00" * (1024 * 1024)
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "manifest.json",
            json.dumps({"app_version": familytree.__version__, "counts": {}}),
        )
        zf.writestr("kinledger.db", b"fake")
        with zf.open("media/p1/zero.bin", "w") as fh:
            for _ in range(80):  # 80 МиБ распакованных — ratio-бомба
                fh.write(chunk)
    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "archive", "path": str(bomb)}
        )
    assert r.status_code == 400, r.text
    assert "ratio" in r.json()["error"]
    assert _people_ids(seeded) == {"p1"}  # цель не тронута


def test_import_endpoint_directory_as_archive_400(seeded, tmp_path):
    """Каталог вместо архива (mode=archive) -> 400 (is_file() False ->
    archive not found), не 500."""
    with _client(seeded) as client:
        r = client.post(
            "/api/backup/import", json={"mode": "archive", "path": str(tmp_path)}
        )
    assert r.status_code == 400, r.text


def test_inspect_endpoint_missing_keys_400(seeded):
    """Тело inspect без ключа path -> 400 path is empty."""
    with _client(seeded) as client:
        r = client.post("/api/backup/inspect", json={})
    assert r.status_code == 400, r.text
    assert "path" in r.json()["error"]