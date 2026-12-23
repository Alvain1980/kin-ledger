"""P2-hardening: фиксы adversarial-ревью Ким 23.12.2026.

Воспроизведены и заблокированы три атаки:
(a) MCP delete_media с подменённым в БД source_path="token" — файл прямо под
    data/ должен оставаться ЦЕЛЫМ (строгий резолвер db.media_file_for_source_path
    вместо DATA_DIR-контура _safe_media_file; удалён и сам _safe_media_file);
(b) os.replace падает при upload (target занят/permission) — temp upload-*
    сирота в media/<pid>/ НЕ остаётся;
(c) copy_local_file с файлом больше лимита — 413 (паритет с upload-путём:
    kind по расширению, ранний отказ по stat, контроль фактических байтов),
    temp-сироты нет.

Конвенции: in-process TestClient(create_app()) + temp_db (monkeypatch api's
DATA_DIR/MEDIA_DIR на db's); MCP-тулы — in-process через build_mcp().call_tool
(asyncio.run в sync-тесте — конвенция test_relationships).
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from familytree import api, db
from familytree.app import create_app
from familytree.mcp_server import build_mcp


@pytest.fixture()
def client(temp_db, monkeypatch):
    """Свежий TestClient + инициализированная БД (конвенция REST-тестов)."""
    db.init_db()
    monkeypatch.setattr(api, "MEDIA_DIR", db.MEDIA_DIR)
    monkeypatch.setattr(api, "DATA_DIR", db.DATA_DIR)
    return TestClient(create_app())


def _mk_person(client, name="Пирсон") -> str:
    r = client.post("/api/people", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _call_mcp(tool: str, args: dict) -> dict:
    """In-process вызов MCP-тула: build_mcp().call_tool → json-payload."""
    mcp = build_mcp()
    _blocks, result = asyncio.run(mcp.call_tool(tool, args))
    return json.loads(result["result"])


# ------------------------------------------------- (a) MCP delete_media


def test_mcp_delete_media_tampered_source_path_blocked(client):
    """Атака Ким (a): source_path="token" (файл прямо под data/) — строка
    удаляется, но data/token НЕ тронут: строгий резолвер отклоняет путь вне
    MEDIA_DIR (статый _safe_media_file разрешал его и удалял файл)."""
    pid = _mk_person(client)
    target = db.DATA_DIR / "token"
    target.write_text("secret-token", encoding="utf-8")
    with db.get_db() as conn:
        row = db.add_media_row(conn, pid, "doc", "", "", "token", "/token")
    res = _call_mcp("delete_media", {"person_id": pid, "media_id": row["id"]})
    assert res.get("ok") is True, res
    with db.get_db() as conn:
        assert db.get_media_row(conn, row["id"]) is None  # строка удалена
    assert target.is_file()  # файл-цель ВНЕ media/ — ЦЕЛ
    assert target.read_text(encoding="utf-8") == "secret-token"


def test_mcp_delete_media_legit_file_removed(client):
    """Happy path: легитимный source_path media/<pid>/<file> → файл удалён
    с диска вместе со строкой (паритет с REST delete_media, P2-10)."""
    pid = _mk_person(client)
    rel = f"media/{pid}/photo.jpg"
    target = db.DATA_DIR / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"fake-jpeg")
    with db.get_db() as conn:
        row = db.add_media_row(conn, pid, "photo", "", "", rel, f"/{rel}")
    res = _call_mcp("delete_media", {"person_id": pid, "media_id": row["id"]})
    assert res.get("ok") is True, res
    assert not target.exists()  # файл с диска удалён


# ------------------------------------------------- (b) temp-сирота при отказе os.replace


def test_upload_replace_failure_no_orphan(client, monkeypatch):
    """Атака Ким (b): os.replace падает при store_upload — ошибка пробрасывается,
    temp upload-* в media/<pid>/ НЕ остаётся (инвариант «любой отказ → temp
    удалён» распространяется и на сам перенос, не только на ошибку БД)."""
    pid = _mk_person(client)

    def boom(*args, **kwargs):
        raise PermissionError("target busy (Kim attack b)")

    monkeypatch.setattr(api.os, "replace", boom)
    with pytest.raises(PermissionError):
        client.post(
            f"/api/people/{pid}/media",
            files={"file": ("pic.jpg", b"small-jpeg", "image/jpeg")},
        )
    assert list((db.MEDIA_DIR / pid).glob("*")) == []


# ------------------------------------------------- (c) copy_local_file: лимиты


def test_add_media_link_local_oversize_413(client, monkeypatch, tmp_path):
    """Атака Ким (c): локальный файл больше PHOTO_MAX_BYTES → 413; temp-сироты
    в media/<pid>/ нет, строка в БД не создана (паритет с upload-путём)."""
    pid = _mk_person(client)
    monkeypatch.setattr(api, "PHOTO_MAX_BYTES", 10)
    src = tmp_path / "big.jpg"
    src.write_bytes(b"x" * 32)  # 32 байта > лимит 10
    r = client.post(f"/api/people/{pid}/media/link", json={"url_or_path": str(src)})
    assert r.status_code == 413, r.text
    assert "limit" in r.json()["error"]
    assert list((db.MEDIA_DIR / pid).glob("*")) == []
    with db.get_db() as conn:
        assert db.list_media_for_person(conn, pid) == []


def test_add_media_link_local_video_kind_limit(client, monkeypatch, tmp_path):
    """Лимит выбирается по kind (расширение .mp4 → VIDEO_MAX_BYTES): файл 32
    байта при VIDEO_MAX_BYTES=10 → 413."""
    pid = _mk_person(client)
    monkeypatch.setattr(api, "VIDEO_MAX_BYTES", 10)
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"y" * 32)
    r = client.post(f"/api/people/{pid}/media/link", json={"url_or_path": str(src)})
    assert r.status_code == 413, r.text


def test_add_media_link_local_small_ok(client, tmp_path):
    """Happy path: маленький локальный файл → 201, файл скопирован в media/."""
    pid = _mk_person(client)
    src = tmp_path / "отчёт 2026.jpg"
    src.write_bytes(b"tiny")
    r = client.post(f"/api/people/{pid}/media/link", json={"url_or_path": str(src)})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["source_path"].startswith(f"media/{pid}/")
    assert (db.DATA_DIR / body["source_path"]).is_file()  # файл скопирован
