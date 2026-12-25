"""compute_generations: итеративный обход (ревью 25.12 #7).

До фикса: рекурсивная gen() — RecursionError на цепочках из >1000
поколений (глубина рекурсии ~число поколений), 500 на GET /api/tree.
После: явный стек + мемоизация; семантика сохранена (gen=0 без
родителей, иначе 1+max(родителей); ветка в процессе = 0 при цикле).
Регрессии: точные gen-значения, цикл/self-loop, REST 200 на глубоком
дереве. Рёбра создаются напрямую в БД — REST-валидатор здесь ни при чём.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from familytree import api, db
from familytree.app import create_app


def _make_chain(dbmod, n: int, tree_id=None) -> list[str]:
    """Линейная цепочка из n людей: chain[i] — родитель chain[i+1]."""
    ids = [f"chain-{i:05d}" for i in range(n)]
    with dbmod.get_db() as conn:
        for i, pid in enumerate(ids):
            conn.execute(
                "INSERT INTO people(id, name, tree_id) VALUES (?, ?, ?)",
                (pid, f"Поколение {i}", tree_id),
            )
        for i in range(n - 1):
            conn.execute(
                "INSERT INTO parent_child(parent_id, child_id) VALUES (?, ?)",
                (ids[i], ids[i + 1]),
            )
    return ids


def test_deep_chain_no_recursion_error(temp_db):
    """1200 поколений: рекурсия падала RecursionError; итеративный обход
    считает без стек-переполнения, gen(i) = i точно."""
    dbmod = temp_db
    dbmod.init_db()
    ids = _make_chain(dbmod, 1200)
    with dbmod.get_db() as conn:
        gens = dbmod.compute_generations(conn)
    assert len(gens) == 1200
    assert all(gens[ids[i]] == i for i in range(1200))


def test_cycle_guard_severs_branch(temp_db):
    """Цикл A↔B: обход не зацикливается; guard «ветка в процессе = 0»
    сохранён — значения как у рекурсивной reference-реализации (обход
    стартует с 'a' по rowid people: gen(a)=2, gen(b)=1)."""
    dbmod = temp_db
    dbmod.init_db()
    with dbmod.get_db() as conn:
        conn.execute("INSERT INTO people(id, name) VALUES ('a', 'A')")
        conn.execute("INSERT INTO people(id, name) VALUES ('b', 'B')")
        conn.execute("INSERT INTO parent_child(parent_id, child_id) VALUES ('b', 'a')")
        conn.execute("INSERT INTO parent_child(parent_id, child_id) VALUES ('a', 'b')")
        gens = dbmod.compute_generations(conn)
    assert gens == {"a": 2, "b": 1}


def test_self_loop_gets_one(temp_db):
    """Self-loop (человек — собственный родитель): gen=1, обход завершается."""
    dbmod = temp_db
    dbmod.init_db()
    with dbmod.get_db() as conn:
        conn.execute("INSERT INTO people(id, name) VALUES ('s', 'S')")
        conn.execute("INSERT INTO parent_child(parent_id, child_id) VALUES ('s', 's')")
        gens = dbmod.compute_generations(conn)
    assert gens == {"s": 1}


def test_diamond_semantics(temp_db):
    """Базовая семантика: gen=0 без родителей, иначе 1+max(родителей)."""
    dbmod = temp_db
    dbmod.init_db()
    with dbmod.get_db() as conn:
        for pid in ("x", "p1", "p2", "top"):
            conn.execute("INSERT INTO people(id, name) VALUES (?, ?)", (pid, pid))
        conn.execute("INSERT INTO parent_child(parent_id, child_id) VALUES ('x', 'p1')")
        conn.execute("INSERT INTO parent_child(parent_id, child_id) VALUES ('x', 'p2')")
        conn.execute("INSERT INTO parent_child(parent_id, child_id) VALUES ('p1', 'top')")
        conn.execute("INSERT INTO parent_child(parent_id, child_id) VALUES ('p2', 'top')")
        gens = dbmod.compute_generations(conn)
    assert gens == {"x": 0, "p1": 1, "p2": 1, "top": 2}


def test_api_tree_deep_chain_200(temp_db, monkeypatch):
    """REST-регрессия (#7): глубокое дерево (1200 поколений) — GET /api/tree
    отвечает 200 (до фикса — RecursionError -> 500), generations=1200."""
    dbmod = temp_db
    dbmod.init_db()
    monkeypatch.setattr(api, "MEDIA_DIR", dbmod.MEDIA_DIR)
    monkeypatch.setattr(api, "DATA_DIR", dbmod.DATA_DIR)
    with dbmod.get_db() as conn:
        tree = dbmod.create_tree(conn, "Глубокое")
    _make_chain(dbmod, 1200, tree_id=tree["id"])
    with TestClient(create_app()) as client:
        r = client.get("/api/tree")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["stats"]["generations"] == 1200
    assert body["stats"]["people_count"] == 1200
