"""Разбивка поля people.name на last_name/first_name/middle_name/name_note
(дельта 20.12.2026, решение владельца — вариант A).

- Юнит-тесты парсера familytree/name_parser.py: канон, аномалии порядка слов,
  примечания в скобках, тех-строки, неоднозначные разборы.
- Миграция на синтетической «старой» БД: добавление колонок, parse-backfill,
  идемпотентность, name НЕ нормализуется миграцией.
- Round-trip записи: явные поля → name пересобирается; legacy name → поля
  из парсера, name как есть.
- Поиск: подстрочный запрос матчит по ФИО-полям (регистронезависимо).
- Паритет REST/MCP: POST/PATCH people, add_person/update_person/tree_overview.
- P1-3 (23.12.2026): явный null в name/role/years PATCH → 422 до записи
  (NULL ломал сериализацию GET /api/tree); gender/photo — легальный null.

Прод-БД (data/familytree.db) не трогается: всё на временной БД (фикстура temp_db
из conftest). REST-часть — in-process TestClient (паттерн test_families_rest.py),
MCP-часть — run.py в subprocess на свободном порту (паттерн test_families_mcp.py).
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from familytree.name_parser import join_person_name, parse_person_name

ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
START_TIMEOUT = 40.0

NAME_COLS = ("last_name", "first_name", "middle_name", "name_note")


def _people_cols(conn) -> set[str]:
    return {r["name"] for r in conn.execute("PRAGMA table_info(people)")}


def _row(db, pid: str) -> dict:
    conn = sqlite3.connect(str(db.DB_PATH))
    conn.row_factory = sqlite3.Row
    try:
        r = conn.execute("SELECT * FROM people WHERE id = ?", (pid,)).fetchone()
        return dict(r) if r else {}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Парсер: юнит-тесты
# ---------------------------------------------------------------------------

def test_parse_canonical():
    r = parse_person_name("Смирнов Анатолий Иванович")
    assert (r["last_name"], r["first_name"], r["middle_name"], r["name_note"],
            r["ambiguous"]) == ("Смирнов", "Анатолий", "Иванович", "", False)


def test_parse_anomaly_order():
    """Живая запись с перестановкой слов: отчество в середине, фамилия в конце."""
    r = parse_person_name("Анатолий Васильевич Кузнецов")
    assert (r["last_name"], r["first_name"], r["middle_name"], r["name_note"],
            r["ambiguous"]) == ("Кузнецов", "Анатолий", "Васильевич", "", False)


def test_parse_two_words_surname_first():
    r = parse_person_name("Морозов Фёдор")
    assert (r["last_name"], r["first_name"], r["middle_name"], r["name_note"],
            r["ambiguous"]) == ("Морозов", "Фёдор", "", "", False)


def test_parse_two_words_first_name_first():
    """«Пётр Соколов»: ровно одно surname-like слово → однозначный best guess:
    Соколов = last (surname-like), Пётр = first. Задокументировано."""
    r = parse_person_name("Пётр Соколов")
    assert (r["last_name"], r["first_name"], r["ambiguous"]) == (
        "Соколов", "Пётр", False)


def test_parse_single_word():
    r = parse_person_name("Глеб")
    assert (r["last_name"], r["first_name"], r["middle_name"], r["name_note"],
            r["ambiguous"]) == ("", "Глеб", "", "", False)


def test_parse_note_surname_unknown():
    r = parse_person_name("Олег (фамилия неизвестна)")
    assert (r["last_name"], r["first_name"], r["middle_name"], r["name_note"],
            r["ambiguous"]) == ("", "Олег", "", "(фамилия неизвестна)", False)


def test_parse_nee_note():
    """«(урожд. Павлова)» → name_note (НЕ last_name); тело — канон из 3 слов."""
    r = parse_person_name("Николаева Зоя Матвеевна (урожд. Павлова)")
    assert (r["last_name"], r["first_name"], r["middle_name"], r["name_note"]) == (
        "Николаева", "Зоя", "Матвеевна", "(урожд. Павлова)")
    assert r["ambiguous"] is False


def test_parse_note_only_tail():
    """Note-only строка («(урожд. Павлова)», тела нет): хвосты уже извлечены —
    name_note сохранён, остальные поля пустые, ambiguous=False (фикс-раунд
    20.12.2026: ранее ветка пустой базы выбрасывала извлечённую note)."""
    r = parse_person_name("(урожд. Павлова)")
    assert r["name_note"] == "(урожд. Павлова)"
    assert (r["last_name"], r["first_name"], r["middle_name"]) == ("", "", "")
    assert r["ambiguous"] is False


def test_parse_tech_strings():
    """Тех-строки: все поля пустые, ambiguous=False (поля записи не трогать)."""
    for s in ("", "   ", "А А", "Новый человек", "Человек 1", "имя [тест]"):
        r = parse_person_name(s)
        assert all(r[f] == "" for f in NAME_COLS), s
        assert r["ambiguous"] is False, s


def test_parse_ambiguous_two_surnames():
    """Два surname-like слова без отчества → best guess w0=last + ambiguous."""
    r = parse_person_name("Кузнецов Морозов Фёдор")
    assert r["ambiguous"] is True
    assert r["last_name"] == "Кузнецов"


def test_parse_multiple_tail_notes_order_preserved():
    """Несколько скобочных хвостов — все в name_note, порядок сохранён
    (фикс-раунд 20.12.2026: повторяющаяся capturing group в одном regex
    схлопывала бы хвосты в последний)."""
    r = parse_person_name(
        "Николаева Зоя Матвеевна (урожд. Павлова) (дочь Елены)")
    assert r["name_note"] == "(урожд. Павлова) (дочь Елены)"
    assert (r["last_name"], r["first_name"], r["middle_name"]) == (
        "Николаева", "Зоя", "Матвеевна")
    assert r["ambiguous"] is False


def test_parse_note_only_multiple_tails_order():
    """Несколько хвостов при пустой базе — обе note сохранены в исходном
    порядке (фикс-раунд 20.12.2026)."""
    r = parse_person_name("(урожд. Павлова) (ум. 1943)")
    assert r["name_note"] == "(урожд. Павлова) (ум. 1943)"
    assert (r["last_name"], r["first_name"], r["middle_name"]) == ("", "", "")
    assert r["ambiguous"] is False


def test_parse_digit_in_tail_note_ok():
    """Цифра внутри скобочного хвоста («(ум. 1943)») не делает строку
    тех-строкой: note извлечена, тело разобрано (фикс-раунд 20.12.2026:
    тех-проверка выполняется по базе БЕЗ извлечённых notes)."""
    r = parse_person_name("Иванова Анна Петровна (ум. 1943)")
    assert (r["last_name"], r["first_name"], r["middle_name"]) == (
        "Иванова", "Анна", "Петровна")
    assert r["name_note"] == "(ум. 1943)"
    assert r["ambiguous"] is False


def test_join_person_name_roundtrip():
    assert join_person_name("Кузнецов", "Анатолий", "Васильевич", "") == \
        "Кузнецов Анатолий Васильевич"
    assert join_person_name("", "Олег", "", "(фамилия неизвестна)") == \
        "Олег (фамилия неизвестна)"
    # Канонический parse → join воспроизводит исходную строку посимвольно.
    src = "Смирнов Анатолий Иванович"
    p = parse_person_name(src)
    assert join_person_name(p["last_name"], p["first_name"], p["middle_name"],
                            p["name_note"]) == src


def test_join_person_name_note_only_and_strip():
    """Формат-фикс (фикс-раунд 20.12.2026): части stripped, без ведущих
    пробелов; note-only при пустой базе → name = сама note."""
    assert join_person_name("", "", "", "(урожд. Павлова)") == "(урожд. Павлова)"
    assert join_person_name(" ", "  ", "", "   ") == ""
    assert join_person_name(" Павлова ", "  Зоя", "", "(урожд. Смирнова)") == \
        "Павлова Зоя (урожд. Смирнова)"


# ---------------------------------------------------------------------------
# Миграция на синтетической старой БД
# ---------------------------------------------------------------------------

_OLD_PEOPLE_DDL = """
CREATE TABLE trees(
    id TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    created_at TEXT
);
CREATE TABLE people(
    id TEXT PRIMARY KEY,
    name TEXT DEFAULT '',
    role TEXT DEFAULT '',
    years TEXT DEFAULT '',
    bio TEXT DEFAULT '',
    gender TEXT,
    photo TEXT,
    photo_alt TEXT DEFAULT '',
    tree_id TEXT,
    created_at TEXT,
    updated_at TEXT
);
"""

# Синтетические старые данные: канон, аномалия порядка, без отчества,
# примечание, тех-строки, пустое имя, простая пара.
_OLD_PEOPLE_ROWS = [
    ("p1", "Смирнов Анатолий Иванович"),
    ("p2", "Анатолий Васильевич Кузнецов"),
    ("p3", "Морозов Фёдор"),
    ("p4", "Олег (фамилия неизвестна)"),
    ("p5", "А А"),
    ("p6", ""),
    ("p7", "Новый человек"),
    ("p8", "Иванов Пётр"),
]


def _make_old_db(db, rows=None) -> None:
    """Создаёт «старую» БД (схема people до дельты 20.12.2026) с данными
    (rows — список (id, name); по умолчанию _OLD_PEOPLE_ROWS)."""
    conn = sqlite3.connect(str(db.DB_PATH))
    try:
        conn.executescript(_OLD_PEOPLE_DDL)
        conn.execute("INSERT INTO trees(id, name, created_at)"
                     " VALUES('t1', 'Семья', '2026-01-01T00:00:00Z')")
        for pid, name in (_OLD_PEOPLE_ROWS if rows is None else rows):
            conn.execute(
                "INSERT INTO people(id, name, tree_id)"
                " VALUES(?,?, 't1')", (pid, name))
        conn.commit()
    finally:
        conn.close()


def test_new_db_has_name_columns(temp_db):
    """Новая БД через init_db: SCHEMA содержит все 4 ФИО-колонки."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        assert set(NAME_COLS) <= _people_cols(conn)


def test_migration_adds_columns_and_backfills(temp_db):
    """Старая БД: init_db добавляет колонки и parse-backfill заполняет поля;
    name миграцией НЕ изменяется."""
    db = temp_db
    _make_old_db(db)
    db.init_db()
    with db.get_db() as conn:
        assert set(NAME_COLS) <= _people_cols(conn)

    p1 = _row(db, "p1")
    assert (p1["last_name"], p1["first_name"], p1["middle_name"],
            p1["name_note"]) == ("Смирнов", "Анатолий", "Иванович", "")

    # Аномалия порядка: поля каноничны, name остаётся как был.
    p2 = _row(db, "p2")
    assert (p2["last_name"], p2["first_name"], p2["middle_name"]) == (
        "Кузнецов", "Анатолий", "Васильевич")
    assert p2["name"] == "Анатолий Васильевич Кузнецов"

    p3 = _row(db, "p3")
    assert (p3["last_name"], p3["first_name"]) == ("Морозов", "Фёдор")

    p4 = _row(db, "p4")
    assert (p4["first_name"], p4["name_note"]) == ("Олег", "(фамилия неизвестна)")

    # Тех-строки и пустое имя — поля не тронуты (legacy-поведение).
    for pid in ("p5", "p6", "p7"):
        r = _row(db, pid)
        assert all(r[f] == "" for f in NAME_COLS), pid

    p8 = _row(db, "p8")
    assert (p8["last_name"], p8["first_name"]) == ("Иванов", "Пётр")


def test_migration_idempotent(temp_db):
    """Двойной прогон init_db: без ошибок; поля не переписываются (backfill
    пропускает уже заполненные строки)."""
    db = temp_db
    _make_old_db(db)
    db.init_db()
    before = {pid: _row(db, pid) for pid, _ in _OLD_PEOPLE_ROWS}
    db.init_db()  # второй прогон — не должен упасть и ничего не менять
    for pid in before:
        assert _row(db, pid) == before[pid], pid


def test_migration_note_only_row_backfills_note(temp_db):
    """Note-only строка («(урожд. Павлова)», тела нет): после миграции
    name_note заполнен, name не изменился (фикс-раунд 20.12.2026: ранее
    парсер выбрасывал извлечённую note на пустой базе — строка пропускалась)."""
    db = temp_db
    _make_old_db(db, [("n1", "(урожд. Павлова)")])
    db.init_db()
    r = _row(db, "n1")
    assert r["name_note"] == "(урожд. Павлова)"
    assert (r["last_name"], r["first_name"], r["middle_name"]) == ("", "", "")
    assert r["name"] == "(урожд. Павлова)"


def test_explicit_patch_after_note_only_keeps_note(temp_db):
    """Явный PATCH после note-only записи (first_name='Анна'): merge сохраняет
    name_note, display-строка пересобирается как «Анна (урожд. Павлова)»
    (фикс-раунд 20.12.2026: ранее note терялась и name становился просто
    «Анна»)."""
    db = temp_db
    _make_old_db(db, [("n1", "(урожд. Павлова)")])
    db.init_db()
    with db.get_db() as conn:
        upd = db.update_person_row(conn, "n1", {"first_name": "Анна"})
    assert upd is not None
    assert upd["first_name"] == "Анна"
    assert upd["name_note"] == "(урожд. Павлова)"
    assert upd["name"] == "Анна (урожд. Павлова)"


# ---------------------------------------------------------------------------
# Запись: round-trip полей и name
# ---------------------------------------------------------------------------

def test_create_explicit_fields_recompute_name(temp_db):
    """Явные last/first/middle → name пересобирается формулой."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, last_name="Павлова", first_name="Зоя",
                                 middle_name="Матвеевна")
        assert p["name"] == "Павлова Зоя Матвеевна"
        assert (p["last_name"], p["first_name"], p["middle_name"],
                p["name_note"]) == ("Павлова", "Зоя", "Матвеевна", "")


def test_create_legacy_name_parses(temp_db):
    """Legacy create(name=...) (seed/smoke/MCP): name пишется как есть
    (порядок НЕ нормализуется), поля заполняет парсер."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, name="Анатолий Васильевич Кузнецов")
        assert p["name"] == "Анатолий Васильевич Кузнецов"
        assert (p["last_name"], p["first_name"], p["middle_name"]) == (
            "Кузнецов", "Анатолий", "Васильевич")


def test_create_tech_name_leaves_fields_empty(temp_db):
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, name="А А")
        assert p["name"] == "А А"
        assert all(p[f] == "" for f in NAME_COLS)


def test_update_explicit_fields_merge_and_recompute(temp_db):
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, last_name="Павлова", first_name="Зоя",
                                 middle_name="Матвеевна")
        upd = db.update_person_row(conn, p["id"], {"first_name": "София"})
        assert upd["name"] == "Павлова София Матвеевна"  # merge + пересчёт
        assert upd["last_name"] == "Павлова"
        assert upd["middle_name"] == "Матвеевна"


def test_update_legacy_name_refills_fields(temp_db):
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, last_name="Павлова", first_name="Зоя")
        upd = db.update_person_row(conn, p["id"], {"name": "Морозов Фёдор"})
        assert upd["name"] == "Морозов Фёдор"
        assert (upd["last_name"], upd["first_name"], upd["middle_name"]) == (
            "Морозов", "Фёдор", "")


def test_create_note_only_name_is_note(temp_db):
    """Note-only при пустой базе (только name_note): name = сама note,
    legacy-строка не сохраняется (решение фикс-раунда 20.12.2026)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, name_note="(урожд. Павлова)")
        assert p["name"] == "(урожд. Павлова)"
        assert p["name_note"] == "(урожд. Павлова)"
        assert (p["last_name"], p["first_name"], p["middle_name"]) == ("", "", "")


def test_mixed_name_and_fields_raise(temp_db):
    """Смешанный payload (name + ФИО-поля) → ValueError в _resolve_person_write
    (защита в глубину; REST/MCP отклоняют раньше — 422/error)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        with pytest.raises(ValueError):
            db.create_person_row(conn, name="Старое имя", last_name="Павлова")
        p = db.create_person_row(conn, name="Глеб")
        with pytest.raises(ValueError):
            db.update_person_row(
                conn, p["id"], {"name": "Морозов", "first_name": "Ф"})


# ---------------------------------------------------------------------------
# Поиск по ФИО-полям
# ---------------------------------------------------------------------------

def test_search_matches_name_fields(temp_db):
    """Подстрочный запрос матчит ФИО-поля, даже когда name очищен (поля —
    источник истины; регистронезависимо)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, last_name="Павлова", first_name="Зоя")
        db.update_person_row(conn, p["id"], {"name": ""})  # name очищен, поля целы
        hits = db.search_people_rows(conn, "павлова")
        assert [h["id"] for h in hits] == [p["id"]]
        hits = db.search_people_rows(conn, "ЗОЯ")
        assert [h["id"] for h in hits] == [p["id"]]


def test_search_matches_name_note(temp_db):
    """name_note участвует в поиске (паритет с фронтовым personFilter,
    фикс-раунд 20.12.2026): name очищен — матчится только через note."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        p = db.create_person_row(conn, first_name="Зоя",
                                 name_note="(урожд. Павлова)")
        db.update_person_row(conn, p["id"], {"name": ""})  # name очищен
        hits = db.search_people_rows(conn, "павлова")
        assert [h["id"] for h in hits] == [p["id"]]


# ---------------------------------------------------------------------------
# Паритет REST (in-process TestClient, паттерн test_families_rest.py)
# ---------------------------------------------------------------------------

@pytest.fixture
def rest_env(temp_db):
    """Temp БД + 1 человек (seed no-op) + TestClient."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        db.create_person_row(conn, name="Анна", tree_id=tree["id"])
    from fastapi.testclient import TestClient
    from familytree.app import create_app
    with TestClient(create_app()) as client:
        yield client


def test_rest_post_requires_name_or_fields(rest_env):
    r = rest_env.post("/api/people", json={})
    assert r.status_code == 422
    r = rest_env.post("/api/people", json={"middle_name": "Х"})
    assert r.status_code == 422


def test_rest_post_three_fields_recompute_name(rest_env):
    r = rest_env.post("/api/people", json={
        "last_name": "Павлова", "first_name": "Зоя", "middle_name": "Матвеевна",
    })
    assert r.status_code == 201
    p = r.json()
    assert p["name"] == "Павлова Зоя Матвеевна"
    assert (p["last_name"], p["first_name"], p["middle_name"], p["name_note"]) == (
        "Павлова", "Зоя", "Матвеевна", "")


def test_rest_post_legacy_name_parses(rest_env):
    r = rest_env.post("/api/people", json={"name": "Анатолий Васильевич Кузнецов"})
    assert r.status_code == 201
    p = r.json()
    assert p["name"] == "Анатолий Васильевич Кузнецов"
    assert (p["last_name"], p["first_name"], p["middle_name"]) == (
        "Кузнецов", "Анатолий", "Васильевич")


def test_rest_patch_fields_merge(rest_env):
    r = rest_env.post("/api/people", json={
        "last_name": "Павлова", "first_name": "Зоя", "middle_name": "Матвеевна",
    })
    pid = r.json()["id"]
    r = rest_env.patch(f"/api/people/{pid}", json={"first_name": "София"})
    assert r.status_code == 200
    p = r.json()
    assert p["name"] == "Павлова София Матвеевна"
    assert p["last_name"] == "Павлова" and p["middle_name"] == "Матвеевна"


@pytest.mark.parametrize("field,expected_name", [
    ("last_name", "Зоя Матвеевна"),
    ("first_name", "Павлова Матвеевна"),
    ("middle_name", "Павлова Зоя"),
    ("name_note", "Павлова Зоя Матвеевна"),
])
def test_rest_patch_explicit_null_normalized(rest_env, field, expected_name):
    """Явный null в ФИО-поле PATCH → '' (не 500; фикс-раунд 20.12.2026):
    NULL не уходит в SQL, name пересобран из оставшихся полей."""
    r = rest_env.post("/api/people", json={
        "last_name": "Павлова", "first_name": "Зоя", "middle_name": "Матвеевна",
    })
    pid = r.json()["id"]
    r = rest_env.patch(f"/api/people/{pid}", json={field: None})
    assert r.status_code == 200
    p = r.json()
    assert p[field] == ""
    assert p["name"] == expected_name


# ---------------------------------------------------------------------------
# P1-3 (23.12.2026): явный null в name/role/years → 422 до записи
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("field", ["name", "role", "years"])
def test_rest_patch_explicit_null_rejected_422(rest_env, field):
    """Явный null в name/role/years → 422, запись не мутируется.

    P1-3: NULL в этих колонках уходил в SQL и ломал сериализацию всего
    GET /api/tree (500 на всём дереве). Отказ происходит до открытия
    транзакции — запись остаётся прежней.
    """
    r = rest_env.post("/api/people", json={"name": "Анна Смирнова"})
    assert r.status_code == 201
    pid = r.json()["id"]
    tree = rest_env.get("/api/tree").json()
    before = next(
        p for p in tree["people"] + tree.get("isolated", []) if p["id"] == pid
    )

    r = rest_env.patch(f"/api/people/{pid}", json={field: None})
    assert r.status_code == 422, r.text
    assert "error" in r.json()

    # Регрессия исходного 500: дерево сериализуется, запись не изменилась.
    r = rest_env.get("/api/tree")
    assert r.status_code == 200, r.text
    after = next(
        p for p in r.json()["people"] + r.json().get("isolated", [])
        if p["id"] == pid
    )
    assert after == before


def test_rest_patch_legal_null_gender_photo(rest_env):
    """gender/photo принимают null легально: поведение как прежде (P1-3 не трогает)."""
    r = rest_env.post("/api/people", json={"name": "Глеб", "gender": "m"})
    assert r.status_code == 201
    pid = r.json()["id"]
    r = rest_env.patch(f"/api/people/{pid}", json={"gender": None})
    assert r.status_code == 200, r.text
    assert r.json()["gender"] is None
    r = rest_env.patch(f"/api/people/{pid}", json={"photo": None})
    assert r.status_code == 200, r.text
    assert r.json()["photo"] is None


def test_rest_patch_photo_alt_null_normalized(rest_env):
    """photo_alt: null → '' (существующая нормализация; не 422, P1-3 её не трогает)."""
    r = rest_env.post("/api/people", json={"name": "Зоя", "photo_alt": "подпись"})
    assert r.status_code == 201
    pid = r.json()["id"]
    r = rest_env.patch(f"/api/people/{pid}", json={"photo_alt": None})
    assert r.status_code == 200, r.text
    assert r.json()["photo_alt"] == ""


def test_rest_patch_empty_body_noop(rest_env):
    """Нет полей → no-op, не 422 (отсутствие поля ≠ null, P1-3)."""
    r = rest_env.post("/api/people", json={"name": "Пётр", "role": "инженер"})
    assert r.status_code == 201
    pid = r.json()["id"]
    r = rest_env.patch(f"/api/people/{pid}", json={})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["name"] == "Пётр" and p["role"] == "инженер"


def test_rest_post_mixed_name_and_fields_422(rest_env):
    """name + ФИО-поля в одном POST → 422 (взаимоисключающие поля;
    решение фикс-раунда 20.12.2026)."""
    r = rest_env.post("/api/people", json={
        "name": "Кузнецов Анатолий", "first_name": "Анатолий",
    })
    assert r.status_code == 422
    assert "error" in r.json()


def test_rest_patch_mixed_name_and_fields_422(rest_env):
    """name + ФИО-поля в одном PATCH → 422 (взаимоисключающие)."""
    r = rest_env.post("/api/people", json={"name": "Глеб"})
    pid = r.json()["id"]
    r = rest_env.patch(f"/api/people/{pid}", json={
        "name": "Морозов Фёдор", "last_name": "Морозов",
    })
    assert r.status_code == 422
    assert "error" in r.json()


def test_rest_tree_has_name_fields(rest_env):
    """GET /api/tree: Person-модель отдаёт новые поля автоматически."""
    r = rest_env.post("/api/people", json={
        "last_name": "Смирнова", "first_name": "Анна", "tree_id": None,
    })
    assert r.status_code == 201
    tree = rest_env.get("/api/tree").json()
    people = tree["people"] + tree.get("isolated", [])
    found = [p for p in people if p.get("last_name") == "Смирнова"]
    assert found and found[0]["name"] == "Смирнова Анна"


# ---------------------------------------------------------------------------
# Паритет MCP (run.py в subprocess, паттерн test_families_mcp.py)
# ---------------------------------------------------------------------------

def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


@pytest.fixture
def mcp_env(temp_db, monkeypatch):
    """Temp БД + 1 человек + run.py на свободном порту (изолированный)."""
    db = temp_db
    db.init_db()
    with db.get_db() as conn:
        tree = db.create_tree(conn, "Дерево")
        db.create_person_row(conn, name="Анна", tree_id=tree["id"])

    port = _free_port()
    monkeypatch.setenv("KINLEDGER_DATA_DIR", str(db.DATA_DIR))
    monkeypatch.setenv("KINLEDGER_PORT", str(port))
    log_path = db.DATA_DIR / "server.log"
    log = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "run.py")],
        cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
        env=os.environ, text=True, encoding="utf-8",
    )
    base = f"http://{HOST}:{port}"

    import httpx
    deadline = time.time() + START_TIMEOUT
    up = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            if httpx.get(f"{base}/api/health", timeout=2).status_code == 200:
                up = True
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    if not up:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        pytest.fail(f"сервер не поднялся; лог: {log_path.read_text(encoding='utf-8', errors='replace')[-2000:]}")

    # MCP по умолчанию выключен (гейт /mcp → 403): тесты MCP-инструментов
    # включают его явно — как это делает пользователь в настройках.
    r = httpx.patch(f"{base}/api/ui/settings", json={"mcp_enabled": True}, timeout=5)
    assert r.status_code == 200, f"включение MCP не сработало: {r.status_code} {r.text}"
    assert r.json().get("mcp_enabled") is True

    yield base

    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
    log.close()


def _mcp_call(base: str, name: str, args: dict) -> dict:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    async def run():
        async with streamablehttp_client(f"{base}/mcp") as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                res = await session.call_tool(name, arguments=args)
                return json.loads(res.content[0].text)

    return asyncio.run(run())


def test_mcp_add_person_with_fields(mcp_env):
    out = _mcp_call(mcp_env, "add_person", {
        "last_name": "Смирнова", "first_name": "Анна", "middle_name": "Петровна",
    })
    p = out["person"]
    assert p["name"] == "Смирнова Анна Петровна"
    assert (p["last_name"], p["first_name"], p["middle_name"]) == (
        "Смирнова", "Анна", "Петровна")


def test_mcp_add_person_without_name_errors(mcp_env):
    out = _mcp_call(mcp_env, "add_person", {})
    assert "error" in out


def test_mcp_update_person_legacy_name(mcp_env):
    out = _mcp_call(mcp_env, "add_person", {"name": "Глеб"})
    pid = out["person"]["id"]
    out2 = _mcp_call(mcp_env, "update_person", {"id": pid, "name": "Морозов Фёдор"})
    p = out2["person"]
    assert p["name"] == "Морозов Фёдор"
    assert (p["last_name"], p["first_name"], p["middle_name"]) == (
        "Морозов", "Фёдор", "")


def test_mcp_update_person_fields_merge(mcp_env):
    out = _mcp_call(mcp_env, "add_person", {
        "last_name": "Павлова", "first_name": "Зоя", "middle_name": "Матвеевна",
    })
    pid = out["person"]["id"]
    out2 = _mcp_call(mcp_env, "update_person", {"id": pid, "name_note": "(урожд. Смирнова)"})
    p = out2["person"]
    assert p["name"] == "Павлова Зоя Матвеевна (урожд. Смирнова)"
    assert p["name_note"] == "(урожд. Смирнова)"


def test_mcp_tree_overview_both_shapes(mcp_env):
    """by_generation — СТАРАЯ форма (поколение → list[str] имён; ломающее
    изменение недопустимо); people_by_generation — новая (list[dict] с
    ФИО-полями). Фикс-раунд 20.12.2026."""
    _mcp_call(mcp_env, "add_person", {"last_name": "Смирнова", "first_name": "Анна"})
    out = _mcp_call(mcp_env, "tree_overview", {})
    # Старая форма: значения — list[str].
    for g, names in out["by_generation"].items():
        assert isinstance(names, list), g
        assert all(isinstance(n, str) for n in names), g
    all_names = [n for names in out["by_generation"].values() for n in names]
    assert "Смирнова Анна" in all_names
    # Новая форма: значения — list[dict] с ФИО-полями.
    entries = [e for names in out["people_by_generation"].values() for e in names]
    smirnova = [e for e in entries if e.get("last_name") == "Смирнова"]
    assert smirnova, f"не найдено в people_by_generation: {entries}"
    assert smirnova[0]["name"] == "Смирнова Анна"
    assert smirnova[0]["first_name"] == "Анна"


def test_mcp_add_person_mixed_name_and_fields_error(mcp_env):
    """name + ФИО-поля в одном add_person → ошибка (взаимоисключающие;
    фикс-раунд 20.12.2026)."""
    out = _mcp_call(mcp_env, "add_person", {
        "name": "Кузнецов Анатолий", "first_name": "Анатолий",
    })
    assert "error" in out
