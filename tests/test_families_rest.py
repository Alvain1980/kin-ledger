"""REST-роуты families: create / patch / delete + 404 + 400 (self, cross-tree).

TestClient + временная БД. До старта TestClient наполняем БД двумя деревьями и
людьми, чтобы seed_if_empty был no-op (people > 0).
"""

from __future__ import annotations

import uuid

import pytest


@pytest.fixture
def rest_env(temp_db):
    """Temp БД + 2 дерева/4 человека + TestClient (lifespan: seed no-op)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree1 = db.create_tree(conn, "Дерево 1")
        tree2 = db.create_tree(conn, "Дерево 2")
        a = db.create_person_row(conn, name="Анна", tree_id=tree1["id"])
        b = db.create_person_row(conn, name="Борис", tree_id=tree1["id"])
        c = db.create_person_row(conn, name="Ира", tree_id=tree1["id"])
        d = db.create_person_row(conn, name="Дмитрий", tree_id=tree2["id"])
    ids = {"tree1": tree1["id"], "tree2": tree2["id"],
           "a": a["id"], "b": b["id"], "c": c["id"], "d": d["id"]}

    # create_app() на каждый тест: свежий MCP session manager (лениво), иначе
    # module-level app переиспользует один менеджер → ".run() can only be
    # called once per instance" на втором тесте.
    from fastapi.testclient import TestClient
    from familytree.app import create_app
    with TestClient(create_app()) as client:
        yield client, ids


def test_create_family_with_dates_and_note(rest_env):
    client, ids = rest_env
    r = client.post(f"/api/people/{ids['a']}/families", json={
        "person_b": ids["b"],
        "marriage_date": "12.06.1990",
        "end_date": "",
        "end_reason": "",
        "note": "предварительно",
    })
    assert r.status_code == 200, r.text
    fam = r.json()
    # Семьи нормализуются (person_a < person_b) — порядок в DTO не guaranteed.
    assert {fam["a"], fam["b"]} == {ids["a"], ids["b"]}
    assert fam["marriage_date"] == "12.06.1990"
    assert fam["end_date"] == ""
    assert fam["end_reason"] == ""
    assert fam["note"] == "предварительно"
    assert fam["id"]


def test_create_family_idempotent_dates_not_overwritten(rest_env):
    client, ids = rest_env
    r1 = client.post(f"/api/people/{ids['a']}/families", json={
        "person_b": ids["b"], "marriage_date": "2000-01-01", "note": "n1"})
    assert r1.status_code == 200
    fid = r1.json()["id"]
    # Повторный POST той же пары с ДРУГИМИ датами → семья возвращается как есть.
    r2 = client.post(f"/api/people/{ids['a']}/families", json={
        "person_b": ids["b"], "marriage_date": "2001-02-02", "note": "n2"})
    assert r2.status_code == 200
    fam = r2.json()
    assert fam["id"] == fid
    assert fam["marriage_date"] == "2000-01-01", "даты не должны затираться"
    assert fam["note"] == "n1"


def test_patch_family_partial(rest_env):
    client, ids = rest_env
    created = client.post(f"/api/people/{ids['a']}/families", json={
        "person_b": ids["b"], "marriage_date": "1990", "note": "старый"}).json()
    fid = created["id"]
    # Частичный PATCH: трогаем только note; даты не меняются.
    r = client.patch(f"/api/families/{fid}", json={"note": "новый"})
    assert r.status_code == 200, r.text
    fam = r.json()
    assert fam["note"] == "новый"
    assert fam["marriage_date"] == "1990"
    # PATCH с причиной окончания + датой.
    r2 = client.patch(f"/api/families/{fid}", json={
        "end_reason": "divorce", "end_date": "2005"})
    assert r2.status_code == 200
    fam2 = r2.json()
    assert fam2["end_reason"] == "divorce"
    assert fam2["end_date"] == "2005"
    assert fam2["note"] == "новый"  # не затёрто


def test_delete_family(rest_env):
    client, ids = rest_env
    fid = client.post(f"/api/people/{ids['a']}/families",
                      json={"person_b": ids["b"]}).json()["id"]
    r = client.delete(f"/api/families/{fid}")
    assert r.status_code == 200
    assert r.json() == {"ok": True}
    # Повторный DELETE → 404.
    r2 = client.delete(f"/api/families/{fid}")
    assert r2.status_code == 404


def test_patch_delete_404_unknown(rest_env):
    client, _ids = rest_env
    bogus = uuid.uuid4().hex
    assert client.patch(f"/api/families/{bogus}",
                        json={"note": "x"}).status_code == 404
    assert client.delete(f"/api/families/{bogus}").status_code == 404


def test_post_family_404_unknown_person(rest_env):
    client, _ids = rest_env
    bogus = uuid.uuid4().hex
    r = client.post(f"/api/people/{bogus}/families",
                    json={"person_b": _ids["b"]})
    assert r.status_code == 404


def test_post_family_400_self(rest_env):
    client, ids = rest_env
    r = client.post(f"/api/people/{ids['a']}/families",
                    json={"person_b": ids["a"]})
    assert r.status_code == 400
    assert "own spouse" in r.json()["error"]


def test_post_family_400_cross_tree(rest_env):
    client, ids = rest_env
    # a в tree1, d в tree2 → разные деревья.
    r = client.post(f"/api/people/{ids['a']}/families",
                    json={"person_b": ids["d"]})
    assert r.status_code == 400
    assert "cross-tree" in r.json()["error"]


def test_post_family_400_unknown_person_b(rest_env):
    client, ids = rest_env
    r = client.post(f"/api/people/{ids['a']}/families",
                    json={"person_b": uuid.uuid4().hex})
    assert r.status_code == 400
    assert "unknown person id" in r.json()["error"]


def test_family_appears_in_tree_and_person(rest_env):
    client, ids = rest_env
    client.post(f"/api/people/{ids['a']}/families", json={
        "person_b": ids["b"], "marriage_date": "1990", "note": "x"})
    tree = client.get("/api/tree").json()
    fam_ids = {f["id"] for f in tree["families"]}
    person = client.get(f"/api/people/{ids['a']}").json()
    # Нормализация пары: ищем семью по множеству {a, b}, не по порядку.
    assert any({f["a"], f["b"]} == {ids["a"], ids["b"]}
               for f in person["families"])
    # Семья видна и в дереве.
    assert len(tree["families"]) >= 1
