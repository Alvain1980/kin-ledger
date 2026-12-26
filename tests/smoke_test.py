"""Smoke-тест FamilyTree: REST-контракт + MCP round-trip (headless, без браузера).

Запуск:  python tests/smoke_test.py
Поднимает сервер на 127.0.0.1:8791 (KINLEDGER_PORT) с изолированным
временным data-каталогом (KINLEDGER_DATA_DIR) и проверяет каждую
точку контракта. Печатает PASS/FAIL по каждой проверке, итог — в конце.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
HOST = "127.0.0.1"
PORT = 8791
BASE = f"http://{HOST}:{PORT}"
START_TIMEOUT = 40.0

# 1x1 PNG
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ"
    "AAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)

# Ожидаемая gen-раскладка демо-сида (familytree/seed.py — синтетическая
# семья «Ивановы — Кузнецовы»). Ген пересчитывается в тесте из возвращённого
# графа и сверяется с этой картой (по именам).
EXPECTED_GEN = {
    # gen 0 — корни графа (без родителей); Игорь и Борис — «вдовствующие»
    # корни (их родителей демо-сид не заводит)
    "Иванов Иван Петрович": 0,
    "Иванова Зоя Матвеевна (урожд. Мельникова)": 0,
    "Петрова Марфа": 0,
    "Соколов Игорь Петрович": 0,
    "Кузнецов Борис Станиславович": 0,
    "Николаев Артём Викторович": 0,
    "Николаева Мария Романовна": 0,
    # gen 1
    "Иванов Пётр Иванович": 1,
    "Иванова Ирина Романовна (урожд. Петрова)": 1,
    "Соколова Анастасия Артёмовна (урожд. Николаева)": 1,
    # gen 2
    "Иванов Роман Петрович": 2,
    "Кузнецова Нина Игоревна (урожд. Соколова)": 2,
    # gen 3
    "Иванова Виктория Борисовна (урожд. Кузнецова)": 3,
}

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    line = f"  [{mark}] {name}"
    if not ok and detail:
        line += f" — {detail}"
    print(line, flush=True)


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((HOST, port))
            return True
        except OSError:
            return False


def find_free_port(start: int = PORT, span: int = 20) -> int:
    """Первый свободный порт начиная с start (параллельная разработка
    может занять 8791 — тогда тест уходит на следующий)."""
    for p in range(start, start + span):
        if port_free(p):
            return p
    return 0


def wait_for_server(proc: subprocess.Popen) -> bool:
    deadline = time.time() + START_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            r = httpx.get(f"{BASE}/api/health", timeout=2)
            if r.status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    return False


# ------------------------------------------------------------------ REST

def compute_gen_from_edges(parent_child: list[dict], ids: set[str]) -> dict[str, int]:
    """gen(p) = 0, если родителей нет; иначе 1 + max(gen(родителей)).

    Пересчёт из данных GET /api/tree (тест не лезет в БД): та же формула,
    что в db.compute_generations. Guard от цикла: ветка в процессе = 0.
    """
    parents: dict[str, list[str]] = {}
    for e in parent_child:
        parents.setdefault(e["child_id"], []).append(e["parent_id"])
    memo: dict[str, int] = {}
    in_progress: set[str] = set()

    def gen(pid: str) -> int:
        if pid in memo:
            return memo[pid]
        if pid in in_progress:
            return 0
        in_progress.add(pid)
        ps = parents.get(pid, [])
        g = 0 if not ps else 1 + max(gen(p) for p in ps)
        in_progress.discard(pid)
        memo[pid] = g
        return g

    for pid in ids:
        gen(pid)
    return memo


def test_rest(client: httpx.Client) -> None:
    # 1. root: JSON-заглушка (если frontend/ нет) либо index.html
    r = client.get("/")
    body_txt = r.text[:200].lower()
    check("root_serves", r.status_code == 200
          and ("familytree-api" in body_txt or "<!doctype html" in body_txt),
          f"status={r.status_code} body={body_txt[:120]!r}")

    # 2. health
    r = client.get("/api/health")
    ok = r.status_code == 200 and r.json().get("status") == "ok" and r.json().get("people_count") == 14
    check("health", ok, f"status={r.status_code} body={r.text[:200]}")

    # 3. tree: демо-семья (14 человек в БД; в массиве people 13 — изолированный
    #    Смирнов Фёдор Игнатьевич исключён из дерева, но входит в stats.people_count
    #    с 26.12.2026 — решение владельца; 6 пар, 11 рёбер, gen 0–3 —
    #    спецификация familytree/seed.py)
    r = client.get("/api/tree")
    tree = r.json() if r.status_code == 200 else {}
    people = tree.get("people", [])
    ok = (
        r.status_code == 200
        and tree.get("family_name") == "Ивановы — Кузнецовы"
        and len(people) == 13
        and tree.get("stats", {}).get("people_count") == 14
        and tree.get("stats", {}).get("generations") == 4
        and len(tree.get("parent_child", [])) == 11
        and len(tree.get("families", [])) == 6
        and all("media" in p for p in people)
    )
    check("tree_seeded_family", ok,
          f"status={r.status_code} name={tree.get('family_name')!r} "
          f"people={len(people)} stats={tree.get('stats')} "
          f"parent_child={len(tree.get('parent_child', []))} families={len(tree.get('families', []))}")

    # 3b. gen-раскладка: gen пересчитан из возвращённого графа и сверен с
    #     спецификацией (секция «Ожидаемая раскладка», gen 0–3)
    by_name = {p["name"]: p["id"] for p in people}
    gen_by_id = compute_gen_from_edges(tree.get("parent_child", []),
                                       {p["id"] for p in people})
    mismatches = []
    for name, expected in EXPECTED_GEN.items():
        pid = by_name.get(name)
        if pid is None:
            mismatches.append(f"нет человека: {name}")
        elif gen_by_id.get(pid) != expected:
            mismatches.append(f"{name}: gen={gen_by_id.get(pid)}, ждали {expected}")
    check("tree_gen_layout", len(people) == 13 and not mismatches,
          f"mismatches={mismatches[:5]}")

    # 3c. изолированный узел: Смирнов Фёдор Игнатьевич больше НЕ в дереве —
    #     isolation-фильтр в GET /api/tree (решение 12.12.2026); в БД остаётся
    fyodor_in_tree = by_name.get("Смирнов Фёдор Игнатьевич")
    check("tree_isolated_excluded", fyodor_in_tree is None,
          f"fyodor_id={fyodor_in_tree!r} — ожидается отсутствие в дереве")

    # 3d. демо-сид не сеет медиа (правило 11 + публичный снапшот: assets/
    #     исключены): у всех 13 человек в дереве медиа 0 и в БД нет строк media.
    db_conn = sqlite3.connect(str(DATA_DIR / "kinledger.db"), timeout=10)
    db_conn.row_factory = sqlite3.Row
    try:
        media_count = db_conn.execute("SELECT COUNT(*) AS n FROM media").fetchone()["n"]
    finally:
        db_conn.close()
    ok_others = all(len(p.get("media", [])) == 0 for p in people)
    check("seed_no_media", media_count == 0 and ok_others,
          f"media_rows={media_count} others_ok={ok_others}")

    # 4. PATCH /api/family
    r = client.patch("/api/family", json={"family_name": "Ивановы — Кузнецовы (smoke)"})
    ok1 = r.status_code == 200 and r.json() == {"family_name": "Ивановы — Кузнецовы (smoke)"}
    client.patch("/api/family", json={"family_name": "Ивановы — Кузнецовы"})
    r2 = client.get("/api/tree")
    ok = ok1 and r2.json().get("family_name") == "Ивановы — Кузнецовы"
    check("family_name_patch", ok, f"status={r.status_code} body={r.text[:200]}")

    # 5. POST + PATCH + DELETE person
    r = client.post("/api/people", json={"name": "Тест Тестов", "role": "Проверка"})
    ok_post = r.status_code == 201 and "id" in r.json()
    pid = r.json().get("id", "")
    r = client.patch(f"/api/people/{pid}", json={"role": "Новая роль", "years": "1990 — н.в."})
    ok_patch = r.status_code == 200 and r.json().get("role") == "Новая роль"
    r = client.delete(f"/api/people/{pid}")
    ok_del = r.status_code == 200 and r.json() == {"ok": True}
    r = client.get(f"/api/people/{pid}")
    ok_404 = r.status_code == 404 and "error" in r.json()
    check("person_crud", ok_post and ok_patch and ok_del and ok_404,
          f"post={ok_post} patch={ok_patch} del={ok_del} 404={ok_404} ({r.text[:120]})")

    # 6. связи: parent_ids / child_ids / spouse_id + 400 на несуществующий id
    a = client.post("/api/people", json={"name": "А А"}).json()
    b = client.post("/api/people", json={"name": "Б Б"}).json()
    rc = client.post("/api/people",
                     json={"name": "Ц Ц", "parent_ids": [a["id"], b["id"]], "child_ids": []})
    c = rc.json() if rc.status_code == 201 else {}
    ok_create = rc.status_code == 201
    r = client.get(f"/api/people/{c['id']}")
    parent_ids = {p["id"] for p in r.json().get("parents", [])}
    ok_parents = ok_create and r.status_code == 200 and parent_ids == {a["id"], b["id"]}
    rd = client.post("/api/people", json={"name": "Д Д", "spouse_id": a["id"]})
    d = rd.json() if rd.status_code == 201 else {}
    r = client.get(f"/api/people/{a['id']}")
    # POST со spouse_id создаёт СЕМЬЮ (a, Д); в деталях человека — поле families
    # (FamilyPair {id,a,b,...}). Партнёр a — это b (или a при нормализации a<b).
    partner_ids = set()
    for f in r.json().get("families", []):
        if f.get("a") == a["id"]:
            partner_ids.add(f.get("b"))
        elif f.get("b") == a["id"]:
            partner_ids.add(f.get("a"))
    ok_spouse = rd.status_code == 201 and partner_ids == {d["id"]}
    # child_ids: новый человек становится родителем a
    re_ = client.post("/api/people", json={"name": "Е Е", "child_ids": [a["id"]]})
    e = re_.json() if re_.status_code == 201 else {}
    r = client.get(f"/api/people/{a['id']}")
    parent_ids_after = {p["id"] for p in r.json().get("parents", [])}
    ok_child_ids = re_.status_code == 201 and parent_ids_after == {e["id"]}
    # 400: неизвестный id — человек НЕ создаётся
    before = client.get("/api/health").json()["people_count"]
    r = client.post("/api/people", json={"name": "П П", "parent_ids": ["no-such-id"]})
    after = client.get("/api/health").json()["people_count"]
    ok_400 = r.status_code == 400 and "error" in r.json() and before == after
    check("relationships", ok_parents and ok_spouse and ok_child_ids and ok_400,
          f"parents={ok_parents} spouse={ok_spouse} child_ids={ok_child_ids} 400={ok_400} "
          f"({r.status_code} {r.text[:120]})")
    for p in (a, b, c, d, e):
        if p.get("id"):
            client.delete(f"/api/people/{p['id']}")

    # 7. upload media (multipart) + отдача по /media/
    p = client.post("/api/people", json={"name": "Медиа Тест"}).json()
    files = {"file": ("pixel.png", PNG_1PX, "image/png")}
    r = client.post(f"/api/people/{p['id']}/media", files=files,
                    data={"title": "Пиксель", "description": "smoke"})
    m = r.json() if r.status_code == 201 else {}
    url = m.get("url", "")
    r2 = client.get(url) if url else None
    ok_upload = (
        r.status_code == 201
        and m.get("kind") == "photo"  # авто-определение по .png
        and url.startswith("/media/")
        and m.get("source_path", "").startswith("media/")
        and r2 is not None and r2.status_code == 200
        and r2.content == PNG_1PX
        and r2.headers.get("content-type", "").startswith("image/png")
    )
    # файл на диске: <data>/media/<pid>/...
    ok_disk = False
    if ok_upload and m.get("source_path"):
        disk_file = DATA_DIR / m["source_path"]
        ok_disk = disk_file.is_file() and disk_file.read_bytes() == PNG_1PX
    check("media_upload_serve", ok_upload and ok_disk,
          f"status={r.status_code} media={json.dumps(m, ensure_ascii=False)[:200]} disk={ok_disk}")
    MEDIA_ID = m.get("id", "")

    # 8. media/link с внешним URL
    r = client.post(f"/api/people/{p['id']}/media/link",
                    json={"url_or_path": "https://example.com/foto/1.jpg",
                          "title": "Внешнее фото"})
    m2 = r.json() if r.status_code == 201 else {}
    ok = (
        r.status_code == 201
        and m2.get("url") == "https://example.com/foto/1.jpg"
        and m2.get("kind") == "link"
        and m2.get("source_path") is None
    )
    check("media_link_url", ok, f"status={r.status_code} body={r.text[:200]}")
    LINK_MEDIA_ID = m2.get("id", "")

    # 8.5 PATCH media: частичная правка title/description; kind/url не трогаются
    r = client.patch(f"/api/media/{LINK_MEDIA_ID}",
                     json={"title": "Внешнее фото (правка)", "description": "smoke patch"})
    m3 = r.json() if r.status_code == 200 else {}
    ok_patch = (
        r.status_code == 200
        and m3.get("title") == "Внешнее фото (правка)"
        and m3.get("description") == "smoke patch"
        and m3.get("kind") == "link"  # не передан — остался прежним
        and m3.get("url") == "https://example.com/foto/1.jpg"
    )
    r404 = client.patch("/api/media/no-such-id", json={"title": "x"})
    ok_404 = r404.status_code == 404
    r422 = client.patch(f"/api/media/{LINK_MEDIA_ID}", json={"kind": "book"})
    ok_422 = r422.status_code == 422  # невалидный kind отсекается валидацией
    check("media_patch", ok_patch and ok_404 and ok_422,
          f"status={r.status_code} body={r.text[:200]} 404={r404.status_code} 422={r422.status_code}")

    # 9. DELETE media: файл под data/media удаляется, внешний — нет
    r = client.delete(f"/api/media/{MEDIA_ID}")
    ok_del = r.status_code == 200 and r.json() == {"ok": True}
    gone = True
    if MEDIA_ID and m.get("source_path"):
        gone = not (DATA_DIR / m["source_path"]).exists()
    r2 = client.get(url) if url else None
    ok_gone = r2 is not None and r2.status_code == 404
    r3 = client.delete(f"/api/media/{LINK_MEDIA_ID}")
    ok_ext = r3.status_code == 200 and r3.json() == {"ok": True}  # внешний URL не трогаем
    check("media_delete", ok_del and gone and ok_gone and ok_ext,
          f"del={ok_del} file_gone={gone} refetch_404={ok_gone} ext={ok_ext}")
    client.delete(f"/api/people/{p['id']}")

    # 10. UI-настройки: дефолты, частичный patch, персистентность, валидация
    r = client.get("/api/ui/settings")
    s0 = r.json() if r.status_code == 200 else {}
    ok_get = (
        r.status_code == 200
        and s0.get("theme") == "dark"
        and s0.get("circle_size") == 124
        and s0.get("font_size") == 14
        and s0.get("texture_opacity") == 1.0
    )
    r = client.patch("/api/ui/settings", json={"theme": "light", "circle_size": 150})
    s1 = r.json() if r.status_code == 200 else {}
    ok_patch = (
        r.status_code == 200
        and s1.get("theme") == "light"
        and s1.get("circle_size") == 150
        and s1.get("font_size") == s0.get("font_size")  # нетронутые — дефолты
    )
    r = client.get("/api/ui/settings")
    s2 = r.json() if r.status_code == 200 else {}
    ok_persist = s2.get("theme") == "light" and s2.get("circle_size") == 150
    r = client.patch("/api/ui/settings", json={"circle_size": 999})
    ok_422 = r.status_code == 422
    r = client.patch("/api/ui/settings", json={"theme": "neon"})
    ok_422b = r.status_code == 422
    r = client.patch("/api/ui/settings", json={"nope": 1})
    ok_400 = r.status_code == 400
    # возвращаем дефолты, чтобы не засорять последующие проверки
    client.patch("/api/ui/settings", json={"theme": "dark", "circle_size": 124})
    check("ui_settings", ok_get and ok_patch and ok_persist and ok_422 and ok_422b and ok_400,
          f"get={ok_get} patch={ok_patch} persist={ok_persist} "
          f"422_range={ok_422} 422_theme={ok_422b} 400_unknown={ok_400} ({r.status_code})")

    # 10b. Битая meta (M3): сохраняем невалидное значение + незнакомый ключ
    #     прямо в БД; GET обязан вернуть дефолты для битых полей, проигнорировать
    #     незнакомый ключ и не упасть.
    db_path = DATA_DIR / "kinledger.db"
    broken = json.dumps({"circle_size": "abc", "nope": 1})
    meta_conn = sqlite3.connect(str(db_path), timeout=10)
    try:
        meta_conn.execute(
            "INSERT INTO meta(key, value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            ("ui.settings", broken),
        )
        meta_conn.commit()
    finally:
        meta_conn.close()
    r = client.get("/api/ui/settings")
    s_broken = r.json() if r.status_code == 200 else {}
    ok_broken = (
        r.status_code == 200
        and s_broken.get("theme") == "dark"        # дефолт (поле не тронуто)
        and s_broken.get("circle_size") == 124     # битое значение → дефолт
        and s_broken.get("font_size") == 14        # дефолт
        and s_broken.get("texture_opacity") == 1.0  # дефолт
        and "nope" not in s_broken                 # незнакомый ключ игнорируется
    )
    check("ui_settings_broken_meta", ok_broken,
          f"status={r.status_code} body={r.text[:200]}")
    # восстанавливаем валидные настройки, чтобы не засорять последующие проверки
    client.patch("/api/ui/settings", json={"theme": "dark", "circle_size": 124})

    # 10c. Параллельные PATCH (M5): два потока с барьером (максимальное
    #     переплетение) — оба запроса без ошибок, итог согласован: применены
    #     оба merge (поля не пересекаются), состояние валидно.
    barrier = threading.Barrier(2)
    patch_results: list = []

    def _concurrent_patch(payload: dict) -> None:
        try:
            barrier.wait(timeout=10)
            with httpx.Client(base_url=BASE, timeout=10) as c:
                rr = c.patch("/api/ui/settings", json=payload)
            patch_results.append((rr.status_code, rr.text[:200]))
        except Exception as exc:  # noqa: BLE001
            patch_results.append((None, f"{type(exc).__name__}: {exc}"))

    t1 = threading.Thread(target=_concurrent_patch, args=({"circle_size": 100},))
    t2 = threading.Thread(target=_concurrent_patch, args=({"theme": "light"},))
    t1.start(); t2.start()
    t1.join(timeout=30); t2.join(timeout=30)
    both_ok = (
        len(patch_results) == 2
        and all(code == 200 for code, _ in patch_results)
    )
    r = client.get("/api/ui/settings")
    s_final = r.json() if r.status_code == 200 else {}
    ok_concurrent = (
        both_ok
        and r.status_code == 200
        and s_final.get("circle_size") == 100   # merge thread1 применён
        and s_final.get("theme") == "light"     # merge thread2 применён
        and s_final.get("font_size") == 14      # нетронутые — дефолты
    )
    check("ui_settings_concurrent_patch", ok_concurrent,
          f"patches={patch_results} final={json.dumps(s_final, ensure_ascii=False)[:200]}")
    # возвращаем дефолты
    client.patch("/api/ui/settings", json={"theme": "dark", "circle_size": 124})


    # --- блоки биографии (дельта контракта 15.12.2026) ---
    r = client.post("/api/people", json={"name": "Блок-тест", "role": "проверка"})
    ok_create = r.status_code in (200, 201)
    pid = (r.json().get("person") or r.json()).get("id", "")
    r = client.get(f"/api/people/{pid}")
    ok_detail_blocks = r.status_code == 200 and isinstance(r.json().get("blocks"), list)
    r = client.post(f"/api/people/{pid}/blocks", json={"text": "Первый блок", "category": "summary"})
    ok_add1 = r.status_code in (200, 201)
    b1 = r.json()
    r = client.post(f"/api/people/{pid}/blocks", json={"text": "Второй блок"})
    ok_add2 = r.status_code in (200, 201)
    b2 = r.json()
    r = client.post(f"/api/people/{pid}/blocks", json={"text": "Третий блок", "category": "war"})
    ok_add3 = r.status_code in (200, 201)
    b3 = r.json()
    r = client.get(f"/api/people/{pid}")
    blocks = r.json().get("blocks") or []
    ok_order = [b["text"] for b in blocks] == ["Первый блок", "Второй блок", "Третий блок"]
    r = client.patch(f"/api/blocks/{b1['id']}", json={"category": "war", "text": "Первый блок (правка)"})
    ok_patch = r.status_code == 200 and r.json().get("category") == "war"
    # переупорядочивание: первый блок в ord=5 уходит на конец (без ties)
    r = client.patch(f"/api/blocks/{b1['id']}", json={"ord": 5})
    ok_ord = r.status_code == 200
    r = client.get(f"/api/people/{pid}")
    blocks = r.json().get("blocks") or []
    ok_reorder = [b["text"] for b in blocks] == ["Второй блок", "Третий блок", "Первый блок (правка)"]
    r = client.delete(f"/api/blocks/{b3['id']}")
    ok_del = r.status_code == 200
    r = client.get(f"/api/people/{pid}")
    ok_del_gone = len(r.json().get("blocks") or []) == 2
    # поле bio объявлено устаревшим: при наличии блоков PATCH bio → 400
    r = client.patch(f"/api/people/{pid}", json={"bio": "новое полотно"})
    ok_bio_400 = r.status_code == 400
    # сид: у засейянных людей bio переехал в legacy-блоки дословно
    r = client.get("/api/tree")
    seed_ok = False
    for p in r.json().get("people", []):
        if p.get("id") == pid:
            continue
        rr = client.get(f"/api/people/{p['id']}")
        bl = rr.json().get("blocks") or []
        if bl:
            seed_ok = all(b["category"] == "legacy" for b in bl)
            break
    check("bio_blocks", ok_create and ok_detail_blocks and ok_add1 and ok_add2 and ok_add3
          and ok_order and ok_patch and ok_ord and ok_reorder and ok_del and ok_del_gone
          and ok_bio_400 and seed_ok,
          f"create={ok_create} add={ok_add1}/{ok_add2}/{ok_add3} order={ok_order} "
          f"patch={ok_patch} ord={ok_ord} reorder={ok_reorder} del={ok_del}/{ok_del_gone} "
          f"bio400={ok_bio_400} seed={seed_ok}")
    client.delete(f"/api/people/{pid}")

# ------------------------------------------------------------------- MCP

async def mcp_roundtrip() -> None:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    out: dict = {}
    try:
        async with streamablehttp_client(f"{BASE}/mcp") as (read, write, _):
            async with ClientSession(read, write) as session:
                init = await session.initialize()
                out["init"] = getattr(init, "serverInfo", None)
                tools = await session.list_tools()
                out["tools"] = tools.tools
                ov = await session.call_tool("tree_overview", {})
                out["tree_overview"] = ov
                ap = await session.call_tool("add_person", {"name": "МЦП Тестовый", "role": "mcp"})
                out["add_person"] = ap
                lp = await session.call_tool("list_people", {"query": "иванов"})
                out["list_people"] = lp
    except Exception as exc:  # noqa: BLE001
        check("mcp_roundtrip", False, f"exception: {type(exc).__name__}: {exc}")
        return

    def text_of(result) -> str:
        parts = []
        for c in result.content:
            if getattr(c, "text", None):
                parts.append(c.text)
        return "".join(parts)

    ok_init = out.get("init") is not None and getattr(out["init"], "name", "") == "familytree"
    check("mcp_initialize", ok_init, f"serverInfo={out.get('init')}")

    tools = out.get("tools", [])
    names = {t.name for t in tools}
    expected = {
        "tree_overview", "list_people", "get_person", "get_tree_structure",
        "add_person", "update_person", "delete_person", "add_relationship",
        "remove_relationship", "attach_media", "list_media", "delete_media",
        "update_media", "set_avatar", "set_family_name", "get_ui_settings", "update_ui_settings",
        "add_bio_block", "update_bio_block", "delete_bio_block",
        "add_family", "update_family", "remove_family",
        "get_tree_notes", "set_tree_notes",
    }
    check("mcp_tools_list", len(tools) >= 15 and expected <= names,
          f"count={len(tools)} missing={sorted(expected - names)}")

    try:
        ov = json.loads(text_of(out["tree_overview"]))
        ok = ov.get("people_count") == 14 and ov.get("family_name") == "Ивановы — Кузнецовы"
    except Exception as exc:  # noqa: BLE001
        ok, ov = False, f"parse error: {exc}"
    check("mcp_tree_overview", ok, f"result={str(ov)[:200]}")

    try:
        ap = json.loads(text_of(out["add_person"]))
        new_id = ap.get("person", {}).get("id", "")
        r = httpx.get(f"{BASE}/api/people/{new_id}", timeout=5)
        ok = bool(new_id) and r.status_code == 200 and r.json()["person"]["name"] == "МЦП Тестовый"
    except Exception as exc:  # noqa: BLE001
        ok, new_id = False, f"parse error: {exc}"
    check("mcp_add_person", ok, f"new_id={new_id}")

    try:
        lp = json.loads(text_of(out["list_people"]))
        # «иванов» в нижнем регистле должен матчить ветку Ивановых: по именам
        # (Иван Петрович, Зоя Матвеевна, Пётр Иванович, Ирина Романовна,
        # Роман Петрович, Виктория Борисовна — 6 человек) и по упоминаниям
        # в bio (поиск регистронезависимый, вкл. кириллицу)
        ok = lp.get("count", 0) >= 4
    except Exception as exc:  # noqa: BLE001
        ok, lp = False, f"parse error: {exc}"
    check("mcp_list_people_search", ok, f"result={str(lp)[:200]}")


# ------------------------------------------------------------------ main

DATA_DIR: Path = Path(tempfile.gettempdir()) / f"familytree_smoke_{os.getpid()}"


def main() -> int:
    global BASE, PORT
    port = find_free_port()
    if not port:
        print(f"  [FAIL] нет свободного порта в диапазоне {PORT}..{PORT + 20}")
        return 1
    PORT = port
    BASE = f"http://{HOST}:{port}"
    print(f"FamilyTree smoke test — {BASE}")
    env = dict(os.environ)
    env["KINLEDGER_PORT"] = str(PORT)
    env["KINLEDGER_DATA_DIR"] = str(DATA_DIR)
    env["PYTHONUTF8"] = "1"
    # stdout → файл, НЕ pipe: иначе буфер pipe забьётся access-логами
    # и сервер заблокируется на записи (MCP-запрос висила бы вечно)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    log_file = DATA_DIR / "server.log"
    log_fh = open(log_file, "w", encoding="utf-8", errors="replace")
    proc = subprocess.Popen(
        [sys.executable, "run.py"],
        cwd=str(PROJECT_ROOT),
        env=env,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
    )
    print(f"  server pid={proc.pid}, data={DATA_DIR}")
    try:
        if not wait_for_server(proc):
            print("  [FAIL] server did not start")
            print(log_file.read_text(encoding="utf-8", errors="replace")[-3000:])
            return 1
        print("  server is up")

        with httpx.Client(base_url=BASE, timeout=10) as client:
            test_rest(client)
            # MCP по умолчанию выключен (гейт /mcp → 403): перед MCP-roundtrip
            # включаем его явно — как это делает пользователь в настройках.
            r = client.patch("/api/ui/settings", json={"mcp_enabled": True})
            check("mcp_enable", r.status_code == 200 and r.json().get("mcp_enabled") is True,
                  f"PATCH mcp_enabled=true → {r.status_code} {r.text}")
        asyncio.run(mcp_roundtrip())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        log_fh.close()
        if any(not ok for _, ok, _ in RESULTS):
            print("  --- server log (tail) ---")
            print(log_file.read_text(encoding="utf-8", errors="replace")[-3000:])

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\nИтог: {passed}/{total} PASS")
    if passed == total:
        import shutil
        shutil.rmtree(DATA_DIR, ignore_errors=True)
        print("ALL CHECKS PASSED")
        return 0
    print("FAILURES:")
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  - {name}: {detail}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
