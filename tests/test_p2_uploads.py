"""P2-волна: загрузка медиа (лимиты/порционное чтение), жизненный цикл файлов,
bio в одном месте, границы транзакций bio-helpers.

Конвенции: in-process TestClient(create_app()) без wrap_auth (как
test_names_migration.py / test_media_security.py); изолированный data-каталог
через фикстуру temp_db. Лимиты теструются monkeypatch-ем констант лимита —
гигантские файлы в тесты не кладём.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from familytree import api, db
from familytree.app import create_app


@pytest.fixture()
def client(temp_db, monkeypatch):
    """Свежий TestClient + инициализированная БД (конвенция REST-тестов).

    api.py держит собственные ссылки на DATA_DIR/MEDIA_DIR (импорт из config),
    а temp_db патчит только kinledger.db — указываем ссылки api-модуля на
    временный data-каталог (конвенция test_media_security.py).
    """
    db.init_db()
    monkeypatch.setattr(api, "MEDIA_DIR", db.MEDIA_DIR)
    monkeypatch.setattr(api, "DATA_DIR", db.DATA_DIR)
    return TestClient(create_app())


def _mk_person(client, name="Пирсон") -> str:
    r = client.post("/api/people", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------------------------------------------------------- P2-7: загрузка


def test_upload_small_photo_ok(client):
    """Малое фото проходит как прежде: 201, файл на диске, строка в БД."""
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("фото.jpg", b"\xff\xd8\xff\xd9small", "image/jpeg")},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["kind"] == "photo"
    assert (db.DATA_DIR / body["source_path"]).is_file()


def test_upload_small_video_ok(client):
    """Малое видео проходит как прежде: kind по расширению .mp4."""
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("clip.mp4", b"\x00\x00\x00\x18ftypmp42", "video/mp4")},
    )
    assert r.status_code == 201, r.text
    assert r.json()["kind"] == "video"


def test_upload_photo_limit_413(client, monkeypatch):
    """Превышение фото-лимита → 413; в media/ нет ни temp-, ни финального файла."""
    monkeypatch.setattr(api, "PHOTO_MAX_BYTES", 10)
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("big.jpg", b"x" * 64, "image/jpeg")},
    )
    assert r.status_code == 413, r.text
    assert "limit" in r.json()["error"]
    # Сиротских файлов быть не должно: ни temp, ни финального.
    assert list((db.MEDIA_DIR / pid).glob("*")) == []


def test_upload_video_limit_413(client, monkeypatch):
    """Превышение видео-лимита → 413; лимит применяется по типу."""
    monkeypatch.setattr(api, "VIDEO_MAX_BYTES", 10)
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("big.mp4", b"x" * 64, "video/mp4")},
    )
    assert r.status_code == 413, r.text
    assert list((db.MEDIA_DIR / pid).glob("*")) == []


def test_upload_limits_by_kind(client, monkeypatch):
    """Лимит по типу: фото-лимит 10 МБ не режет видео-файл 32 байта."""
    monkeypatch.setattr(api, "PHOTO_MAX_BYTES", 10)
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("small.mp4", b"y" * 32, "video/mp4")},
    )
    assert r.status_code == 201, r.text  # VIDEO_MAX_BYTES не тронут → проходит


# --------------------------------------------- W8 P2: граница лимита файла

def test_upload_exact_limit_ok(client, monkeypatch):
    """W8 P2: файл РОВНО лимиту → 201, хотя multipart Content-Length БОЛЬШЕ
    лимита из-за обвязки (boundary/заголовки/form-поля ≈ 150+ байт поверх
    файла). До фикса: ранняя проверка CL против лимита файла давала ложный
    413 (repro ревьюера: файл 128 Б, лимит 128, CL 299 → 413)."""
    monkeypatch.setattr(api, "PHOTO_MAX_BYTES", 128)
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("edge.jpg", b"x" * 128, "image/jpeg")},
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert (db.DATA_DIR / body["source_path"]).is_file()


def test_upload_one_byte_over_limit_413(client, monkeypatch):
    """W8 P2 регресс: файл на 1 байт больше лимита → 413 по фактически
    прочитанным байтам (основной контроль; заголовок может врать)."""
    monkeypatch.setattr(api, "PHOTO_MAX_BYTES", 128)
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("over.jpg", b"x" * 129, "image/jpeg")},
    )
    assert r.status_code == 413, r.text
    assert "limit" in r.json()["error"]
    assert list((db.MEDIA_DIR / pid).glob("*")) == []


def test_upload_empty_file_400(client):
    """Пустой файл → 400 empty file (существующее поведение сохранено)."""
    pid = _mk_person(client)
    r = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("empty.jpg", b"", "image/jpeg")},
    )
    assert r.status_code == 400, r.text
    assert "empty" in r.json()["error"]


# ------------------------------------------------- P2-9: bio в одном месте


def test_create_person_bio_only_in_block(client):
    """POST с bio: колонка пуста, текст ровно в одном legacy-блоке;
    повторный init_db() не создаёт новый блок (предикат миграции bio != '')."""
    r = client.post("/api/people", json={"name": "Биограф", "bio": "Жил на свете"})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    assert r.json()["bio"] == ""  # ответная колонка пуста (P2-9)

    detail = client.get(f"/api/people/{pid}").json()
    assert detail["person"]["bio"] == ""
    blocks = [b for b in detail["blocks"] if b["category"] == "legacy"]
    assert len(blocks) == 1
    assert blocks[0]["text"] == "Жил на свете"

    # Повторный init_db(): миграция people.bio → bio_blocks не создаёт блок
    # (колонка пуста → предикат bio != '' не срабатывает).
    db.init_db()
    detail2 = client.get(f"/api/people/{pid}").json()
    assert [b for b in detail2["blocks"] if b["category"] == "legacy"] == blocks


# --------------------------------------- P2-10: жизненный цикл медиа-файлов


def test_delete_person_removes_media_file(client):
    """Человек с медиа → удаление → файла на диске нет (P2-10)."""
    pid = _mk_person(client)
    up = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("фото.jpg", b"\xff\xd8\xff\xd9", "image/jpeg")},
    )
    assert up.status_code == 201
    f = db.DATA_DIR / up.json()["source_path"]
    assert f.is_file()

    r = client.delete(f"/api/people/{pid}")
    assert r.status_code == 200, r.text
    assert not f.exists()  # файл удалён вместе с записью
    assert client.get(f"/api/people/{pid}").status_code == 404


def test_delete_tree_removes_media_files(client):
    """Дерево с людьми и медиа → удаление дерева → все файлы с диска (P2-10).

    Дерево создаём ПЕРЕД человеком: новый человек привязывается к первому
    дереву (tree_id в PersonPatch не поддерживается — перенос через PATCH
    недоступен, конвенция контракта).
    """
    t = client.post("/api/trees", json={"name": "Дерево"}).json()["id"]
    pid = _mk_person(client, "Ветвь")
    up = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("фото.jpg", b"\xff\xd8", "image/jpeg")},
    )
    assert up.status_code == 201
    f = db.DATA_DIR / up.json()["source_path"]
    assert f.is_file()

    r = client.delete(f"/api/trees/{t}")
    assert r.status_code == 200, r.text
    assert not f.exists()


# ---------------- Ревью 25.12 (#2): файлы-аватары при удалении людей


def test_delete_person_removes_avatar_files(client):
    """Ревью 25.12 (#2): аватары people.photo/photo_alt (локальные файлы под
    data/media/<pid>/) удаляются с диска при delete_person; без фикса
    файлы-аватары оставались сиротами (сбор путей шёл только по media)."""
    pid = _mk_person(client)
    rel = f"media/{pid}/avatar.jpg"
    alt_rel = f"media/{pid}/avatar-alt.jpg"
    for r in (rel, alt_rel):
        f = db.DATA_DIR / r
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"jpeg-bytes")
    r = client.patch(f"/api/people/{pid}", json={"photo": rel, "photo_alt": alt_rel})
    assert r.status_code == 200, r.text
    assert r.json()["photo"] == rel
    assert r.json()["photo_alt"] == alt_rel

    r = client.delete(f"/api/people/{pid}")
    assert r.status_code == 200, r.text
    assert not (db.DATA_DIR / rel).exists()
    assert not (db.DATA_DIR / alt_rel).exists()


def test_delete_person_avatar_url_not_local(client):
    """Ревью 25.12 (#2): фото — внешний http(s) URL: удаление человека не
    трогает диск и не падает (URL — не локальный путь, в сбор не попадает)."""
    pid = _mk_person(client)
    r = client.patch(
        f"/api/people/{pid}", json={"photo": "https://example.com/a.jpg"}
    )
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/people/{pid}")
    assert r.status_code == 200, r.text


def test_mcp_delete_person_removes_avatar_file(client):
    """Ревью 25.12 (#2): MCP delete_person (паритет REST) также удаляет
    файл-аватар с диска — collect_media_source_paths общий для обоих слоёв."""
    import asyncio
    import json

    from familytree.mcp_server import build_mcp

    pid = _mk_person(client)
    rel = f"media/{pid}/avatar.jpg"
    f = db.DATA_DIR / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"jpeg-bytes")
    with db.get_db() as conn:
        db.update_person_row(conn, pid, {"photo": rel})
    mcp = build_mcp()
    _blocks, result = asyncio.run(mcp.call_tool("delete_person", {"id": pid}))
    assert json.loads(result["result"]).get("ok") is True
    assert not f.exists()


def test_delete_tree_removes_avatar_files(client):
    """Ревью 25.12 (#2): удаление дерева снимает и файлы-аватары его людей
    (сбор путей идёт по всем людям дерева)."""
    t = client.post("/api/trees", json={"name": "Дерево"}).json()["id"]
    pid = _mk_person(client, "Ветвь")
    rel = f"media/{pid}/avatar.png"
    f = db.DATA_DIR / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"png-bytes")
    r = client.patch(f"/api/people/{pid}", json={"photo": rel})
    assert r.status_code == 200, r.text

    r = client.delete(f"/api/trees/{t}")
    assert r.status_code == 200, r.text
    assert not f.exists()


# ------------------------------- P2-11: delete_media против подменённого пути


def test_delete_media_rejects_escaped_source_path(client):
    """Подменённый в БД source_path "token" (файл прямо под DATA_DIR, вне
    media/) → delete_media НЕ трогает целевой файл. Старая safe_data_file
    разрешала ЛЮБОЙ путь внутри DATA_DIR и удалила бы его — это и есть регресс
    P2-11; новый строгий контур отклоняет всё вне media/."""
    pid = _mk_person(client)
    # Файл-цель ВНЕ media/, но внутри DATA_DIR — старая safe_data_file его
    # бы удалила; новая логика обязана отказать.
    target = db.DATA_DIR / "token"
    target.write_text("SECRET", encoding="utf-8")
    with db.get_db() as conn:
        row = db.add_media_row(
            conn, pid, "photo", "x", "", "token", "/media/x"
        )
        mid = row["id"]

    r = client.delete(f"/api/media/{mid}")
    assert r.status_code == 200, r.text  # запись удалена...
    assert target.is_file()  # ...но целевой файл НЕ тронут


def test_delete_media_removes_legit_file(client):
    """Легальный source_path под media/ → файл удаляется (основной путь)."""
    pid = _mk_person(client)
    up = client.post(
        f"/api/people/{pid}/media",
        files={"file": ("фото.jpg", b"\xff\xd8", "image/jpeg")},
    )
    assert up.status_code == 201
    f = db.DATA_DIR / up.json()["source_path"]
    mid = up.json()["id"]

    r = client.delete(f"/api/media/{mid}")
    assert r.status_code == 200, r.text
    assert not f.exists()


# ----------------------------------- P2-8: граница транзакции bio-helpers


def test_bio_block_rollback_with_outer_transaction(temp_db):
    """Искусственная ошибка после создания блока, до завершения внешней
    операции → rollback: не остаётся ни человека, ни блока (P2-8: внутренние
    commit'ы не фиксируют часть операции раньше времени)."""
    db.init_db()
    with pytest.raises(RuntimeError):
        with db.get_db() as conn:
            person = db.create_person_row(conn, name="Отkat", bio="")
            db.create_bio_block(conn, person["id"], "текст", "legacy", 0)
            raise RuntimeError("искусственная ошибка после создания блока")
    # После rollback: человека нет и в таблице людей.
    with db.get_db() as conn:
        assert db.get_person_row(conn, person["id"]) is None
        blocks = conn.execute(
            "SELECT COUNT(*) AS n FROM bio_blocks WHERE person_id = ?",
            (person["id"],),
        ).fetchone()["n"]
        assert blocks == 0