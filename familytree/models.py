"""Pydantic-схемы (контракт API, см. docs/API_CONTRACT.md)."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

Gender = Literal["m", "f"]
MediaKind = Literal["photo", "video", "text", "doc", "link"]


class Person(BaseModel):
    id: str
    name: str = ""
    role: str = ""
    years: str = ""
    bio: str = ""
    gender: Optional[Gender] = None
    photo: Optional[str] = None  # относительный путь под data/ ИЛИ полный http(s) URL
    photo_alt: str = ""
    # ФИО (дельта 20.12.2026): источник истины — поля; name — вычисляемая
    # display-строка «Фамилия Имя Отчество (note)» (join_person_name).
    last_name: str = ""
    first_name: str = ""
    middle_name: str = ""
    name_note: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class Media(BaseModel):
    id: str
    person_id: Optional[str] = None
    kind: MediaKind
    title: str = ""
    description: str = ""
    url: str  # готовый: "/media/..." или внешний http(s)
    source_path: Optional[str] = None  # путь под data/, NULL для внешних ссылок
    rotation: int = 0  # ручной поворот в градусах (кратные 90, 0/90/180/270)
    created_at: Optional[str] = None


class PersonWithMedia(Person):
    """Person + поле media (используется в GET /api/tree)."""

    media: list[Media] = []


class PersonCreate(BaseModel):
    """Body POST /api/people.

    ФИО (дельта 20.12.2026): хотя бы одно из (name, last_name, first_name)
    должно быть непустым, иначе 422. Три поля (last_name/first_name/
    middle_name) — источник истины; если переданы они, name пересобирается
    формулой «Фамилия Имя Отчество» на бэкенде. Если передан только legacy-name —
    поля заполняются парсером по name, name сохраняется как есть.

    Необязательные связи: parent_ids (каждый id — родитель нового человека),
    child_ids (новый человек — родитель каждого id), spouse_id (супруг).
    Все указанные id должны существовать, иначе 400 (человек не создаётся).
    tree_id — дерево, в которое попадает новый человек; по умолчанию первое
    (дефолтное) дерево. Связывать людей из разных деревьев нельзя (400).
    """

    name: Optional[str] = None
    role: str = ""
    years: str = ""
    bio: str = ""
    gender: Optional[Gender] = None
    photo: Optional[str] = None
    photo_alt: str = ""
    last_name: Optional[str] = None
    first_name: Optional[str] = None
    middle_name: Optional[str] = None
    name_note: Optional[str] = None
    parent_ids: list[str] = []
    child_ids: list[str] = []
    spouse_id: Optional[str] = None
    tree_id: Optional[str] = None


class PersonPatch(BaseModel):
    """Body PATCH /api/people/{id} — произвольный набор полей.

    ФИО (дельта 20.12.2026): при передаче last_name/first_name/middle_name/
    name_note поля merge'ятся с существующими, name пересобирается на бэкенде;
    при передаче только name — legacy-режим (name как есть, поля из парсера).
    """

    name: Optional[str] = None
    role: Optional[str] = None
    years: Optional[str] = None
    bio: Optional[str] = None
    gender: Optional[Gender] = None
    photo: Optional[str] = None
    photo_alt: Optional[str] = None
    last_name: Optional[str] = None
    first_name: Optional[str] = None
    middle_name: Optional[str] = None
    name_note: Optional[str] = None


class BioBlock(BaseModel):
    """Блок биографии (дельта контракта 15.12.2026): категория + порядок + текст."""

    id: str
    person_id: str
    category: str = "life"
    ord: int = 0
    text: str = ""
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class BioBlockCreate(BaseModel):
    """Body POST /api/people/{id}/bio — category: summary|life|war|stories|documents|questions|legacy."""

    text: str
    category: str = "life"
    ord: Optional[int] = None


class BioBlockPatch(BaseModel):
    """Body PATCH /api/bio/{block_id} — частичное обновление, None-поля не трогаем."""

    text: Optional[str] = None
    category: Optional[str] = None
    ord: Optional[int] = None


class ParentLinkCreate(BaseModel):
    """Body POST /api/people/{child_id}/parents."""

    parent_id: str


class MediaLinkCreate(BaseModel):
    """Body POST /api/people/{id}/media/link.

    url_or_path: локальный путь (файл копируется в data/media)
    либо URL http(s) (сохраняется как есть).
    """

    url_or_path: str
    kind: Optional[MediaKind] = None
    title: str = ""
    description: str = ""


class MediaPatch(BaseModel):
    """Body PATCH /api/media/{media_id} — частичное обновление, None-поля не трогаем."""

    kind: Optional[MediaKind] = None
    title: Optional[str] = None
    description: Optional[str] = None
    rotation: Optional[int] = None  # градусы, кратные 90; отрицательные нормализуются


class FamilyPatch(BaseModel):
    family_name: str


class UiSettings(BaseModel):
    """Настройки интерфейса «Родового».

    model_config: extra="forbid" — неизвестные ключи отклоняются (400).
    Диапазоны подобраны под возможности фронтенда (layout.js / style.css):
    кружок 80–200 px, шрифт подписи 12–20 px, прозрачность текстуры 0–1.

    mcp_enabled — бэкенд-поведение (динамический гейт /mcp), фронтом не
    применяется; font_family — фронтенд-ключ (семейство шрифта).
    """

    model_config = {"extra": "forbid"}

    theme: Literal["dark", "light"] = "dark"
    circle_size: int = Field(default=124, ge=80, le=200)  # диаметр кружка, px
    font_size: int = Field(default=14, ge=12, le=20)  # базовый шрифт подписей, px
    texture_opacity: float = Field(default=1.0, ge=0.0, le=1.0)
    mcp_enabled: bool = False  # гейт /mcp: False → 403 на все запросы; дефолт выключен (включается явно)
    font_family: Literal["sans", "serif", "round"] = "sans"


class ParentChildLink(BaseModel):
    parent_id: str
    child_id: str


FamilyEndReasonValue = Literal["", "divorce", "death", "other"]


class FamilyPair(BaseModel):
    """Семья (брачный союз) — ОТДЕЛЬНЫЙ объект с периодом брака.

    Семантика причин окончания: end_reason='divorce' → end_date = дата
    развода; 'death' → end_date = дата смерти одного из супругов; 'other' →
    произвольная причина; '' → период открыт (даты — строки как есть).

    marriage_order_a/marriage_order_b — ПЕРСОННЫЕ порядковые номера брака
    (целое >= 1; None — неизвестен): номер для person_a и person_b задаются
    РАЗДЕЛЬНО — у супругов он может различаться (требование владельца
    26.12.2026: для одного 1-й брак, для другого 3-й).
    """

    id: str
    a: str
    b: str
    marriage_date: str = ""
    end_date: str = ""
    end_reason: FamilyEndReasonValue = ""
    note: str = ""
    marriage_order_a: Optional[int] = None  # номер брака для person_a; None — неизвестен
    marriage_order_b: Optional[int] = None  # номер брака для person_b; None — неизвестен


class FamilyCreate(BaseModel):
    """Body POST /api/people/{person_id}/families — создать семью с периодом."""

    person_b: str
    marriage_date: str = ""
    end_date: str = ""
    end_reason: FamilyEndReasonValue = ""
    note: str = ""
    marriage_order_a: Optional[int] = None  # персонный номер для person_a; None — не задан (NULL)
    marriage_order_b: Optional[int] = None  # персонный номер для person_b; None — не задан (NULL)


class FamilyUpdate(BaseModel):
    """Body PATCH /api/families/{family_id} — частичное обновление;
    None-поля не трогаем."""

    marriage_date: Optional[str] = None
    end_date: Optional[str] = None
    end_reason: Optional[FamilyEndReasonValue] = None
    note: Optional[str] = None
    marriage_order_a: Optional[int] = None  # None — не трогаем (семантика PATCH)
    marriage_order_b: Optional[int] = None  # None — не трогаем (семантика PATCH)


class Tree(BaseModel):
    """Дерево (макро-уровень): одна БД → много деревьев."""

    id: str
    name: str = ""
    created_at: Optional[str] = None


class TreeCreate(BaseModel):
    """Body POST /api/trees."""

    name: str


class TreeNotes(BaseModel):
    """Заметки дерева (GET /api/trees/{id}/notes) — фича «Заметки», 25.12.2026.

    Per-tree текст живёт в колонке trees.notes (миграция _migrate_tree_notes):
    у каждого дерева свои заметки.
    """

    notes: str = ""


class TreeNotesUpdate(BaseModel):
    """Body PUT /api/trees/{id}/notes — полная замена текста заметок.

    notes обязателен (str; '' — легальное состояние «заметок нет»).
    """

    notes: str


class TreePatch(BaseModel):
    """Body PATCH /api/trees/{id} — переименование дерева."""

    name: str


class TreeStats(BaseModel):
    people_count: int
    generations: int


class TreeResponse(BaseModel):
    family_name: str
    # Дерево, которое отдаёт ответ (для фронтового макро-переключателя).
    tree_id: Optional[str] = None
    people: list[PersonWithMedia]
    # Люди без единого ребра (ни parent_child, ни families): вне визуального
    # дерева (решение 12.12), но нужны фронту в кандидатах «Мать»/«Отец»
    # (запрос 13.12). Как и people, несут media-обёртку: изолированный человек
    # может иметь медиа (фикс 15.12 — иначе media isolated не доезжают до UI).
    isolated: list[PersonWithMedia] = []
    parent_child: list[ParentChildLink]
    families: list[FamilyPair]
    stats: TreeStats
