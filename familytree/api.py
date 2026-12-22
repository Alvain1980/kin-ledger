"""REST API (FastAPI router) — замороженный контракт, см. docs/API_CONTRACT.md."""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, FastAPI, File, Form, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi import Request
from fastapi.exceptions import RequestValidationError
from starlette.staticfiles import StaticFiles

from . import config, db, ui_settings
from .config import DATA_DIR, FRONTEND_DIR, MEDIA_DIR
from .models import (
    BioBlock,
    BioBlockCreate,
    BioBlockPatch,
    FamilyCreate,
    FamilyPair,
    FamilyPatch,
    FamilyUpdate,
    Media,
    MediaLinkCreate,
    MediaPatch,
    MediaKind,
    ParentLinkCreate,
    Person,
    PersonCreate,
    PersonPatch,
    PersonWithMedia,
    Tree,
    TreeCreate,
    TreePatch,
    TreeResponse,
    UiSettings,
)

router = APIRouter()

PHOTO_EXTS = {"jpg", "jpeg", "png", "webp", "gif"}
VIDEO_EXTS = {"mp4", "webm", "mov"}
TEXT_EXTS = {"txt", "md"}
ALL_KINDS = {"photo", "video", "text", "doc", "link"}


class ApiError(Exception):
    """Ошибка API → JSON {"error": "..."} с нужным статусом."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


# ------------------------------------------------------------- helpers

def guess_kind(filename: str, explicit: Optional[str] = None) -> str:
    """Авто-определение kind по расширению (если explicit не задан)."""
    if explicit in ALL_KINDS:
        return explicit
    ext = Path(filename).suffix.lower().lstrip(".")
    if ext in PHOTO_EXTS:
        return "photo"
    if ext in VIDEO_EXTS:
        return "video"
    if ext in TEXT_EXTS:
        return "text"
    return "doc"


def _safe_name(filename: str) -> str:
    name = Path(filename).name  # только базовое имя, без путей
    name = re.sub(r"[^\w.\-]+", "_", name, flags=re.UNICODE).lstrip(".")
    return name[:100] or "file"


def store_upload(person_id: str, data: bytes, original_name: str) -> tuple[str, str]:
    """Сохраняет байты в data/media/<person_id>/<uuid>_<имя>.

    Возвращает (source_path относительно data/, url "/media/...").
    """
    stored = f"{uuid.uuid4().hex[:12]}_{_safe_name(original_name)}"
    target_dir = MEDIA_DIR / person_id
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / stored).write_bytes(data)
    rel = f"media/{person_id}/{stored}"
    return rel, f"/{rel}"


def resolve_local_path(src: str) -> Path:
    """Локальный путь из запроса; если файла нет — ApiError(400)."""
    p = Path(src).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    p = p.resolve()
    if not p.is_file():
        raise ApiError(400, f"local file not found: {src}")
    return p


def copy_local_file(person_id: str, src: Path) -> tuple[str, str]:
    """Копирует локальный файл в data/media/<person_id>/ (как store_upload)."""
    return store_upload(person_id, src.read_bytes(), src.name)


def safe_data_file(rel_path: str) -> Optional[Path]:
    """Разрешает путь под data/ (защита от traversal); None — если вне data/."""
    try:
        candidate = (DATA_DIR / rel_path).resolve()
        data_root = DATA_DIR.resolve()
        if candidate == data_root or data_root not in candidate.parents:
            return None
        return candidate
    except (OSError, ValueError):
        return None


def person_or_404(conn, pid: str) -> dict[str, Any]:
    person = db.get_person_row(conn, pid)
    if person is None:
        raise ApiError(404, f"person not found: {pid}")
    return person


def _collect_descendants(conn, pid: str) -> set[str]:
    """Все потомки pid (дети, внуки, …) в графе родитель→ребёнок.

    Обход с множеством посещённых: завершается даже если в графе уже есть цикл.
    """
    result: set[str] = set()
    stack = [pid]
    while stack:
        for child in db.children_of(conn, stack.pop()):
            if child["id"] not in result:
                result.add(child["id"])
                stack.append(child["id"])
    return result


def _family_dto(row: dict[str, Any]) -> dict[str, Any]:
    """Строка families → FamilyPair DTO (person_a/person_b → a/b)."""
    return {
        "id": row["id"],
        "a": row["person_a"],
        "b": row["person_b"],
        "marriage_date": row.get("marriage_date") or "",
        "end_date": row.get("end_date") or "",
        "end_reason": row.get("end_reason") or "",
        "note": row.get("note") or "",
    }


# ------------------------------------------------------------ endpoints

@router.get("/api/health")
def health() -> dict[str, Any]:
    with db.get_db() as conn:
        n = conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]
    return {"status": "ok", "people_count": n}


@router.get("/api/meta")
def meta(request: Request) -> dict[str, Any]:
    """Публичные метаданные сервера (security-слой 21.12.2026).

    ЕДИНСТВЕННЫЙ публичный /api-маршрут (auth-обёртка app.py пропускает его):
    фронт по нему узнаёт network-режим (баннер «сервер доступен по сети»)
    и нужен ли токен (TokenGate). auth_required — ЖИВОЙ статус провайдера
    токена (env → файл на текущий момент): live-генерация ключа через
    настройки сразу делает meta.auth_required=true, иначе TokenGate не
    узнал бы о закрытии сервера до перезагрузки страницы.
    """
    token, _ = request.app.state.token_provider.current()
    return {
        "network_mode": bool(request.app.state.network_mode),
        "auth_required": token is not None,
    }


# ------------------------------------------------- ключ доступа (bearer-токен)

def _token_status(request: Request) -> dict[str, Any]:
    """Текущий статус ключа: значение, источник (env/file) и нужна ли auth."""
    token, source = request.app.state.token_provider.current()
    return {
        "token": token,
        "source": source,
        "auth_required": token is not None,
    }


@router.get("/api/auth/token")
def get_auth_token(request: Request) -> dict[str, Any]:
    """Статус ключа доступа (блок «Ключ доступа» в настройках).

    Закрыт как остальные /api/* при включённом auth — вызывающий уже
    аутентифицирован; при auth-выключенном сервере (localhost без токена)
    открыт. env-приоритет: задан FAMILYTREE_TOKEN → source='env', значение
    ключа — то, что принимает сервер.
    """
    return _token_status(request)


@router.post("/api/auth/token")
def generate_auth_token() -> dict[str, str]:
    """Генерация/ротация ключа доступа (live: действует сразу, без рестарта).

    Новый токен (secrets.token_urlsafe(24)) записывается в <DATA_DIR>/token
    (перетирание старого = ротация) и печатается в консоль в том же стиле,
    что и network-автоген. Env FAMILYTREE_TOKEN приоритетнее файла — тогда
    409: генерация бессмысленна, сервер принимает только env-токен.
    """
    if config.env_token():
        raise ApiError(
            409, "env FAMILYTREE_TOKEN в приоритете, файл игнорируется"
        )
    token = config.new_token()
    config.write_token_file(token)
    config.print_token_notice("ключ доступа сгенерирован через настройки.")
    return {"token": token}


@router.delete("/api/auth/token")
def delete_auth_token(request: Request) -> dict[str, Any]:
    """Удаление файла ключа: localhost снова открыт без трения (live).

    Env-токен удалением файла не трогается (приоритет env) — статус вернётся
    с source='env'. Возвращает новый статус ключа (как GET).
    """
    config.delete_token_file()
    return _token_status(request)


@router.get("/api/tree", response_model=TreeResponse)
def get_tree(tree_id: Optional[str] = None) -> dict[str, Any]:
    with db.get_db() as conn:
        # Разрешаем дерево: явный tree_id или первое (дефолтное) — backward-compat.
        if tree_id:
            tree = db.get_tree_row(conn, tree_id)
            if tree is None:
                raise ApiError(404, f"tree not found: {tree_id}")
        else:
            tree = db.get_first_tree(conn)

        if tree is None:
            # Деревьев нет вовсе — пустой ответ (старая пустая БД).
            return {
                "family_name": "",
                "tree_id": None,
                "people": [],
                "isolated": [],
                "parent_child": [],
                "families": [],
                "stats": {"people_count": 0, "generations": 0},
            }

        tid = tree["id"]
        family_name = tree["name"]
        # gens считаем глобально (compute_generations не скоуплен), но в ответ
        # берём только людей и рёбра текущего дерева.
        gens = db.compute_generations(conn)
        tree_people = db.list_people_in_tree(conn, tid)
        tree_ids = {p["id"] for p in tree_people}
        # Рёбра режем по членству в дереве: cross-tree связей не существует
        # (валидация при создании), но защищаемся на всякий случай.
        parent_child = [
            e for e in db.list_parent_child(conn)
            if e["parent_id"] in tree_ids and e["child_id"] in tree_ids
        ]
        family_rows = [
            f for f in db.list_families(conn)
            if f["person_a"] in tree_ids and f["person_b"] in tree_ids
        ]
        families = [_family_dto(f) for f in family_rows]
        # Изолированные (без родительских рёбер и без семьи) не входят в
        # визуальное дерево, но остаются в БД (решение 12.12.2026). Поле
        # `isolated` добавлено по запросу 13.12.2026: люди без связей нужны
        # фронтенду в списках кандидатов «Мать»/«Отец».
        connected: set[str] = set()
        for e in parent_child:
            connected.add(e["parent_id"])
            connected.add(e["child_id"])
        for s in families:
            connected.add(s["a"])
            connected.add(s["b"])
        all_people = sorted(
            tree_people, key=lambda p: (gens.get(p["id"], 0), p["name"])
        )
        people = [p for p in all_people if p["id"] in connected]
        isolated = [p for p in all_people if p["id"] not in connected]
        media_by_person: dict[str, list[dict]] = {}
        for m in conn.execute(
            "SELECT * FROM media ORDER BY created_at, id"
        ).fetchall():
            if m["person_id"] in tree_ids:
                media_by_person.setdefault(m["person_id"], []).append(dict(m))
        payload_people = [
            {**p, "media": [Media.model_validate(m) for m in media_by_person.get(p["id"], [])]}
            for p in people
        ]
        # isolated несут media наравне с people (фикс 15.12): у изолированного
        # человека может быть медиа, иначе оно не доезжает до UI («Медиа пока нет»).
        payload_isolated = [
            {**p, "media": [Media.model_validate(m) for m in media_by_person.get(p["id"], [])]}
            for p in isolated
        ]
        tree_gens = [gens.get(p["id"], 0) for p in tree_people]
        generations = (max(tree_gens) + 1) if tree_gens else 0

    return {
        "family_name": family_name,
        "tree_id": tid,
        "people": payload_people,
        "isolated": payload_isolated,
        "parent_child": parent_child,
        "families": families,
        "stats": {"people_count": len(people), "generations": generations},
    }


@router.get("/api/people/{person_id}")
def get_person(person_id: str) -> dict[str, Any]:
    with db.get_db() as conn:
        person = person_or_404(conn, person_id)
        media = [dict(r) for r in conn.execute(
            "SELECT * FROM media WHERE person_id = ? ORDER BY created_at, id",
            (person_id,),
        ).fetchall()]
        blocks = db.list_bio_blocks(conn, person_id)
        families = [_family_dto(f) for f in db.families_of(conn, person_id)]
    return {
        "person": {**person, "media": media},
        "blocks": blocks,
        "parents": _related(person_id, "parents"),
        "families": families,
        "children": _related(person_id, "children"),
    }


def _related(pid: str, kind: str) -> list[dict[str, Any]]:
    with db.get_db() as conn:
        if kind == "parents":
            return db.parents_of(conn, pid)
        return db.children_of(conn, pid)


@router.post("/api/people", status_code=201, response_model=Person)
def create_person(body: PersonCreate) -> dict[str, Any]:
    # ФИО (дельта 20.12.2026): нужно хотя бы одно из name/last_name/first_name.
    if not (body.name or "").strip() and not (body.last_name or "").strip() \
            and not (body.first_name or "").strip():
        raise ApiError(422, "at least one of name/last_name/first_name is required")
    # Смешанный payload (решение ревью 20.12.2026): name вместе с любым
    # ФИО-полем → 422 — явная ошибка вместо молчаливой потери переданного name.
    if (body.name or "").strip() and any(
            v is not None for v in (body.last_name, body.first_name,
                                    body.middle_name, body.name_note)):
        raise ApiError(422, "name is mutually exclusive with ФИО fields: "
                            "pass either name (legacy) or ФИО-поля "
                            "(name пересобирается на бэкенде)")
    with db.get_db() as conn:  # атомарно: человек + связи в одной транзакции
        # Разрешаем целевое дерево: явный tree_id (должен существовать) или
        # первое (дефолтное). Если деревьев нет — tree_id остаётся NULL.
        if body.tree_id:
            tree = db.get_tree_row(conn, body.tree_id)
            if tree is None:
                raise ApiError(400, f"unknown tree id: {body.tree_id}")
            target_tree = tree["id"]
        else:
            first = db.get_first_tree(conn)
            target_tree = first["id"] if first else None

        # Валидация ссылок: каждый id существует И лежит в том же дереве.
        refs = dict.fromkeys(
            [*body.parent_ids, *body.child_ids,
             *([body.spouse_id] if body.spouse_id else [])]
        )
        for ref in refs:
            p = db.get_person_row(conn, ref)
            if p is None:
                raise ApiError(400, f"unknown person id: {ref}")
            if target_tree is not None and p.get("tree_id") != target_tree:
                raise ApiError(
                    400,
                    f"cross-tree link not allowed: {ref} "
                    f"(tree {p.get('tree_id')} != {target_tree})",
                )

        person = db.create_person_row(
            conn,
            name=body.name,
            role=body.role,
            years=body.years,
            bio=body.bio,
            gender=body.gender,
            photo=body.photo,
            photo_alt=body.photo_alt,
            last_name=body.last_name,
            first_name=body.first_name,
            middle_name=body.middle_name,
            name_note=body.name_note,
            tree_id=target_tree,
        )
        if body.bio:
            db.create_bio_block(conn, person["id"], body.bio, "legacy", 0)
            person["bio"] = ""
        for pid in dict.fromkeys(body.parent_ids):
            db.add_parent_child(conn, pid, person["id"])
        for cid in dict.fromkeys(body.child_ids):
            db.add_parent_child(conn, person["id"], cid)
        if body.spouse_id:
            db.add_family(conn, person["id"], body.spouse_id)
    return person


@router.patch("/api/people/{person_id}", response_model=Person)
def patch_person(person_id: str, body: PersonPatch) -> dict[str, Any]:
    fields = body.model_dump(exclude_unset=True)
    # Контракт: photo_alt — str ('' = без подписи); явный null нормализуем в пустую
    # строку, иначе ответная модель Person (photo_alt: str) уронит serialize.
    # photo, напротив, легально принимает null («фото нет»).
    if "photo_alt" in fields and fields["photo_alt"] is None:
        fields["photo_alt"] = ""
    # Явный null в ФИО-полях → '' (прецедент photo_alt, фикс-раунд 20.12.2026):
    # иначе NULL уходит в SQL и ломает сериализацию Person.
    for k in ("last_name", "first_name", "middle_name", "name_note"):
        if k in fields and fields[k] is None:
            fields[k] = ""
    # Смешанный payload: name вместе с любым ФИО-полем → 422 (вместо
    # молчаливой потери переданного name).
    if (fields.get("name") or "").strip() and any(
            fields.get(k) is not None
            for k in ("last_name", "first_name", "middle_name", "name_note")):
        raise ApiError(422, "name is mutually exclusive with ФИО fields: "
                            "pass either name (legacy) or ФИО-поля "
                            "(name пересобирается на бэкенде)")
    bio_shorthand = fields.pop("bio", None)
    with db.get_db() as conn:
        if bio_shorthand is not None:
            person = db.get_person_row(conn, person_id)
            if person is None:
                raise ApiError(404, f"person not found: {person_id}")
            # bio DEPRECATED: блоки есть → 400; блоков нет → один legacy-блок
            if db.list_bio_blocks(conn, person_id):
                raise ApiError(400, "bio is deprecated: use bio block endpoints")
            if bio_shorthand.strip():
                db.create_bio_block(conn, person_id, bio_shorthand, "legacy", 0)
        person = db.update_person_row(conn, person_id, fields)
    if person is None:
        raise ApiError(404, f"person not found: {person_id}")
    return person


@router.delete("/api/people/{person_id}")
def delete_person(person_id: str) -> dict[str, Any]:
    with db.get_db() as conn:
        existed = db.delete_person_row(conn, person_id)
    if not existed:
        raise ApiError(404, f"person not found: {person_id}")
    return {"ok": True}  # parent_child/media — каскадом, families — явно в delete_person_row; файлы на диске остаются


@router.post("/api/people/{child_id}/parents")
def add_parent(child_id: str, body: ParentLinkCreate) -> dict[str, Any]:
    """Привязывает существующего человека как родителя существующего (идемпотентно)."""
    parent_id = body.parent_id
    with db.get_db() as conn:
        child = person_or_404(conn, child_id)
        parent = db.get_person_row(conn, parent_id)
        if parent is None:
            raise ApiError(400, f"unknown person id: {parent_id}")
        if parent_id == child_id:
            raise ApiError(400, "cannot be own parent")
        # Cross-tree: родитель и ребёнок должны быть в одном дереве.
        if child.get("tree_id") != parent.get("tree_id"):
            raise ApiError(
                400,
                f"cross-tree link not allowed: parent tree "
                f"{parent.get('tree_id')} != child tree {child.get('tree_id')}",
            )
        # Цикл: родитель не должен быть потомком ребёнка — иначе ребро
        # замкнёт петлю в графе (ребёнок станет предком собственного родителя).
        if parent_id in _collect_descendants(conn, child_id):
            raise ApiError(400, "cycle detected: parent is a descendant")
        exists = conn.execute(
            "SELECT 1 FROM parent_child WHERE parent_id = ? AND child_id = ?",
            (parent_id, child_id),
        ).fetchone() is not None
        if exists:
            return {"ok": True}  # идемпотентно: ребро уже есть
        db.add_parent_child(conn, parent_id, child_id)
    return {"ok": True, "parent_id": parent_id, "child_id": child_id}


@router.delete("/api/people/{child_id}/parents/{parent_id}")
def remove_parent(child_id: str, parent_id: str) -> dict[str, Any]:
    """Снимает ребро родитель↔ребёнок. Идемпотентно: нет ребра — тоже {"ok": true}."""
    with db.get_db() as conn:
        person_or_404(conn, child_id)
        if db.get_person_row(conn, parent_id) is None:
            raise ApiError(404, f"person not found: {parent_id}")
        db.remove_parent_child(conn, parent_id, child_id)
    return {"ok": True}


@router.post("/api/people/{person_id}/families", response_model=FamilyPair)
def create_family(person_id: str, body: FamilyCreate) -> dict[str, Any]:
    """Создать семью (брачный союз) с периодом — дельта контракта 18.12.2026.

    Валидация по образцу прежних spouses-роутов: супруг существует, не сам-с-
    собой, тот же tree. Идемпотентно по паре: если семья уже есть — она
    возвращается как есть (даты не затираются). Даты — строки как есть
    (свободный текст): marriage_date — заключение брака, end_date — развод
    или смерть одного из супругов (end_reason: divorce|death|other|'').
    """
    with db.get_db() as conn:
        person = person_or_404(conn, person_id)
        spouse = db.get_person_row(conn, body.person_b)
        if spouse is None:
            raise ApiError(400, f"unknown person id: {body.person_b}")
        if body.person_b == person_id:
            raise ApiError(400, "cannot be own spouse")
        # Cross-tree: супруги должны быть в одном дереве.
        if person.get("tree_id") != spouse.get("tree_id"):
            raise ApiError(
                400,
                f"cross-tree link not allowed: spouse tree "
                f"{spouse.get('tree_id')} != person tree {person.get('tree_id')}",
            )
        row = db.add_family(
            conn,
            person_id,
            body.person_b,
            marriage_date=body.marriage_date,
            end_date=body.end_date,
            end_reason=body.end_reason,
            note=body.note,
        )
    return _family_dto(row)


@router.patch("/api/families/{family_id}", response_model=FamilyPair)
def update_family(family_id: str, body: FamilyUpdate) -> dict[str, Any]:
    """Частично обновить семью (даты/причина/note); None-поля не трогаем."""
    fields = body.model_dump(exclude_unset=True)
    with db.get_db() as conn:
        if db.get_family(conn, family_id) is None:
            raise ApiError(404, f"family not found: {family_id}")
        row = db.update_family(conn, family_id, **fields)
    if row is None:
        raise ApiError(404, f"family not found: {family_id}")
    return _family_dto(row)


@router.delete("/api/families/{family_id}")
def delete_family(family_id: str) -> dict[str, Any]:
    """Удалить семью. 404 — семьи нет."""
    with db.get_db() as conn:
        if not db.remove_family(conn, family_id):
            raise ApiError(404, f"family not found: {family_id}")
    return {"ok": True}


@router.post("/api/people/{person_id}/media", status_code=201, response_model=Media)
async def upload_media(
    person_id: str,
    file: UploadFile = File(...),
    title: str = Form(""),
    description: str = Form(""),
    kind: Optional[MediaKind] = Form(None),
) -> dict[str, Any]:
    # Async-эндпоинт не выполняет sync SQLite на event loop: и проверка человека
    # (read), и запись (диск store_upload + SQLite add_media_row) — в рабочем
    # потоке. Проверка — ДО чтения файла: на 404 не буферим аплоад и не пишем
    # на диск. Async нужен лишь ради await file.read().
    def _check_person() -> None:
        with db.get_db() as conn:
            person_or_404(conn, person_id)

    await asyncio.to_thread(_check_person)
    data = await file.read()
    if not data:
        raise ApiError(400, "empty file")
    media_kind = guess_kind(file.filename or "upload", kind)

    def _write() -> dict[str, Any]:
        source_path, url = store_upload(person_id, data, file.filename or "upload")
        with db.get_db() as conn:
            return db.add_media_row(
                conn, person_id, media_kind, title, description, source_path, url
            )

    return await asyncio.to_thread(_write)


@router.post("/api/people/{person_id}/media/link", status_code=201, response_model=Media)
def add_media_link(person_id: str, body: MediaLinkCreate) -> dict[str, Any]:
    src = body.url_or_path.strip()
    if not src:
        raise ApiError(400, "url_or_path is empty")
    is_url = src.startswith("http://") or src.startswith("https://")
    with db.get_db() as conn:
        person_or_404(conn, person_id)
        if is_url:
            media_kind = body.kind or "link"
            source_path, url = None, src  # URL сохраняется как есть
        else:
            local = resolve_local_path(src)
            media_kind = guess_kind(local.name, body.kind)
            source_path, url = copy_local_file(person_id, local)
        row = db.add_media_row(
            conn, person_id, media_kind, body.title, body.description, source_path, url
        )
    return row


@router.delete("/api/media/{media_id}")
def delete_media(media_id: str) -> dict[str, Any]:
    with db.get_db() as conn:
        row = db.delete_media_row(conn, media_id)
    if row is None:
        raise ApiError(404, f"media not found: {media_id}")
    if row.get("source_path"):  # внешний URL — не трогаем
        f = safe_data_file(row["source_path"])
        if f is not None and f.is_file():
            try:
                f.unlink()
            except OSError:
                pass
    return {"ok": True}


@router.patch("/api/media/{media_id}", response_model=Media)
def update_media(media_id: str, body: MediaPatch) -> dict[str, Any]:
    """Частично обновить метаданные медиа (title/description/kind/rotation).

    Файл не меняется (source_path/url неизменны). 404 — строки нет;
    невалидный kind отсекается pydantic-валидацией MediaPatch; rotation —
    градусы, кратные 90 (иначе 422), отрицательные нормализуются в [0, 360).
    """
    rotation = body.rotation
    if rotation is not None:
        if rotation % 90 != 0:
            raise ApiError(422, "rotation must be a multiple of 90")
        rotation = (rotation % 360 + 360) % 360
    with db.get_db() as conn:
        row = db.update_media_row(
            conn, media_id, kind=body.kind, title=body.title,
            description=body.description, rotation=rotation,
        )
    if row is None:
        raise ApiError(404, f"media not found: {media_id}")
    return row


@router.patch("/api/family")
def patch_family(body: FamilyPatch) -> dict[str, str]:
    with db.get_db() as conn:
        db.set_meta(conn, "family_name", body.family_name)
        # Обратная совместимость: имя первого дерева синхронизируется с meta,
        # иначе GET /api/tree (отдаёт имя дерева) разъедется с PATCH /api/family.
        first = db.get_first_tree(conn)
        if first is not None:
            db.rename_tree(conn, first["id"], body.family_name)
    return {"family_name": body.family_name}


# ------------------------------------------------- био-блоки (дельта 15.12.2026)

@router.post("/api/people/{person_id}/blocks", status_code=201, response_model=BioBlock)
def create_bio(person_id: str, body: BioBlockCreate) -> dict[str, Any]:
    """Добавить блок биографии. ord по умолчанию — следующий после максимума."""
    text = body.text.strip()
    if not text:
        raise ApiError(422, "text must be non-empty")
    category = (body.category or "life").strip()
    if not category:
        raise ApiError(422, "category must be non-empty")
    with db.get_db() as conn:
        person_or_404(conn, person_id)
        return db.create_bio_block(conn, person_id, text, category, body.ord)


@router.patch("/api/blocks/{block_id}", response_model=BioBlock)
def patch_bio(block_id: str, body: BioBlockPatch) -> dict[str, Any]:
    fields = body.model_dump(exclude_unset=True)
    if "text" in fields:
        text = (fields["text"] or "").strip()
        if not text:
            raise ApiError(422, "text must be non-empty")
        fields["text"] = text
    if "category" in fields:
        category = (fields["category"] or "").strip()
        if not category:
            raise ApiError(422, "category must be non-empty")
        fields["category"] = category
    with db.get_db() as conn:
        if db.get_bio_block(conn, block_id) is None:
            raise ApiError(404, f"bio block not found: {block_id}")
        return db.update_bio_block(conn, block_id, **fields)


@router.delete("/api/blocks/{block_id}")
def delete_bio(block_id: str) -> dict[str, Any]:
    with db.get_db() as conn:
        if not db.delete_bio_block(conn, block_id):
            raise ApiError(404, f"bio block not found: {block_id}")
    return {"ok": True}


# ------------------------------------------------------------- деревья

@router.get("/api/trees")
def list_trees() -> dict[str, Any]:
    """Список деревьев с числом людей в каждом (для макро-переключателя)."""
    with db.get_db() as conn:
        result = []
        for t in db.list_trees(conn):
            count = conn.execute(
                "SELECT COUNT(*) FROM people WHERE tree_id = ?", (t["id"],)
            ).fetchone()[0]
            result.append({**t, "people_count": count})
        return {"trees": result}


@router.post("/api/trees", status_code=201, response_model=Tree)
def create_tree(body: TreeCreate) -> dict[str, Any]:
    name = body.name.strip()
    if not name:
        raise ApiError(400, "name is empty")
    with db.get_db() as conn:
        return db.create_tree(conn, name)


@router.patch("/api/trees/{tree_id}", response_model=Tree)
def rename_tree(tree_id: str, body: TreePatch) -> dict[str, Any]:
    name = body.name.strip()
    if not name:
        raise ApiError(400, "name is empty")
    with db.get_db() as conn:
        result = db.rename_tree(conn, tree_id, name)
    if result is None:
        raise ApiError(404, f"tree not found: {tree_id}")
    return result


@router.delete("/api/trees/{tree_id}")
def delete_tree(tree_id: str) -> dict[str, Any]:
    """Удаляет дерево и всех его людей (остальные деревья не затрагиваются)."""
    with db.get_db() as conn:
        ok = db.delete_tree(conn, tree_id)
    if not ok:
        raise ApiError(404, f"tree not found: {tree_id}")
    return {"ok": True}


# ------------------------------------------------- UI-настройки интерфейса

@router.get("/api/ui/settings")
def get_ui_settings() -> dict[str, Any]:
    """Полный набор настроек интерфейса (дефолты + сохранённые)."""
    with db.get_db() as conn:
        return ui_settings.get_settings(conn)


@router.patch("/api/ui/settings")
async def patch_ui_settings(request: Request) -> dict[str, Any]:
    """Частичное обновление настроек.

    Тело — объект с любым подмножеством ключей UiSettings. Неизвестный ключ
    → 400, значение вне диапазона → 422 (ValidationError).

    Write вынесен в поток (asyncio.to_thread, 22.12.2026): синхронная SQLite-
    транзакция (BEGIN IMMEDIATE) не блокирует event loop при занятой БД (до
    ~10s) — аналогично MCP-гейту. Async нужен лишь ради await request.body().
    """
    try:
        body = json.loads(await request.body() or b"{}")
    except (ValueError, UnicodeDecodeError):
        raise ApiError(400, "invalid JSON body")
    if not isinstance(body, dict):
        raise ApiError(400, "body must be a JSON object")
    unknown = set(body) - set(UiSettings.model_fields)
    if unknown:
        raise ApiError(400, f"unknown settings keys: {sorted(unknown)}")

    def _write() -> dict[str, Any]:
        with db.get_db() as conn:
            return ui_settings.patch_settings(conn, body)

    try:
        return await asyncio.to_thread(_write)
    except ValidationError as exc:
        raise ApiError(422, _fmt_validation(exc))


@router.get("/media/{path:path}")
def serve_media(path: str):
    """Раздача data/media по относительному пути (mime — по расширению)."""
    if path.startswith("/"):
        path = path.lstrip("/")
    # маршрут /media/{path:path} снимает префикс "media/" — пути в БД
    # хранятся относительно data/ (media/<pid>/<файл>), поэтому доклеиваем
    f = safe_data_file(f"media/{path}")
    if f is None or not f.is_file():
        raise ApiError(404, "media not found")
    return FileResponse(str(f))


# ------------------------------------------------- корень: frontend/статика

class _NoCacheStaticFiles(StaticFiles):
    """Статика с принудительной ревалидацией: Cache-Control: no-cache.

    Без него браузер кешит css/js по своему усмотрению (ETag/Last-Modified
    без явных заголовков) и после правок фронтенда показывает старую версию —
    «белый фон при тёмной теме на сервере». no-cache = каждый запрос
    ревалидируется; если файл не изменился, StaticFiles ответит дешёвым 304.
    """

    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def attach_root(app: FastAPI) -> None:
    """Раздача frontend/ на / (если папки нет — JSON-заглушка).

    Вызывается ПОСЛЕ include_router: API-роуты матчатся раньше mount'а.
    """
    if FRONTEND_DIR.is_dir():
        app.mount(
            "/", _NoCacheStaticFiles(directory=str(FRONTEND_DIR), html=True),
            name="frontend",
        )
        return

    @app.get("/", include_in_schema=False)
    def _api_stub() -> dict[str, str]:
        return {"app": "familytree-api", "status": "ok"}


# ------------------------------------------------------------- errors

def _fmt_validation(exc: "ValidationError") -> str:
    """pydantic ValidationError → «поле: сообщение; …» (формат контракта 422)."""
    parts = []
    for e in exc.errors():
        loc = ".".join(str(x) for x in e.get("loc", ()) if x != "body")
        msg = str(e.get("msg", "invalid value"))
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "validation error"


def register_error_handlers(app: FastAPI) -> None:
    """Все ошибки — JSON {"error": "..."} (404/400/422 и др.)."""

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content={"error": exc.message})

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"error": str(exc.detail)})

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        parts = []
        for e in exc.errors():
            loc = ".".join(str(x) for x in e.get("loc", ()) if x != "body")
            msg = str(e.get("msg", "invalid value"))
            parts.append(f"{loc}: {msg}" if loc else msg)
        return JSONResponse(
            status_code=422, content={"error": "; ".join(parts) or "validation error"}
        )
