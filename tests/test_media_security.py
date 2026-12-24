"""Security раздачи медиа (P0-1, 23.12.2026): path traversal в /media/{path:path}.

До фикса маршрут резолвил кандидата от DATA_DIR (safe_data_file("media/" + path)):
/media/%2E%2E/token и /media/..%2F<файл БД> читали ЛЮБОЙ файл под data/
(токен доступа, SQLite-БД). Фикс — safe_media_file: финальный resolved-путь
обязан лежать строго внутри MEDIA_DIR (symlink, ведущий наружу, тоже отклоняется).

Нюанс кодировки: literal ../ в URL нормализуется httpx на клиенте ДО отправки
(удаление dot-сегментов по RFC 3986) — используем %-кодированные формы
(%2E%2E, ..%2F); Starlette декодирует их в path-параметре, и до фикса они
реально резолвились в data/token (проверено зондом).

Auth: фикстура выставляет env KINLEDGER_TOKEN и шлёт заголовок Authorization —
presence токена закрывает /media обёрткой wrap_auth, а сценарий traversal'а —
это именно «аутентифицированный вызывающий» (модель угрозы P0).
"""

from __future__ import annotations

import pytest

TOKEN = "test-token-media"


@pytest.fixture
def media_env(temp_db, monkeypatch):
    """Temp БД + человек + файлы под media/ + TestClient с токеном.

    api.py держит собственные ссылки на DATA_DIR/MEDIA_DIR (импорт из config),
    а фикстура temp_db патчит только kinledger.db — указываем ссылки api-модуля
    на временный data-каталог, иначе serve_media смотрел бы в прод data/.
    """
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        p = db.create_person_row(conn, name="Анна", tree_id=tree["id"])
    pid = p["id"]

    from familytree import api
    monkeypatch.setattr(api, "MEDIA_DIR", db.MEDIA_DIR)
    monkeypatch.setattr(api, "DATA_DIR", db.DATA_DIR)
    # Токен в env → auth включён везде (presence = аутентификация);
    # файл <DATA_DIR>/token — цель traversal'а в кейсе /media/%2E%2E/token.
    monkeypatch.setenv("KINLEDGER_TOKEN", TOKEN)
    (db.DATA_DIR / "token").write_text("SECRET-TOKEN-CONTENT", encoding="utf-8")

    # Реальные медиа: обычное и с кириллицей + пробелом в имени.
    media_dir = db.MEDIA_DIR / pid
    media_dir.mkdir(parents=True, exist_ok=True)
    (media_dir / "photo.jpg").write_bytes(b"JPEG-BYTES")
    (media_dir / "отчёт 2026.jpg").write_bytes(b"OTCHET-BYTES")

    from fastapi.testclient import TestClient
    from familytree.app import create_app
    with TestClient(create_app()) as client:
        headers = {"Authorization": f"Bearer {TOKEN}"}
        yield client, headers, {"pid": pid, "data_dir": db.DATA_DIR,
                                "media_dir": db.MEDIA_DIR}


def test_media_real_file_served(media_env):
    """Реальный файл продолжает отдаваться: 200 + корректное содержимое."""
    client, headers, env = media_env
    r = client.get(f"/media/{env['pid']}/photo.jpg", headers=headers)
    assert r.status_code == 200, r.text
    assert r.content == b"JPEG-BYTES"


def test_media_cyrillic_name_with_space_served(media_env):
    """Кириллица и пробел в имени: httpx %-кодирует URL, сервер декодирует."""
    client, headers, env = media_env
    r = client.get(f"/media/{env['pid']}/отчёт 2026.jpg", headers=headers)
    assert r.status_code == 200, r.text
    assert r.content == b"OTCHET-BYTES"


def test_media_traversal_dotdot_token_404(media_env):
    """/media/%2E%2E/token → 404 (до фикса: 200 с телом токена)."""
    client, headers, _env = media_env
    r = client.get("/media/%2E%2E/token", headers=headers)
    assert r.status_code == 404, r.text
    assert b"SECRET-TOKEN-CONTENT" not in r.content


def test_media_traversal_encoded_slash_db_404(media_env):
    """/media/..%2Fkinledger.db → 404 (до фикса: 200 с телом SQLite-БД).

    Имя файла БД переименовано 24.12.2026 (familytree.db → kinledger.db);
    traversal-гейт от имени файла не зависит, но проверка следует актуальному
    имени. Legacy-имя покрыто отдельным тестом ниже.
    """
    client, headers, _env = media_env
    r = client.get("/media/..%2Fkinledger.db", headers=headers)
    assert r.status_code == 404, r.text
    assert b"SQLite format 3" not in r.content, "заголовок БД не должен протекать"


def test_media_traversal_legacy_db_name_404(media_env):
    """Legacy-имя familytree.db тоже недоступно через traversal (rename 24.12.2026).

    Файл-заглушка с заголовком SQLite под data/: файл старой установки (до
    авто-переименования) не должен становиться читаемым через
    /media/..%2Ffamilytree.db — гейт safe_media_file режет ЛЮБОЙ выход за
    MEDIA_DIR, независимо от имени файла.
    """
    client, headers, env = media_env
    legacy = env["data_dir"] / "familytree.db"
    legacy.write_bytes(b"SQLite format 3\x00LEGACY-DB-CONTENT")
    r = client.get("/media/..%2Ffamilytree.db", headers=headers)
    assert r.status_code == 404, r.text
    assert b"LEGACY-DB-CONTENT" not in r.content, "тело legacy-БД протекло"


def test_media_symlink_outside_404(media_env):
    """Symlink внутри media/, ведущий на data/token, НЕ отдаётся.

    Windows без developer mode/прав: os.symlink → WinError 1314 — fallback на
    unit-проверку resolve-гейта safe_media_file (symlink после resolve()
    эквивалентен пути с ..), прогон не валится.
    """
    client, headers, env = media_env
    link = env["media_dir"] / "evil_link"
    try:
        link.symlink_to(env["data_dir"] / "token")
    except OSError:
        from familytree import api
        # Unit-фallback: traversal через .. отклоняется resolved-гейтом.
        assert api.safe_media_file("../token") is None
        assert api.safe_media_file("sub/../../token") is None
        # А легитимный путь по-прежнему резолвится.
        assert api.safe_media_file(f"{env['pid']}/photo.jpg") is not None
        return
    r = client.get("/media/evil_link", headers=headers)
    assert r.status_code == 404, r.text
    assert b"SECRET-TOKEN-CONTENT" not in r.content
