"""MCP-сервер «familytree» (FastMCP, streamable HTTP, монтируется на /mcp).

Инструменты возвращают структурированный JSON-текст, дружелюбный для ИИ.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import ValidationError

from . import db, ui_settings
from .config import MEDIA_DIR

INSTRUCTIONS = """
FamilyTree («Родовое») — семейное генеалогическое дерево.

Доступные операции: обзор дерева, поиск людей, карточка человека
(родители/семьи/дети/медиа), создание и правка людей и связей
(parent_child / family), медиа (загрузка, ссылки, правка метаданных
update_media, аватар, удаление), имя семьи.
ID людей — UUID-строки; в get_person/id-аргументах можно использовать
и точное имя.

Семья (брачный союз) — ОТДЕЛЬНЫЙ объект (add_family / update_family /
remove_family) с периодом: marriage_date (заключение брака), end_date
(развод или смерть одного из супругов), end_reason (divorce|death|other|'').
add_relationship(type='spouse') — совместимый алиас add_family без дат.

Биография — упорядоченные блоки (add_bio_block / update_bio_block /
delete_bio_block); get_person возвращает их в поле blocks. Поле bio в
add_person/update_person — DEPRECATED-шорткат (один legacy-блок).

Настройки интерфейса: get_ui_settings / update_ui_settings (тема,
размер кружков, шрифт, текстура фона).

Заметки дерева: get_tree_notes / set_tree_notes — текст заметок дерева
(per-tree).

Ревизия: get_revision — монотонная сигнатура изменений БД (счётчик всех
записей; паритет REST GET /api/revision). Фронт по ней автообновляется
при изменениях извне.

tree_id (директива владельца 25.12.2026): tree-уровневые тулы
(tree_overview, list_people, get_tree_structure, add_person,
get_tree_notes, set_tree_notes) принимают необязательный tree_id.
Пусто — берётся первое дерево; если в БД НЕСКОЛЬКО деревьев, tree_id
обязателен — при пропуске тул вернёт ошибку со списком деревьев
(id + имя), выберите из него. Данные (люди, поколения, семьи, заметки)
скоупятся по одному дереву; family_name (meta) — глобальное.
""".strip()


def _json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _family_dto(row: dict[str, Any]) -> dict[str, Any]:
    """Строка families → DTO для MCP-ответов (person_a/person_b → a/b)."""
    return {
        "id": row["id"],
        "a": row["person_a"],
        "b": row["person_b"],
        "marriage_date": row.get("marriage_date") or "",
        "end_date": row.get("end_date") or "",
        "end_reason": row.get("end_reason") or "",
        "note": row.get("note") or "",
        "marriage_order_a": row.get("marriage_order_a"),
        "marriage_order_b": row.get("marriage_order_b"),
    }


def _person_card(conn, pid: str) -> dict[str, Any]:
    """Полная карточка: человек + медиа + родственники."""
    person = db.get_person_row(conn, pid)
    if person is None:
        return {}
    media = db.list_media_for_person(conn, pid)
    return {
        "person": person,
        "media": media,
        "blocks": db.list_bio_blocks(conn, pid),
        "parents": db.parents_of(conn, pid),
        "families": [_family_dto(f) for f in db.families_of(conn, pid)],
        "children": db.children_of(conn, pid),
    }


def _compact(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": p["id"],
        "name": p["name"],
        "role": p["role"],
        "years": p["years"],
        "gender": p["gender"],
        "photo": p["photo"],
        # ФИО (дельта 20.12.2026): name — вычисляемая display-строка из этих полей.
        "last_name": p.get("last_name", ""),
        "first_name": p.get("first_name", ""),
        "middle_name": p.get("middle_name", ""),
        "name_note": p.get("name_note", ""),
    }


def _is_url(src: str) -> bool:
    return src.startswith("http://") or src.startswith("https://")


def _resolve_tree_id(
    conn, tree_id: str
) -> tuple[Optional[str], Optional[str]]:
    """Резолв дерева для tree-уровневых тулов → (tree_id, error).

    Директива владельца 25.12.2026: tree_id необязателен. Непустой —
    дерево обязано существовать (иначе error 'tree not found: ...').
    Пустой — в БД ровно одно дерево, оно и берётся; НЕСКОЛЬКО деревьев →
    error со списком деревьев (id + имя), чтобы агент выбрал сам; нет
    деревьев → error. В сигнатуре MCP параметр динамически «обязательным»
    не сделать — проверка в рантайме."""
    if tree_id:
        if db.get_tree_row(conn, tree_id) is None:
            return None, f"tree not found: {tree_id}"
        return tree_id, None
    trees = db.list_trees(conn)
    if not trees:
        return None, "no trees in database"
    if len(trees) == 1:
        return trees[0]["id"], None
    listing = ", ".join(f"{t['id']} ({t['name']})" for t in trees)
    return None, f"tree_id is required; {len(trees)} trees exist: [{listing}]"


def build_mcp() -> FastMCP:
    # Сервер слушает только 127.0.0.1 — DNS-rebinding-защита (валидация
    # Host/Origin) здесь избыточна и ломает локальные тесты (TestClient).
    mcp = FastMCP(
        name="familytree",
        instructions=INSTRUCTIONS,
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool()
    def tree_overview(tree_id: str = "") -> str:
        """Статистика по дереву: имя семьи, число людей, поколения, состав по поколениям.

        tree_id — UUID дерева; пусто — первое дерево (если в БД несколько
        деревьев, tree_id обязателен — иначе ошибка со списком деревьев).
        Статистика скоупится по одному дереву; family_name (meta) — глобальное.
        """
        with db.get_db() as conn:
            tid, err = _resolve_tree_id(conn, tree_id)
            if err:
                return _json({"error": err})
            family_name = db.get_meta(conn, "family_name", "") or ""
            gens = db.compute_generations(conn)
            people = db.list_people_in_tree(conn, tid)
            by_gen_names: dict[int, list[str]] = {}
            by_gen_people: dict[int, list[dict[str, Any]]] = {}
            for p in people:
                g = gens.get(p["id"], 0)
                label = p["name"] or f"(без имени, {p['id'][:8]})"
                by_gen_names.setdefault(g, []).append(label)
                # ФИО (дельта 20.12.2026): display-name + поля источника истины.
                by_gen_people.setdefault(g, []).append({
                    "name": label,
                    "last_name": p.get("last_name", ""),
                    "first_name": p.get("first_name", ""),
                    "middle_name": p.get("middle_name", ""),
                    "name_note": p.get("name_note", ""),
                })
        return _json({
            "family_name": family_name,
            "people_count": len(people),
            # Поколения — в рамках resolved-дерева: gens считается по всем
            # людям БД, но берём только людей этого дерева.
            "generations": (
                (max(gens.get(p["id"], 0) for p in people) + 1) if people else 0
            ),
            # by_generation — СТАРАЯ форма (поколение → list[str] имён):
            # ломающее изменение для существующих MCP-клиентов недопустимо
            # (решение ревью 20.12.2026).
            "by_generation": {
                str(g): sorted(names) for g, names in sorted(by_gen_names.items())
            },
            # ФИО (дельта 20.12.2026): та же группировка, но словарями
            # с ФИО-полями.
            "people_by_generation": {
                str(g): sorted(items, key=lambda x: x["name"])
                for g, items in sorted(by_gen_people.items())
            },
        })

    @mcp.tool()
    def list_people(query: Optional[str] = None, tree_id: str = "") -> str:
        """Список людей дерева. query — поиск по подстроке в name/ФИО-полях/role/years/bio
        (регистронезависимо); поиск скоупится по дереву. tree_id — UUID дерева;
        пусто — первое дерево (если в БД несколько деревьев, tree_id обязателен —
        иначе ошибка со списком деревьев)."""
        with db.get_db() as conn:
            tid, err = _resolve_tree_id(conn, tree_id)
            if err:
                return _json({"error": err})
            if query:
                rows = db.search_people_rows(conn, query, tree_id=tid)
            else:
                rows = db.list_people_in_tree(conn, tid)
        return _json({"count": len(rows), "people": [_compact(r) for r in rows]})

    @mcp.tool()
    def get_person(id_or_name: str) -> str:
        """Полная карточка человека: данные, медиа, родители, семьи, дети.

        Аргумент — UUID id ИЛИ точное имя (регистронезависимо).
        """
        with db.get_db() as conn:
            card = _person_card(conn, id_or_name)
            if not card:
                found = db.find_person_by_name(conn, id_or_name)
                if found is None:
                    matches = db.search_people_rows(conn, id_or_name)
                    if len(matches) == 1:
                        found = matches[0]
                if found is not None:
                    card = _person_card(conn, found["id"])
            if not card:
                return _json({"error": f"person not found: {id_or_name}"})
        return _json(card)

    @mcp.tool()
    def get_tree_structure(tree_id: str = "") -> str:
        """Вся структура дерева компактно: все люди + связи + семьи + поколения.

        Структура скоупится по одному дереву: tree_id — UUID дерева; пусто —
        первое дерево (если в БД несколько деревьев, tree_id обязателен — иначе
        ошибка со списком деревьев).

        У человека поле families — id его семей (см. ключ families на верхнем
        уровне ответа: полные данные — даты брака, причина окончания, note).
        """
        with db.get_db() as conn:
            tid, err = _resolve_tree_id(conn, tree_id)
            if err:
                return _json({"error": err})
            gens = db.compute_generations(conn)
            people = db.list_people_in_tree(conn, tid)
            family_name = db.get_meta(conn, "family_name", "") or ""
            structure = []
            for p in people:
                structure.append({
                    **_compact(p),
                    "gen": gens.get(p["id"], 0),
                    "parents": [r["id"] for r in db.parents_of(conn, p["id"])],
                    "children": [r["id"] for r in db.children_of(conn, p["id"])],
                    "families": [f["id"] for f in db.families_of(conn, p["id"])],
                })
            families = [_family_dto(f) for f in db.list_families(conn, tid)]
        return _json({
            "family_name": family_name,
            "people": structure,
            "families": families,
        })

    @mcp.tool()
    def add_person(
        name: Optional[str] = None,
        role: str = "",
        years: str = "",
        bio: str = "",
        gender: Optional[str] = None,
        parent_ids: Optional[list[str]] = None,
        spouse_id: Optional[str] = None,
        last_name: Optional[str] = None,
        first_name: Optional[str] = None,
        middle_name: Optional[str] = None,
        name_note: Optional[str] = None,
        tree_id: str = "",
    ) -> str:
        """Создать человека. ФИО (дельта 20.12.2026): нужно хотя бы одно из
        name/last_name/first_name (иначе ошибка в ответе); name вместе с любым
        ФИО-полем — ошибка (взаимоисключающие). last/first/middle —
        источник истины: если передано любое из них, name пересобирается как
        «Фамилия Имя Отчество (note)»; legacy-name заполняет поля парсером,
        name сохраняется как есть. parent_ids — id его родителей, spouse_id — id
        супруга (создаётся семья без дат; даты — через add_family).
        tree_id — UUID дерева, в которое создаётся человек; пусто — первое
        дерево (если в БД несколько деревьев, tree_id обязателен — иначе
        ошибка со списком деревьев).

        Возвращает созданного человека (с id) и созданные связи.
        """
        if not (name or "").strip() and not (last_name or "").strip() \
                and not (first_name or "").strip():
            return _json({"error": "at least one of name/last_name/first_name is required"})
        # Смешанный payload (решение ревью 20.12.2026): name вместе с любым
        # ФИО-полем → ошибка вместо молчаливой потери переданного name.
        if (name or "").strip() and any(
                v is not None for v in (last_name, first_name, middle_name, name_note)):
            return _json({"error": "name is mutually exclusive with ФИО fields: "
                                   "pass either name (legacy) or ФИО-поля"})
        parent_ids = parent_ids or []
        with db.get_db() as conn:
            tid, err = _resolve_tree_id(conn, tree_id)
            if err:
                return _json({"error": err})
            for ref in list(dict.fromkeys([*parent_ids, *( [spouse_id] if spouse_id else [])])):
                if db.get_person_row(conn, ref) is None:
                    return _json({"error": f"unknown person id: {ref}"})
            person = db.create_person_row(
                conn, name=name, role=role, years=years, bio="",
                gender=gender, photo=None, photo_alt="",
                last_name=last_name, first_name=first_name,
                middle_name=middle_name, name_note=name_note,
                tree_id=tid,
            )
            if bio:
                db.create_bio_block(conn, person["id"], bio, "legacy", 0)
            # P1-5: общий валидатор рёбер (паритет с REST create_person): все
            # пары проверяются ДО записи первого ребра; при отказе человек
            # удаляется из транзакции — снаружи «ничего не создано».
            for pid in dict.fromkeys(parent_ids):
                err = db.validate_parent_child(conn, pid, person["id"])
                if err:
                    db.delete_person_row(conn, person["id"])
                    return _json({"error": err})
            created_links = []
            for pid in dict.fromkeys(parent_ids):
                db.add_parent_child(conn, pid, person["id"])
                created_links.append({"type": "parent_child", "parent_id": pid, "child_id": person["id"]})
            if spouse_id:
                # P1-1 (ревью 25.12.2026): пара валидируется ДО add_family —
                # паритет с REST create_person и соседними MCP-инструментами
                # (add_family, add_relationship type='spouse'): сам-с-собой и
                # cross-tree запрещены. При отказе созданный человек удаляется
                # из транзакции (паттерн цикла validate_parent_child выше).
                spouse_row = db.get_person_row(conn, spouse_id)
                err = _family_pair_error(conn, person, spouse_row)
                if err:
                    db.delete_person_row(conn, person["id"])
                    return _json({"error": err})
                db.add_family(conn, person["id"], spouse_id)
                created_links.append({"type": "family", "a": person["id"], "b": spouse_id})
        return _json({"person": person, "links": created_links})

    @mcp.tool()
    def update_person(
        id: str,
        name: Optional[str] = None,
        role: Optional[str] = None,
        years: Optional[str] = None,
        bio: Optional[str] = None,
        gender: Optional[str] = None,
        photo: Optional[str] = None,
        photo_alt: Optional[str] = None,
        last_name: Optional[str] = None,
        first_name: Optional[str] = None,
        middle_name: Optional[str] = None,
        name_note: Optional[str] = None,
    ) -> str:
        """Изменить поля человека (id или точное имя). Пустая строка — очистить поле.

        ФИО (дельта 20.12.2026): при передаче last_name/first_name/middle_name/
        name_note они merge'ятся с существующими, name пересобирается на бэкенде;
        при передаче только name — legacy-режим (name как есть, поля из парсера);
        name вместе с любым ФИО-полем — ошибка (взаимоисключающие).
        """
        if (name or "").strip() and any(
                v is not None for v in (last_name, first_name, middle_name, name_note)):
            return _json({"error": "name is mutually exclusive with ФИО fields: "
                                   "pass either name (legacy) or ФИО-поля"})
        with db.get_db() as conn:
            person = db.get_person_row(conn, id) or db.find_person_by_name(conn, id)
            if person is None:
                return _json({"error": f"person not found: {id}"})
            id = person["id"]
            fields = {
                k: v for k, v in {
                    "name": name, "role": role, "years": years,
                    "gender": gender, "photo": photo, "photo_alt": photo_alt,
                    "last_name": last_name, "first_name": first_name,
                    "middle_name": middle_name, "name_note": name_note,
                }.items() if v is not None
            }
            if bio is not None:
                # bio DEPRECATED: блоки есть → ошибка; блоков нет → один legacy-блок
                if db.list_bio_blocks(conn, id):
                    return _json({"error": "bio is deprecated: use bio block endpoints"})
                if bio.strip():
                    db.create_bio_block(conn, id, bio, "legacy", 0)
            updated = db.update_person_row(conn, id, fields)
        return _json({"person": updated})

    @mcp.tool()
    def delete_person(id: str) -> str:
        """Удалить человека (связи и медиа-строки — каскадом; медиа-файлы
        удаляются с диска — P2-10)."""
        with db.get_db() as conn:
            person = db.get_person_row(conn, id) or db.find_person_by_name(conn, id)
            if person is None:
                return _json({"error": f"person not found: {id}"})
            real_id, name = person["id"], person["name"]
            # P2-10: пути медиа собираем ДО удаления записи (после удаления
            # человек не находится); файлы удаляем после коммита транзакции.
            media_paths = db.collect_media_source_paths(conn, [real_id])
            db.delete_person_row(conn, real_id)
        db.delete_media_files(media_paths)
        return _json({"ok": True, "deleted_id": real_id, "name": name})

    @mcp.tool()
    def add_bio_block(id_or_name: str, category: str, text: str, ord: Optional[int] = None) -> str:
        """Добавить блок биографии человеку.

        id_or_name — UUID или точное имя. category — свободная непустая строка,
        рекоменд. таксономия: summary|life|war|stories|documents|questions|legacy.
        ord — порядок внутри человека (по умолчанию — после максимума).
        """
        if not text.strip():
            return _json({"error": "text must be non-empty"})
        if not category.strip():
            return _json({"error": "category must be non-empty"})
        with db.get_db() as conn:
            person = _resolve(conn, id_or_name)
            if person is None:
                return _json({"error": f"person not found: {id_or_name}"})
            block = db.create_bio_block(
                conn, person["id"], text.strip(), category.strip(), ord
            )
        return _json({"block": block})

    @mcp.tool()
    def update_bio_block(
        block_id: str,
        category: Optional[str] = None,
        text: Optional[str] = None,
        ord: Optional[int] = None,
    ) -> str:
        """Частично обновить блок биографии (None-поля не трогаем)."""
        if text is not None and not text.strip():
            return _json({"error": "text must be non-empty"})
        if category is not None and not category.strip():
            return _json({"error": "category must be non-empty"})
        with db.get_db() as conn:
            if db.get_bio_block(conn, block_id) is None:
                return _json({"error": f"bio block not found: {block_id}"})
            block = db.update_bio_block(
                conn, block_id,
                text=text.strip() if text is not None else None,
                category=category.strip() if category is not None else None,
                ord=ord,
            )
        return _json({"block": block})

    @mcp.tool()
    def delete_bio_block(block_id: str) -> str:
        """Удалить блок биографии."""
        with db.get_db() as conn:
            if not db.delete_bio_block(conn, block_id):
                return _json({"error": f"bio block not found: {block_id}"})
        return _json({"ok": True, "deleted_id": block_id})

    def _resolve(conn, ref: str):
        """UUID или точное имя -> person row (или None)."""
        return db.get_person_row(conn, ref) or db.find_person_by_name(conn, ref)

    @mcp.tool()
    def add_relationship(a_id: str, b_id: str, type: str) -> str:
        """Добавить связь: type='parent_child' (a=родитель, b=ребёнок) или type='spouse'.
        a_id/b_id — UUID или точное имя.

        type='spouse' — совместимый алиас add_family: создаёт семью БЕЗ дат
        (период брака задаётся через add_family/update_family).
        """
        with db.get_db() as conn:
            pa, pb = _resolve(conn, a_id), _resolve(conn, b_id)
            if pa is None or pb is None:
                return _json({"error": "both persons must exist (id or exact name)"})
            a_id, b_id = pa["id"], pb["id"]
            if type == "parent_child":
                # P1-5: общий валидатор ребра — паритет с REST add_parent
                # (self-loop, cross-tree, цикл). До этого MCP создавал
                # такие рёбра молча.
                err = db.validate_parent_child(conn, a_id, b_id)
                if err:
                    return _json({"error": err})
                db.add_parent_child(conn, a_id, b_id)
                return _json({"ok": True, "type": "parent_child",
                              "parent_id": a_id, "child_id": b_id})
            if type == "spouse":
                err = _family_pair_error(conn, pa, pb)
                if err:
                    return _json({"error": err})
                row = db.add_family(conn, a_id, b_id)
                return _json({"ok": True, "type": "family", "family": _family_dto(row)})
        return _json({"error": "type must be 'parent_child' or 'spouse'"})

    @mcp.tool()
    def remove_relationship(a_id: str, b_id: str, type: str) -> str:
        """Удалить связь: type='parent_child' (a=родитель, b=ребёнок) или type='spouse'.
        a_id/b_id — UUID или точное имя.

        type='spouse' — совместимый алиас remove_family: удаляет семью пары
        (по id семьи удобнее remove_family).
        """
        with db.get_db() as conn:
            pa, pb = _resolve(conn, a_id), _resolve(conn, b_id)
            if pa is None or pb is None:
                return _json({"error": "both persons must exist (id or exact name)"})
            a_id, b_id = pa["id"], pb["id"]
            if type == "parent_child":
                removed = db.remove_parent_child(conn, a_id, b_id)
            elif type == "spouse":
                removed = db.remove_family_by_pair(conn, a_id, b_id)
            else:
                return _json({"error": "type must be 'parent_child' or 'spouse'"})
        return _json({"ok": True, "removed": removed})

    @mcp.tool()
    def add_family(
        a_id: str,
        b_id: str,
        marriage_date: str = "",
        end_date: str = "",
        end_reason: str = "",
        note: str = "",
        marriage_order_a: Optional[int] = None,
        marriage_order_b: Optional[int] = None,
    ) -> str:
        """Создать семью (брачный союз) с периодом брака.

        a_id/b_id — UUID или точное имя. Даты — строки как есть (свободный
        текст): marriage_date — заключение брака; end_date — развод или
        смерть одного из супругов; end_reason — ''|'divorce'|'death'|'other'
        ('' — период открыт). note — пометка (напр. «предварительно»).
        marriage_order_a/marriage_order_b — ПЕРСОННЫЕ порядковые номера брака
        (целое >= 1; None — не задан; 0 и отрицательные — ошибка): номер
        задаётся для КАЖДОГО человека связи раздельно — у супругов он может
        различаться (для одного 1-й брак, для другого 3-й). Номера привязаны
        к нормализованной паре (a < b в ответе).
        Идемпотентно по паре: семья уже есть — она возвращается как есть.
        """
        err = _family_end_reason_error(end_reason)
        if err:
            return _json({"error": err})
        err = _family_marriage_order_error(marriage_order_a, "marriage_order_a")
        if err:
            return _json({"error": err})
        err = _family_marriage_order_error(marriage_order_b, "marriage_order_b")
        if err:
            return _json({"error": err})
        with db.get_db() as conn:
            pa, pb = _resolve(conn, a_id), _resolve(conn, b_id)
            if pa is None or pb is None:
                return _json({"error": "both persons must exist (id or exact name)"})
            err = _family_pair_error(conn, pa, pb)
            if err:
                return _json({"error": err})
            row = db.add_family(
                conn, pa["id"], pb["id"],
                marriage_date=marriage_date, end_date=end_date,
                end_reason=end_reason, note=note,
                marriage_order_a=marriage_order_a,
                marriage_order_b=marriage_order_b,
            )
        return _json({"family": _family_dto(row)})

    @mcp.tool()
    def update_family(
        family_id: str,
        marriage_date: Optional[str] = None,
        end_date: Optional[str] = None,
        end_reason: Optional[str] = None,
        note: Optional[str] = None,
        marriage_order_a: Optional[int] = None,
        marriage_order_b: Optional[int] = None,
    ) -> str:
        """Частично обновить семью (None-поля не трогаем).

        Семантика причин: end_reason='divorce' → end_date = дата развода;
        'death' → end_date = дата смерти одного из супругов; 'other' —
        произвольная причина; '' — период открыт. Даты — строки как есть.
        marriage_order_a/marriage_order_b — ПЕРСОННЫЕ порядковые номера
        брака (целое >= 1 при явной передаче; None — не трогаем): номера
        для person_a/person_b раздельны и независимы.
        """
        err = _family_end_reason_error(end_reason)
        if err:
            return _json({"error": err})
        err = _family_marriage_order_error(marriage_order_a, "marriage_order_a")
        if err:
            return _json({"error": err})
        err = _family_marriage_order_error(marriage_order_b, "marriage_order_b")
        if err:
            return _json({"error": err})
        with db.get_db() as conn:
            if db.get_family(conn, family_id) is None:
                return _json({"error": f"family not found: {family_id}"})
            row = db.update_family(
                conn, family_id,
                marriage_date=marriage_date, end_date=end_date,
                end_reason=end_reason, note=note,
                marriage_order_a=marriage_order_a,
                marriage_order_b=marriage_order_b,
            )
        if row is None:
            return _json({"error": f"family not found: {family_id}"})
        return _json({"family": _family_dto(row)})

    @mcp.tool()
    def remove_family(family_id: str) -> str:
        """Удалить семью (брачный союз) по id (из get_person/get_tree_structure)."""
        with db.get_db() as conn:
            if not db.remove_family(conn, family_id):
                return _json({"error": f"family not found: {family_id}"})
        return _json({"ok": True, "deleted_id": family_id})

    @mcp.tool()
    def attach_media(
        person_id: str,
        source: str,
        kind: Optional[str] = None,
        title: str = "",
        description: str = "",
    ) -> str:
        """Прикрепить медиа к человеку.

        person_id — UUID или точное имя.
        source — локальный путь (файл копируется в data/media/<pid>/)
        или URL http(s) (сохраняется как есть, kind по умолчанию 'link').
        """
        src = source.strip()
        if not src:
            return _json({"error": "source is empty"})
        with db.get_db() as conn:
            person = _resolve(conn, person_id)
            if person is None:
                return _json({"error": f"person not found: {person_id}"})
            person_id = person["id"]
            if _is_url(src):
                media_kind = kind if kind in {"photo", "video", "text", "doc", "link"} else "link"
                row = db.add_media_row(conn, person_id, media_kind, title, description, None, src)
            else:
                p = Path(src).expanduser()
                if not p.is_absolute():
                    p = Path.cwd() / p
                p = p.resolve()
                if not p.is_file():
                    return _json({"error": f"local file not found: {src}"})
                rel, url = _store_bytes(person_id, p.read_bytes(), p.name)
                media_kind = kind if kind in {"photo", "video", "text", "doc"} else _guess_kind(p.name)
                row = db.add_media_row(conn, person_id, media_kind, title, description, rel, url)
        return _json({"media": row})

    @mcp.tool()
    def list_media(person_id: str) -> str:
        """Список медиа человека (id или точное имя)."""
        with db.get_db() as conn:
            person = db.get_person_row(conn, person_id) or db.find_person_by_name(conn, person_id)
            if person is None:
                return _json({"error": f"person not found: {person_id}"})
            rows = db.list_media_for_person(conn, person["id"])
        return _json({"person_id": person["id"], "count": len(rows), "media": rows})

    @mcp.tool()
    def delete_media(person_id: str, media_id: str) -> str:
        """Удалить медиа человека (строку БД + локальный файл на диске).

        person_id — UUID или точное имя; media_id — UUID медиа (из list_media).
        Локальный файл удаляется из data/media/; внешний URL (http) на диске не
        трогается — удаляется только строка в БД.

        Файл удаляется строгим резолвером db.media_file_for_source_path и ПОСЛЕ
        коммита удаления строки (паритет с REST delete_media, P2-10/P2-11):
        подменённый в БД source_path вне media/ (например "token") файл не
        задевает — резолвер требует строгого вхождения в MEDIA_DIR.
        """
        with db.get_db() as conn:
            person = _resolve(conn, person_id)
            if person is None:
                return _json({"error": f"person not found: {person_id}"})
            row = db.get_media_row(conn, media_id)
            if row is None:
                return _json({"error": f"media not found: {media_id}"})
            if row.get("person_id") != person["id"]:
                return _json({"error": f"media {media_id} не принадлежит человеку {person['id']}"})
            db.delete_media_row(conn, media_id)
            source_path = row.get("source_path")
        if source_path:  # локальный файл — удаляем с диска; внешний URL не трогаем
            f = db.media_file_for_source_path(source_path)
            if f is not None and f.is_file():
                try:
                    f.unlink()
                except OSError:
                    pass
        return _json({"ok": True, "deleted_id": media_id})

    @mcp.tool()
    def update_media(
        media_id: str,
        kind: Optional[str] = None,
        title: Optional[str] = None,
        description: Optional[str] = None,
        rotation: Optional[int] = None,
    ) -> str:
        """Частично обновить метаданные медиа (title/description/kind/rotation).

        media_id — UUID медиа (из list_media). None-поля не трогаем;
        сам файл не меняется (source_path/url неизменны). kind — один из
        photo/video/text/doc/link. rotation — ручной поворот в градусах,
        кратные 90; отрицательные нормализуются в [0, 360) (напр. -90 → 270).
        """
        if kind is not None and kind not in {"photo", "video", "text", "doc", "link"}:
            return _json({"error": f"kind must be photo|video|text|doc|link, got: {kind}"})
        if rotation is not None:
            if rotation % 90 != 0:
                return _json({"error": f"rotation must be a multiple of 90, got: {rotation}"})
            rotation = (rotation % 360 + 360) % 360
        if kind is None and title is None and description is None and rotation is None:
            return _json({"error": "нужно указать хотя бы одно из kind/title/description/rotation"})
        with db.get_db() as conn:
            row = db.update_media_row(
                conn, media_id, kind=kind, title=title, description=description,
                rotation=rotation,
            )
        if row is None:
            return _json({"error": f"media not found: {media_id}"})
        return _json({"media": row})

    @mcp.tool()
    def set_avatar(person_id: str, source: str) -> str:
        """Установить фото человека (people.photo). id или точное имя.

        source — локальный путь (файл копируется в data/media/<pid>/)
        или URL http(s). Пустая строка — убрать фото.
        """
        src = source.strip()
        with db.get_db() as conn:
            person = db.get_person_row(conn, person_id) or db.find_person_by_name(conn, person_id)
            if person is None:
                return _json({"error": f"person not found: {person_id}"})
            pid = person["id"]
            if not src:
                photo = None
            elif _is_url(src):
                photo = src
            else:
                p = Path(src).expanduser()
                if not p.is_absolute():
                    p = Path.cwd() / p
                p = p.resolve()
                if not p.is_file():
                    return _json({"error": f"local file not found: {src}"})
                rel, _ = _store_bytes(pid, p.read_bytes(), p.name)
                photo = rel
            db.update_person_row(conn, pid, {"photo": photo})
            person = db.get_person_row(conn, pid)
        return _json({"ok": True, "person": person})

    @mcp.tool()
    def set_family_name(name: str) -> str:
        """Установить имя семьи (meta.family_name)."""
        with db.get_db() as conn:
            db.set_meta(conn, "family_name", name)
        return _json({"family_name": name})

    @mcp.tool()
    def get_tree_notes(tree_id: str = "") -> str:
        """Заметки дерева (текст). tree_id — UUID дерева; пусто — первое
        дерево (если в БД несколько деревьев, tree_id обязателен — иначе
        ошибка со списком деревьев). Возвращает {"tree_id", "notes"}."""
        with db.get_db() as conn:
            tid, err = _resolve_tree_id(conn, tree_id)
            if err:
                return _json({"error": err})
            notes = db.get_tree_notes(conn, tid)
            if notes is None:
                return _json({"error": f"tree not found: {tid}"})
            return _json({"tree_id": tid, "notes": notes})

    @mcp.tool()
    def set_tree_notes(notes: str, tree_id: str = "") -> str:
        """Полная замена текста заметок дерева. notes — новый текст (пустая
        строка очищает заметки). tree_id — UUID дерева; пусто — первое
        дерево (если в БД несколько деревьев, tree_id обязателен — иначе
        ошибка со списком деревьев). Возвращает {"tree_id", "notes"}."""
        with db.get_db() as conn:
            tid, err = _resolve_tree_id(conn, tree_id)
            if err:
                return _json({"error": err})
            if not db.set_tree_notes(conn, tid, notes):
                return _json({"error": f"tree not found: {tid}"})
            return _json({"tree_id": tid, "notes": notes})

    @mcp.tool()
    def get_revision() -> str:
        """Монотонная сигнатура изменений БД: целое число — счётчик ВСЕХ
        записей (REST, MCP, сид). Паритет REST GET /api/revision.
        Фронт по значению автообновляется при изменениях извне
        (опрос ~раз в 5 секунд). Возвращает {"revision": <int>}.
        """
        with db.get_db() as conn:
            return _json({"revision": db.get_revision(conn)})

    @mcp.tool()
    def get_ui_settings() -> str:
        """Настройки интерфейса: тема (dark/light), размер кружков (px),
        размер шрифта подписей (px), прозрачность текстуры (0–1),
        шрифт (sans/serif/round), рубильник MCP (bool)."""
        with db.get_db() as conn:
            return _json(ui_settings.get_settings(conn))

    @mcp.tool()
    def update_ui_settings(patch_json: str) -> str:
        """Частично обновить настройки интерфейса.

        Аргумент patch_json — JSON-объект с любыми ключами:
        theme ("dark"|"light"), circle_size (80–200), font_size (12–20),
        texture_opacity (0–1), font_family ("sans"|"serif"|"round"),
        mcp_enabled (bool). Неизвестный ключ → ошибка, значение вне
        диапазона → ошибка. Возвращает полный набор после обновления.
        ВНИМАНИЕ: mcp_enabled=false отключит этот же транспорт MCP —
        агент отключает собственный транспорт; возвращать управление
        можно только через REST/UI.
        """
        try:
            patch = json.loads(patch_json)
        except ValueError:
            return _json({"error": "patch_json must be valid JSON"})
        if not isinstance(patch, dict):
            return _json({"error": "patch must be a JSON object"})
        try:
            with db.get_db() as conn:
                return _json(ui_settings.patch_settings(conn, patch))
        except ValidationError as exc:
            parts = []
            for e in exc.errors():
                loc = ".".join(str(x) for x in e.get("loc", ()))
                msg = str(e.get("msg", "invalid value"))
                parts.append(f"{loc}: {msg}" if loc else msg)
            return _json({"error": "; ".join(parts) or "validation error"})

    return mcp


# ------------------------------------------------- локальные помощники

def _family_pair_error(conn, pa: dict[str, Any], pb: dict[str, Any]) -> Optional[str]:
    """Валидация пары для семьи: не сам-с-собой, оба в одном дереве."""
    if pa["id"] == pb["id"]:
        return "cannot be own spouse"
    if pa.get("tree_id") != pb.get("tree_id"):
        return (
            f"cross-tree link not allowed: person tree "
            f"{pa.get('tree_id')} != {pb.get('tree_id')}"
        )
    return None


def _family_end_reason_error(end_reason: Optional[str]) -> Optional[str]:
    """Проверка end_reason: '', 'divorce', 'death', 'other' (None — не задан)."""
    if end_reason is None:
        return None
    if end_reason not in {"", "divorce", "death", "other"}:
        return f"end_reason must be '', 'divorce', 'death' or 'other', got: {end_reason}"
    return None


def _family_marriage_order_error(order: Optional[int], field: str) -> Optional[str]:
    """Проверка персонного номера брака (marriage_order_a/_b): None — не задан
    (NULL = «неизвестен»); явное значение — порядковый номер брака, целое >= 1.
    field — имя поля для сообщения («marriage_order_a» или «marriage_order_b»)."""
    if order is None:
        return None
    if order < 1:
        return f"{field} must be >= 1 (null means unknown), got: {order}"
    return None


def _guess_kind(filename: str) -> str:
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext in {"jpg", "jpeg", "png", "webp", "gif"}:
        return "photo"
    if ext in {"mp4", "webm", "mov"}:
        return "video"
    if ext in {"txt", "md"}:
        return "text"
    return "doc"


def _store_bytes(person_id: str, data: bytes, original_name: str) -> tuple[str, str]:
    import re
    import uuid

    name = re.sub(r"[^\w.\-]+", "_", Path(original_name).name, flags=re.UNICODE).lstrip(".")
    stored = f"{uuid.uuid4().hex[:12]}_{name[:100] or 'file'}"
    target_dir = MEDIA_DIR / person_id
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / stored).write_bytes(data)
    rel = f"media/{person_id}/{stored}"
    return rel, f"/{rel}"
