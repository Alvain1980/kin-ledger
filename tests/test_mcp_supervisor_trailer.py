"""Юнит-тесты пост-рид трейлера мутационных MCP-тулов supervisor'а.

Дельта 26.12.2026 (директива владельца «в методы MCP добавить в конец
чтение БД и обновление интерфейса»): в КОНЕЦ каждого успешного мутационного
ответа supervisor'а добавляется post-read изменённой сущности + текущий
revision (get_revision — счётчик сдвинулся → UI обновится поллингом ≤5с).

Тестируются:
  - build_trailer — чистая сборка трейлера (формат блока, все ветки ошибок);
  - post_read_plan — чистый маппинг «тул → read-тул» по КАЖДОМУ тулу;
  - _proxy_result — явный признак успеха (isError / JSON {"error": …} /
    транспорт) без сравнений строк;
  - _mutate — обёртка: успех → text + '\\n\\n' + трейлер; ошибка → ответ
    как есть, пост-рид и revision НЕ вызываются.

Сеть не поднимается: async-хелперы замоканы (monkeypatch). Импорт
familytree_mcp.mcp_supervisor допустим — mcp[cli] запинен в requirements.txt
и есть в test-окружении (паттерн tests/test_env_aliases.py).
"""

from __future__ import annotations

import asyncio
import json

import pytest

import familytree_mcp.mcp_supervisor as supervisor

# Все 18 мутационных тулов, обёрнутых трейлером (сигнатуры — в файле).
MUTATION_TOOLS = (
    "add_person", "update_person", "delete_person",
    "add_family", "update_family", "remove_family",
    "add_relationship", "remove_relationship",
    "attach_media", "delete_media", "update_media",
    "set_avatar", "set_family_name", "set_tree_notes",
    "add_bio_block", "update_bio_block", "delete_bio_block",
    "update_ui_settings",
)
FAMILY_TOOLS = ("add_family", "update_family", "remove_family", "set_family_name")
# Тулы с пост-ридом ПО АРГУМЕНТУ (не по ответу мутации): tool → ключ arguments.
# add_person/update_person — id из ответа; add/remove_relationship — типо-зависимо
# (parent_child → b_id, spouse → a_id); семейные тулы — пост-рида нет.
PERSON_TOOLS_BY_ID = {
    "delete_person": "id",
    "set_avatar": "person_id",
    "attach_media": "person_id",
    "delete_media": "person_id",
}

CARD = json.dumps({"person": {"id": "p1", "name": "Иван"}}, ensure_ascii=False)
ADD_PERSON_OK = json.dumps(
    {"person": {"id": "new-pid", "name": "Пётр"}, "links": []}, ensure_ascii=False
)
MEDIA_OK = json.dumps(
    {"media": {"id": "m1", "person_id": "p9", "kind": "photo"}}, ensure_ascii=False
)
# Ответ update_person по точному СТАРОМУ имени: канонический UUID (ревью
# 26.12.2026 — пост-рид использует его, а не исходный аргумент).
UPDATED_UUID = "11111111-2222-3333-4444-555555555555"
UPDATE_PERSON_OK = json.dumps(
    {"person": {"id": UPDATED_UUID, "name": "Новое Имя"}}, ensure_ascii=False
)
# Ответ update_bio_block: строка bio_blocks содержит person_id (NOT NULL) —
# пост-рид берёт его из ответа (в arguments только block_id).
UPDATE_BIO_OK = json.dumps(
    {"block": {"id": "b1", "person_id": "p5", "category": "life"}}, ensure_ascii=False
)


# --------------------------------------------------------------------------
# build_trailer: формат и ветки ошибок
# --------------------------------------------------------------------------


def test_trailer_format_happy_path():
    """Успех: заголовок с revision + текст пост-рида как есть."""
    trailer = supervisor.build_trailer("update_person", {"id": "p1"}, CARD, 7)
    assert trailer == f"--- post-read (revision 7) ---\n{CARD}"


def test_trailer_post_read_failed_mark():
    """Пост-рид упал (транспорт) → «post-read недоступен: <err>»."""
    trailer = supervisor.build_trailer(
        "update_person", {"id": "p1"}, None, 7,
        post_read_error="Бэкенд не отвечает на http://127.0.0.1:8770/mcp",
    )
    assert trailer == (
        "--- post-read (revision 7) ---\n"
        "post-read недоступен: Бэкенд не отвечает на http://127.0.0.1:8770/mcp"
    )


def test_trailer_revision_failed_mark():
    """Revision упал → заголовок «revision недоступен» + пометка в теле."""
    trailer = supervisor.build_trailer(
        "update_person", {"id": "p1"}, CARD, None, revision_error="timeout",
    )
    assert trailer == (
        "--- post-read (revision недоступен) ---\n"
        f"{CARD}\n"
        "revision недоступен: timeout"
    )


def test_trailer_both_failed_block():
    """Оба упали → блок с обеими пометками."""
    trailer = supervisor.build_trailer(
        "update_person", {"id": "p1"}, None, None,
        post_read_error="err1", revision_error="err2",
    )
    assert trailer == (
        "--- post-read (revision недоступен) ---\n"
        "post-read недоступен: err1\n"
        "revision недоступен: err2"
    )


@pytest.mark.parametrize("tool", FAMILY_TOOLS)
def test_trailer_family_tools_no_read_mark(tool):
    """Семейные тулы: read-тула семьи нет — пометка КАК ЕСТЬ + revision."""
    trailer = supervisor.build_trailer(tool, {}, None, 3)
    assert trailer == (
        "--- post-read (revision 3) ---\n"
        "post-read семьи: read-тула нет "
        "(список семей — tree_overview/get_tree_structure)"
    )


def test_trailer_add_person_no_id_mark_derived_from_plan():
    """add_person без id в ответе: причина выводится из плана (post_read_error
    и no_read_mark не переданы) — «post-read недоступен: id не извлечён»."""
    trailer = supervisor.build_trailer("add_person", {"name": "Пётр"}, None, 5)
    assert trailer == (
        "--- post-read (revision 5) ---\n"
        "post-read недоступен: id не извлечён"
    )


def test_trailer_delete_person_absence_confirms_deletion():
    """delete_person: пост-ридом считается ОТВЕТ get_person — отсутствие
    персоны (JSON {"error": "person not found: …"}) = подтверждение удаления;
    печатается КАК ЕСТЬ, без «недоступен»."""
    card_err = json.dumps(
        {"error": "person not found: gone-pid"}, ensure_ascii=False
    )
    trailer = supervisor.build_trailer("delete_person", {"id": "gone-pid"}, card_err, 9)
    assert trailer == f"--- post-read (revision 9) ---\n{card_err}"


def test_trailer_unknown_tool_defensive():
    """Защитная ветка: тул без маппинга и без переданных пометок."""
    trailer = supervisor.build_trailer("no_such_tool", {}, None, 1)
    assert trailer == (
        "--- post-read (revision 1) ---\n"
        "post-read недоступен: нет маппинга для no_such_tool"
    )


# --------------------------------------------------------------------------
# post_read_plan: маппинг по каждому тулу
# --------------------------------------------------------------------------


def test_plan_all_mutation_tools_covered():
    """Все 14 мутационных тулов имеют маппинг ИЛИ явную пометку (не падают)."""
    for tool in MUTATION_TOOLS:
        plan = supervisor.post_read_plan(tool, {}, ADD_PERSON_OK)
        assert len(plan) == 2
        read_tool, info = plan
        if read_tool is None:
            assert isinstance(info, str) and info


@pytest.mark.parametrize("tool,arg_key", sorted(PERSON_TOOLS_BY_ID.items()))
def test_plan_person_tools_get_person(tool, arg_key):
    """delete_person → get_person(id); set_avatar/attach/delete_media →
    get_person(person_id)."""
    read_tool, read_args = supervisor.post_read_plan(
        tool, {arg_key: "ref-42"}, ADD_PERSON_OK
    )
    assert read_tool == "get_person"
    assert read_args == {"id_or_name": "ref-42"}


@pytest.mark.parametrize("tool", ["add_relationship", "remove_relationship"])
@pytest.mark.parametrize("rel_type,expected", [
    ("parent_child", "b-ref"),  # РЕБЁНОК (бэкенд: a=родитель, b=ребёнок)
    ("spouse", "a-ref"),        # семейный алиас — a_id
])
def test_plan_relationship_type_dependent(tool, rel_type, expected):
    """Типо-зависимый маппинг (ревью 26.12.2026): parent_child → b_id,
    spouse → a_id."""
    read_tool, read_args = supervisor.post_read_plan(
        tool, {"a_id": "a-ref", "b_id": "b-ref", "type": rel_type}
    )
    assert read_tool == "get_person"
    assert read_args == {"id_or_name": expected}


def test_plan_relationship_default_without_type():
    """Защитная ветка: type не передан → a_id."""
    assert supervisor.post_read_plan(
        "add_relationship", {"a_id": "a-ref", "b_id": "b-ref"}
    ) == ("get_person", {"id_or_name": "a-ref"})


def test_plan_update_person_id_from_response():
    """update_person: пост-рид по UUID из ответа мутации — после
    переименования пост-рид по СТАРОМУ имени искал бы старое имя и не нашёл бы
    человека (ревью 26.12.2026)."""
    assert supervisor.post_read_plan(
        "update_person", {"id": "Старое Имя", "name": "Новое Имя"}, UPDATE_PERSON_OK
    ) == ("get_person", {"id_or_name": UPDATED_UUID})


def test_plan_update_person_without_id_in_response():
    """update_person: id не извлечён → честная пометка (как у add_person)."""
    assert supervisor.post_read_plan(
        "update_person", {"id": "X"}, '{"ok": true}'
    ) == (None, "post-read недоступен: id не извлечён")


def test_plan_add_bio_block():
    """add_bio_block → get_person(id_or_name из arguments): блок живёт внутри
    персоны, карточка подтвердит."""
    assert supervisor.post_read_plan(
        "add_bio_block", {"id_or_name": "ref-42", "category": "life", "text": "x"}
    ) == ("get_person", {"id_or_name": "ref-42"})


def test_plan_add_bio_block_missing_ref():
    """Защитная ветка: ссылка на персону не передана."""
    assert supervisor.post_read_plan("add_bio_block", {}) == (
        None, "post-read недоступен: id_or_name не передан (add_bio_block)"
    )


def test_plan_bio_blocks_person_id_from_response():
    """update_bio_block: person_id в arguments НЕТ (только block_id) — из
    ответа мутации ({"block": {"person_id": …}})."""
    assert supervisor.post_read_plan(
        "update_bio_block", {"block_id": "b1", "text": "y"}, UPDATE_BIO_OK
    ) == ("get_person", {"id_or_name": "p5"})


def test_plan_bio_blocks_person_id_not_extracted():
    """person_id не извлечён → честная пометка (обе ветки: «извлёк» и «не
    извлёк»). delete_bio_block: ответ бэкенда лишь {"ok", "deleted_id"} →
    фактически всегда пометка (сверено с familytree/mcp_server.py)."""
    assert supervisor.post_read_plan(
        "update_bio_block", {"block_id": "b1"}, '{"block": {"id": "b1"}}'
    ) == (None, "post-read недоступен: person_id не извлечён")
    assert supervisor.post_read_plan(
        "delete_bio_block", {"block_id": "b1"}, '{"ok": true, "deleted_id": "b1"}'
    ) == (None, "post-read недоступен: person_id не извлечён")


def test_plan_update_ui_settings_no_read_mark():
    """update_ui_settings: пост-рид не нужен (ответ уже содержит полный набор
    настроек) — пометка _UI_SETTINGS_NO_READ_MARK + revision."""
    assert supervisor.post_read_plan(
        "update_ui_settings", {"patch_json": "{}"}
    ) == (None, supervisor._UI_SETTINGS_NO_READ_MARK)


def test_plan_set_tree_notes():
    """set_tree_notes → get_tree_notes с тем же tree_id (пустой — первое дерево)."""
    assert supervisor.post_read_plan(
        "set_tree_notes", {"notes": "x", "tree_id": ""}
    ) == ("get_tree_notes", {"tree_id": ""})
    assert supervisor.post_read_plan(
        "set_tree_notes", {"notes": "x", "tree_id": "t7"}
    ) == ("get_tree_notes", {"tree_id": "t7"})


def test_plan_add_person_id_from_mutation_response():
    """add_person: id созданного человека — из ответа мутации
    ({"person": {"id": …}}), в arguments его нет."""
    assert supervisor.post_read_plan(
        "add_person", {"name": "Пётр"}, ADD_PERSON_OK
    ) == ("get_person", {"id_or_name": "new-pid"})


def test_plan_add_person_without_id():
    """add_person: id в ответе нет (ошибка/мусор) → пометка «id не извлечён»."""
    assert supervisor.post_read_plan(
        "add_person", {"name": "Пётр"}, json.dumps({"error": "bad tree"})
    ) == (None, "post-read недоступен: id не извлечён")
    assert supervisor.post_read_plan("add_person", {"name": "Пётр"}, "not json") == (
        None, "post-read недоступен: id не извлечён"
    )


def test_plan_update_media_person_id_from_mutation_response():
    """update_media: в arguments person_id нет; берём из ответа мутации
    ({"media": {"person_id": …}} — media-строка содержит person_id)."""
    assert supervisor.post_read_plan(
        "update_media", {"media_id": "m1", "title": "x"}, MEDIA_OK
    ) == ("get_person", {"id_or_name": "p9"})


def test_plan_update_media_without_person_id():
    """update_media: person_id из ответа не извлечён → пометка."""
    read_tool, info = supervisor.post_read_plan(
        "update_media", {"media_id": "m1"}, json.dumps({"media": {"id": "m1"}})
    )
    assert read_tool is None
    assert "person_id не извлечён" in info


@pytest.mark.parametrize("tool", FAMILY_TOOLS)
def test_plan_family_tools_no_read_tool(tool):
    """Семейные тулы: read-тула семьи нет → (None, пометка-как-есть)."""
    assert supervisor.post_read_plan(tool, {}) == (None, supervisor._FAMILY_NO_READ_MARK)


def test_plan_unknown_tool():
    """Прочие тулы: защитная пометка «нет маппинга»."""
    assert supervisor.post_read_plan("get_person", {}) == (
        None, "post-read недоступен: нет маппинга для get_person"
    )


def test_plan_missing_argument_defensive():
    """Защитная ветка: аргумент маппинга не передан."""
    assert supervisor.post_read_plan("delete_person", {}) == (
        None, "post-read недоступен: id не передан (delete_person)"
    )
    read_tool, info = supervisor.post_read_plan("set_avatar", {})
    assert read_tool is None
    assert "person_id не передан" in info


# --------------------------------------------------------------------------
# _backend_json_error: структурный признак ошибки (не сравнение строк)
# --------------------------------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ('{"error": "person not found"}', True),
    ('{"error": "tree_id is required; 2 trees exist: [a, b]"}', True),
    ('{"ok": true, "deleted_id": "x"}', False),
    ('{"person": {"id": "x"}}', False),
    ('{"family_name": "Ивановы"}', False),
    ('{"tree_id": "t", "notes": ""}', False),
    ('not json at all', False),
    ('', False),
    ('[1, 2, 3]', False),
    ('"plain string"', False),
])
def test_backend_json_error(text, expected):
    assert supervisor._backend_json_error(text) is expected


# --------------------------------------------------------------------------
# _proxy_result: явный признак успеха (isError / JSON-error / транспорт)
# --------------------------------------------------------------------------


def test_proxy_result_success_plain():
    """Обычный успешный ответ → (True, текст как есть)."""
    async def fake_call(tool, args):
        return True, CARD

    async def run():
        return await supervisor._proxy_result("add_person", {})

    original_busy = supervisor._port_busy
    original_call = supervisor._call_backend_result
    supervisor._port_busy = lambda: True
    supervisor._call_backend_result = fake_call
    try:
        ok, text = asyncio.run(run())
    finally:
        supervisor._port_busy = original_busy
        supervisor._call_backend_result = original_call
    assert ok is True
    assert text == CARD


def test_proxy_result_json_error_response():
    """Бэкенд вернул {"error": …} обычным ответом (isError=False) →
    success=False, текст КАК ЕСТЬ: мутационная обёртка вернёт ответ ошибки
    без трейлера (пост-рид и revision не вызываются)."""
    async def fake_call(tool, args):
        return True, '{"error": "person not found: x"}'

    async def run():
        return await supervisor._proxy_result("update_person", {"id": "x"})

    original_busy = supervisor._port_busy
    original_call = supervisor._call_backend_result
    supervisor._port_busy = lambda: True
    supervisor._call_backend_result = fake_call
    try:
        ok, text = asyncio.run(run())
    finally:
        supervisor._port_busy = original_busy
        supervisor._call_backend_result = original_call
    assert ok is False
    assert text == '{"error": "person not found: x"}'


def test_proxy_result_iserror():
    """isError=True → success=False, текст в прежнем формате «Ошибка бэкенда: …»."""
    async def fake_call(tool, args):
        return False, "boom"

    async def run():
        return await supervisor._proxy_result("add_person", {})

    original_busy = supervisor._port_busy
    original_call = supervisor._call_backend_result
    supervisor._port_busy = lambda: True
    supervisor._call_backend_result = fake_call
    try:
        ok, text = asyncio.run(run())
    finally:
        supervisor._port_busy = original_busy
        supervisor._call_backend_result = original_call
    assert ok is False
    assert text == "Ошибка бэкенда: boom"


def test_proxy_result_backend_not_started():
    """Порт свободен → success=False + подсказка backend_start."""
    async def run():
        return await supervisor._proxy_result("add_person", {})

    original_busy = supervisor._port_busy
    supervisor._port_busy = lambda: False
    try:
        ok, text = asyncio.run(run())
    finally:
        supervisor._port_busy = original_busy
    assert ok is False
    assert "Бэкенд не запущен" in text
    assert "backend_start()" in text


def test_proxy_result_transport_error():
    """Транспортное исключение → success=False + строка-подсказка."""
    async def fake_call(tool, args):
        raise ConnectionError("refused")

    async def run():
        return await supervisor._proxy_result("add_person", {})

    original_busy = supervisor._port_busy
    original_call = supervisor._call_backend_result
    supervisor._port_busy = lambda: True
    supervisor._call_backend_result = fake_call
    try:
        ok, text = asyncio.run(run())
    finally:
        supervisor._port_busy = original_busy
        supervisor._call_backend_result = original_call
    assert ok is False
    assert "Бэкенд не отвечает" in text


def test_proxy_read_tools_text_unchanged():
    """_proxy (read-тулы) возвращает текст как раньше — success отбрасывается."""
    async def fake_call(tool, args):
        return False, "boom"  # isError → прежний формат

    async def run():
        return await supervisor._proxy("get_person", {"id_or_name": "x"})

    original_busy = supervisor._port_busy
    original_call = supervisor._call_backend_result
    supervisor._port_busy = lambda: True
    supervisor._call_backend_result = fake_call
    try:
        text = asyncio.run(run())
    finally:
        supervisor._port_busy = original_busy
        supervisor._call_backend_result = original_call
    assert text == "Ошибка бэкенда: boom"


# --------------------------------------------------------------------------
# _fetch_revision: отдельный вызов get_revision + парсинг {"revision": N}
# --------------------------------------------------------------------------


def test_fetch_revision_ok_and_uses_get_revision():
    """revision — ОТДЕЛЬНЫМ вызовом get_revision (не из ответа мутации)."""
    seen: dict = {}

    async def fake_fetch(tool, args):
        seen["tool"], seen["args"] = tool, args
        return '{"revision": 13}', None

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        rev, err = asyncio.run(supervisor._fetch_revision())
    finally:
        supervisor._post_read_fetch = original_fetch
    assert rev == 13
    assert err is None
    assert seen == {"tool": "get_revision", "args": {}}


def test_fetch_revision_garbage():
    """Ответ get_revision не JSON / без revision → (None, пометка)."""
    async def fake_fetch(tool, args):
        return "not json", None

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        rev, err = asyncio.run(supervisor._fetch_revision())
    finally:
        supervisor._post_read_fetch = original_fetch
    assert rev is None
    assert err is not None and "не JSON" in err


def test_fetch_revision_transport_error():
    """Транспортная ошибка → (None, та же строка-пометка)."""
    async def fake_fetch(tool, args):
        return None, "Бэкенд не запущен (http://127.0.0.1:8770)"

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        rev, err = asyncio.run(supervisor._fetch_revision())
    finally:
        supervisor._post_read_fetch = original_fetch
    assert rev is None
    assert err == "Бэкенд не запущен (http://127.0.0.1:8770)"


def test_fetch_revision_missing_key():
    """JSON без ключа revision → (None, пометка)."""
    async def fake_fetch(tool, args):
        return '{"foo": 1}', None

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        rev, err = asyncio.run(supervisor._fetch_revision())
    finally:
        supervisor._post_read_fetch = original_fetch
    assert rev is None
    assert err is not None and "revision не извлечён" in err


def test_fetch_revision_non_int():
    """revision не целый (строка) → (None, пометка)."""
    async def fake_fetch(tool, args):
        return '{"revision": "12"}', None

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        rev, err = asyncio.run(supervisor._fetch_revision())
    finally:
        supervisor._post_read_fetch = original_fetch
    assert rev is None
    assert err is not None and "revision не извлечён" in err


def test_fetch_revision_bool_rejected():
    """bool НЕ считается revision: isinstance(True, int) — True в Python,
    поэтому парсинг отбраковывает bool явно (иначе true утёк бы как 1)."""
    async def fake_fetch(tool, args):
        return '{"revision": true}', None

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        rev, err = asyncio.run(supervisor._fetch_revision())
    finally:
        supervisor._post_read_fetch = original_fetch
    assert rev is None
    assert err is not None and "revision не извлечён" in err


# --------------------------------------------------------------------------
# _post_read: пост-рид по маппингу (без сети — fetch замокан)
# --------------------------------------------------------------------------


def test_post_read_family_tools_make_no_call():
    """Семейные тулы: пост-рид НЕ вызывается — пометка из плана."""
    async def fail_fetch(tool, args):
        raise AssertionError(f"пост-рид не должен вызываться для {tool}")

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fail_fetch
    try:
        result = asyncio.run(supervisor._post_read("add_family", {"a_id": "x"}, "{}"))
    finally:
        supervisor._post_read_fetch = original_fetch
    text, err, mark = result
    assert text is None and err is None
    assert mark == supervisor._FAMILY_NO_READ_MARK


def test_post_read_transport_error():
    """Транспортная ошибка пост-рида → (None, err, None): build_trailer
    оформит «post-read недоступен: <err>»."""
    async def fake_fetch(tool, args):
        return None, "Бэкенд не отвечает на /mcp"

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        result = asyncio.run(supervisor._post_read("update_person", {"id": "p1"}, CARD))
    finally:
        supervisor._post_read_fetch = original_fetch
    text, err, mark = result
    assert text is None and mark is None
    assert err == "Бэкенд не отвечает на /mcp"


def test_post_read_success_returns_text():
    """Успешный пост-рид → текст как есть (включая JSON {"error": …})."""
    card_err = '{"error": "person not found: gone"}'

    async def fake_fetch(tool, args):
        return card_err, None

    original_fetch = supervisor._post_read_fetch
    supervisor._post_read_fetch = fake_fetch
    try:
        result = asyncio.run(supervisor._post_read("delete_person", {"id": "gone"}, CARD))
    finally:
        supervisor._post_read_fetch = original_fetch
    text, err, mark = result
    assert text == card_err and err is None and mark is None


def test_update_person_rename_post_read_uses_uuid(monkeypatch):
    """Мутация вызвана СТАРЫМ exact name → пост-рид использует UUID из ответа
    мутации (пост-рид по исходному аргументу искал бы СТАРОЕ имя и не нашёл бы
    переименованного человека — ревью 26.12.2026)."""
    post_reads: list[tuple[str, dict]] = []

    async def fake_proxy_result(tool, args):
        return True, UPDATE_PERSON_OK

    async def fake_call_backend(tool, args):
        post_reads.append((tool, dict(args)))
        return json.dumps(
            {"person": {"id": UPDATED_UUID, "name": "Новое Имя"}}, ensure_ascii=False
        )

    async def fake_revision():
        return 7, None

    monkeypatch.setattr(supervisor, "_port_busy", lambda: True)
    monkeypatch.setattr(supervisor, "_proxy_result", fake_proxy_result)
    monkeypatch.setattr(supervisor, "_call_backend", fake_call_backend)
    monkeypatch.setattr(supervisor, "_fetch_revision", fake_revision)
    out = asyncio.run(
        supervisor._mutate("update_person", {"id": "Старое Имя", "name": "Новое Имя"})
    )
    assert post_reads == [("get_person", {"id_or_name": UPDATED_UUID})]
    assert out.startswith(
        UPDATE_PERSON_OK + "\n\n--- post-read (revision 7) ---\n"
    )


def test_update_person_id_not_extracted_no_call(monkeypatch):
    """update_person: в ответе нет person.id → пометка «id не извлечён»;
    пост-рид НЕ вызывается."""
    async def fail_fetch(tool, args):
        raise AssertionError(f"пост-рид не должен вызываться: {tool}")

    monkeypatch.setattr(supervisor, "_post_read_fetch", fail_fetch)
    text, err, mark = asyncio.run(
        supervisor._post_read("update_person", {"id": "X"}, '{"ok": true}')
    )
    assert text is None and err is None
    assert mark == "post-read недоступен: id не извлечён"


# --------------------------------------------------------------------------
# _mutate: обёртка мутационного тула (успех → трейлер; ошибка → как есть)
# --------------------------------------------------------------------------


def _patch_mutate(monkeypatch, *, success, text, post_read=None, revision=None):
    """Заменить async-хелперы _mutate на фикстуры; вернуть счётчики вызовов."""
    calls: dict[str, int] = {"proxy_result": 0, "post_read": 0, "revision": 0}

    async def fake_proxy_result(tool, args):
        calls["proxy_result"] += 1
        return success, text

    async def fake_post_read(tool, arguments, mutation_text):
        calls["post_read"] += 1
        if post_read is None:
            return None, None, None
        return post_read

    async def fake_revision():
        calls["revision"] += 1
        if revision is None:
            return None, "revision-недоступен"
        return revision, None

    monkeypatch.setattr(supervisor, "_proxy_result", fake_proxy_result)
    monkeypatch.setattr(supervisor, "_post_read", fake_post_read)
    monkeypatch.setattr(supervisor, "_fetch_revision", fake_revision)
    return calls


def test_mutate_success_appends_trailer(monkeypatch):
    """Успех → ответ мутации + '\\n\\n' + трейлер (формат мутации не меняется)."""
    calls = _patch_mutate(
        monkeypatch, success=True, text=CARD, post_read=("UPDATED-CARD", None, None),
        revision=42,
    )
    out = asyncio.run(supervisor._mutate("update_person", {"id": "p1"}))
    assert out == f"{CARD}\n\n--- post-read (revision 42) ---\nUPDATED-CARD"
    assert calls == {"proxy_result": 1, "post_read": 1, "revision": 1}


def test_mutate_success_family_tool_trailer(monkeypatch):
    """Семейный тул: трейлер с пометкой «read-тула семьи нет» + revision."""
    family_resp = '{"family": {"id": "f1"}}'
    _patch_mutate(monkeypatch, success=True, text=family_resp, revision=8)
    out = asyncio.run(supervisor._mutate("add_family", {"a_id": "x", "b_id": "y"}))
    assert out == (
        f"{family_resp}\n\n"
        "--- post-read (revision 8) ---\n"
        "post-read семьи: read-тула нет "
        "(список семей — tree_overview/get_tree_structure)"
    )


def test_mutate_failure_returns_response_as_is(monkeypatch):
    """Ошибка (isError/JSON-error/транспорт) → ответ как есть, БЕЗ трейлера;
    пост-рид и revision НЕ вызываются."""
    calls = _patch_mutate(
        monkeypatch, success=False, text='{"error": "person not found: x"}'
    )
    out = asyncio.run(supervisor._mutate("update_person", {"id": "x"}))
    assert out == '{"error": "person not found: x"}'
    assert calls == {"proxy_result": 1, "post_read": 0, "revision": 0}


def test_mutate_post_read_failure_still_shows_revision(monkeypatch):
    """Пост-рид упал, revision получен → трейлер с «post-read недоступен» и N."""
    _patch_mutate(
        monkeypatch, success=True, text=CARD,
        post_read=(None, "Бэкенд не отвечает на /mcp", None), revision=5,
    )
    out = asyncio.run(supervisor._mutate("update_person", {"id": "p1"}))
    assert out == (
        f"{CARD}\n\n"
        "--- post-read (revision 5) ---\n"
        "post-read недоступен: Бэкенд не отвечает на /mcp"
    )


def test_mutate_revision_failure_mark(monkeypatch):
    """Revision упал → пометка «revision недоступен: …» в трейлере."""
    _patch_mutate(
        monkeypatch, success=True, text=CARD, post_read=("UPDATED", None, None),
        revision=None,
    )
    out = asyncio.run(supervisor._mutate("update_person", {"id": "p1"}))
    assert out == (
        f"{CARD}\n\n"
        "--- post-read (revision недоступен) ---\n"
        "UPDATED\n"
        "revision недоступен: revision-недоступен"
    )


def test_mutate_all_mutation_tools_use_trailer(monkeypatch):
    """Сквозная проверка маппинга через _mutate: каждый из 18 мутационных
    тулов приклеивает трейлер и вызывает пост-рид С ВЕРНЫМ read-тулом и
    аргументами (или не вызывает его вовсе — семейные тулы, блоки без
    person_id, настройки интерфейса)."""
    fetch_calls: list[tuple[str, dict]] = []

    async def fake_fetch(tool, args):
        fetch_calls.append((tool, dict(args)))
        return json.dumps({"ok": True, "read": tool}, ensure_ascii=False), None

    async def fake_revision():
        return 99, None

    monkeypatch.setattr(supervisor, "_post_read_fetch", fake_fetch)
    monkeypatch.setattr(supervisor, "_fetch_revision", fake_revision)

    args_by_tool = {
        "add_person": {"name": "П"},
        "update_person": {"id": "p1"},
        "delete_person": {"id": "p1"},
        "add_family": {"a_id": "a", "b_id": "b"},
        "update_family": {"family_id": "f"},
        "remove_family": {"family_id": "f"},
        "add_relationship": {"a_id": "a", "b_id": "b", "type": "parent_child"},
        "remove_relationship": {"a_id": "a", "b_id": "b", "type": "spouse"},
        "attach_media": {"person_id": "p1", "source": "http://x/y.png"},
        "delete_media": {"person_id": "p1", "media_id": "m1"},
        "update_media": {"media_id": "m1", "title": "t"},
        "set_avatar": {"person_id": "p1", "source": "http://x/y.png"},
        "set_family_name": {"name": "Ивановы"},
        "set_tree_notes": {"notes": "z", "tree_id": ""},
        "add_bio_block": {"id_or_name": "p1", "category": "life", "text": "x"},
        "update_bio_block": {"block_id": "b1", "text": "y"},
        "delete_bio_block": {"block_id": "b1"},
        "update_ui_settings": {"patch_json": '{"theme": "light"}'},
    }
    # Ожидаемый пост-рид: (read_tool, read_args). У add_person/update_person/
    # update_media/update_bio_block id берётся из ответа мутации; у связей —
    # типо-зависимо (b_id/a_id); delete_bio_block/update_ui_settings —
    # пост-рида нет (пометка в трейлере).
    expected_read = {
        "add_person": ("get_person", {"id_or_name": "new-pid"}),
        "update_person": ("get_person", {"id_or_name": UPDATED_UUID}),
        "delete_person": ("get_person", {"id_or_name": "p1"}),
        # Типо-зависимый маппинг: parent_child → b_id (ребёнок), spouse → a_id.
        "add_relationship": ("get_person", {"id_or_name": "b"}),
        "remove_relationship": ("get_person", {"id_or_name": "a"}),
        "attach_media": ("get_person", {"id_or_name": "p1"}),
        "delete_media": ("get_person", {"id_or_name": "p1"}),
        "update_media": ("get_person", {"id_or_name": "p9"}),
        "set_avatar": ("get_person", {"id_or_name": "p1"}),
        "set_tree_notes": ("get_tree_notes", {"tree_id": ""}),
        "add_bio_block": ("get_person", {"id_or_name": "p1"}),
        "update_bio_block": ("get_person", {"id_or_name": "p5"}),
    }
    # Ответ мутации: для add_person/update_person/update_media/update_bio_block
    # — формат с id из ответа (пост-рид берёт его оттуда).
    text_by_tool = dict.fromkeys(
        MUTATION_TOOLS, '{"ok": true}'
    )
    text_by_tool["add_person"] = ADD_PERSON_OK
    text_by_tool["update_person"] = UPDATE_PERSON_OK
    text_by_tool["update_media"] = MEDIA_OK
    text_by_tool["update_bio_block"] = UPDATE_BIO_OK

    for tool in MUTATION_TOOLS:
        fetch_calls.clear()
        text = text_by_tool[tool]

        async def fake_proxy_result(tool_, args_, _text=text):
            return True, _text

        monkeypatch.setattr(supervisor, "_proxy_result", fake_proxy_result)
        out = asyncio.run(supervisor._mutate(tool, args_by_tool[tool]))
        assert out.startswith(f"{text}\n\n--- post-read (revision 99) ---\n"), tool
        if tool in FAMILY_TOOLS:
            assert fetch_calls == [], tool  # пост-рида нет — пометка в трейлере
            assert "post-read семьи: read-тула нет" in out, tool
        elif tool == "delete_bio_block":
            # ответ бэкенда без person_id → пост-рида нет, пометка в трейлере
            assert fetch_calls == [], tool
            assert "person_id не извлечён" in out, tool
        elif tool == "update_ui_settings":
            # пост-рид не нужен (ответ мутации содержит полный набор) → пометка
            assert fetch_calls == [], tool
            assert supervisor._UI_SETTINGS_NO_READ_MARK in out, tool
        else:
            assert fetch_calls == [expected_read[tool]], tool
            assert '"read": "get_person"' in out or '"read": "get_tree_notes"' in out, tool


# --------------------------------------------------------------------------
# Новые мутационные тулы (решение владельца 26.12.2026: «без исключений»):
# bio-блоки и настройки интерфейса — через _mutate с трейлером.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tool,args,mutation_text,expected_calls,expected_body",
    [
        # add_bio_block: пост-рид карточки персоны по id_or_name из arguments.
        ("add_bio_block", {"id_or_name": "p5", "category": "life", "text": "x"},
         '{"block": {"id": "b1", "person_id": "p5"}}',
         [("get_person", {"id_or_name": "p5"}), ("get_revision", {})],
         '{"person": {"id": "p5", "name": "Иван"}}'),
        # update_bio_block: person_id из ответа мутации (в arguments нет).
        ("update_bio_block", {"block_id": "b1", "text": "y"}, UPDATE_BIO_OK,
         [("get_person", {"id_or_name": "p5"}), ("get_revision", {})],
         '{"person": {"id": "p5", "name": "Иван"}}'),
        # delete_bio_block: ответ без person_id → пометка + revision.
        ("delete_bio_block", {"block_id": "b1"}, '{"ok": true, "deleted_id": "b1"}',
         [("get_revision", {})],
         "post-read недоступен: person_id не извлечён"),
        # update_ui_settings: пост-рид не нужен → пометка + revision.
        ("update_ui_settings", {"patch_json": '{"theme": "light"}'},
         '{"theme": "light"}',
         [("get_revision", {})],
         None),  # None → сверяется с _UI_SETTINGS_NO_READ_MARK
    ],
)
def test_new_mutation_tools_e2e_success(
    monkeypatch, tool, args, mutation_text, expected_calls, expected_body
):
    """Четыре новые мутации через _mutate: успех → трейлер в конец текста
    (пост-рид или пометка + revision); тело мутации не меняется."""
    calls: list[tuple[str, dict]] = []

    async def fake_call_backend(read_tool, read_args):
        calls.append((read_tool, dict(read_args)))
        if read_tool == "get_revision":
            return '{"revision": 11}'
        return '{"person": {"id": "p5", "name": "Иван"}}'

    async def fake_proxy_result(t, a):
        return True, mutation_text

    monkeypatch.setattr(supervisor, "_port_busy", lambda: True)
    monkeypatch.setattr(supervisor, "_call_backend", fake_call_backend)
    monkeypatch.setattr(supervisor, "_proxy_result", fake_proxy_result)
    out = asyncio.run(supervisor._mutate(tool, args))
    if expected_body is None:
        expected_body = supervisor._UI_SETTINGS_NO_READ_MARK
    assert out == f"{mutation_text}\n\n--- post-read (revision 11) ---\n{expected_body}"
    assert calls == expected_calls


@pytest.mark.parametrize("tool", [
    "add_bio_block", "update_bio_block", "delete_bio_block", "update_ui_settings",
])
def test_new_mutation_tools_error_no_trailer(monkeypatch, tool):
    """Ошибка мутации (JSON {"error"} в ответе) → ответ КАК ЕСТЬ; пост-рид и
    revision НЕ вызываются (гарантия _mutate)."""
    calls: list[str] = []

    async def fail_call_backend(read_tool, read_args):
        calls.append(read_tool)
        return ""

    async def fake_proxy_result(t, a):
        return False, '{"error": "validation error"}'

    monkeypatch.setattr(supervisor, "_call_backend", fail_call_backend)
    monkeypatch.setattr(supervisor, "_proxy_result", fake_proxy_result)
    out = asyncio.run(supervisor._mutate(tool, {"x": "y"}))
    assert out == '{"error": "validation error"}'
    assert calls == []


# --------------------------------------------------------------------------
# Rotation-parity: сигнатура supervisor'а паритетна бэкенду (долг ревью
# 26.12.2026: у бэкенд-тула update_media есть rotation, в прокси его не было).
# --------------------------------------------------------------------------


def test_update_media_proxies_rotation(monkeypatch):
    """rotation из сигнатуры supervisor'а доезжает до бэкенда в args
    (паритет с familytree/mcp_server.py::update_media: Optional[int] = None)."""
    captured: dict = {}

    async def fake_proxy_result(tool, args):
        captured["tool"] = tool
        captured["args"] = dict(args)
        # success=False — ранний выход: трейлер не нужен, проверяем только args.
        return False, "стоп-тест: args проверены"

    monkeypatch.setattr(supervisor, "_proxy_result", fake_proxy_result)
    out = asyncio.run(supervisor.update_media("m1", rotation=-90))
    assert captured == {
        "tool": "update_media",
        "args": {"media_id": "m1", "rotation": -90},
    }
    assert out == "стоп-тест: args проверены"


def test_update_media_none_fields_not_in_args(monkeypatch):
    """None-поля не передаются бэкенду (паритет «None — не трогать»)."""
    captured: dict = {}

    async def fake_proxy_result(tool, args):
        captured["args"] = dict(args)
        return False, "стоп"

    monkeypatch.setattr(supervisor, "_proxy_result", fake_proxy_result)
    asyncio.run(supervisor.update_media("m1"))
    assert captured["args"] == {"media_id": "m1"}
