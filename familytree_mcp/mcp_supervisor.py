"""FamilyTree supervisor MCP (stdio) — прокси между LLM и приложением «Родовое».

Слои:
  lifecycle  — запуск/остановка/статус бэкенда (прямые HTTP-вызовы к :8770);
  proxy      — инструменты familytree проксируются в streamable-HTTP сессию
               бэкенда на каждый вызов (backend может быть остановлен между
               вызовами — proxy-вызовы вернут подсказку запустить backend).

Запуск: opencode (или любой MCP-клиент) спавнит `python mcp_supervisor.py`.
Env: KINLEDGER_HOST (деф. 127.0.0.1), KINLEDGER_PORT (деф. 8770),
     KINLEDGER_PROJECT_DIR (деф. <корень репозитория FamilyTree>),
     KINLEDGER_TOKEN (bearer-токен; если задан — передаётся заголовком
     Authorization в запросах к /api/health и /mcp, security-слой).
     Legacy-алиасы FAMILYTREE_* (HOST/PORT/PROJECT_DIR/TOKEN) поддержаны —
     приоритет у KINLEDGER_* (как в familytree/config.py).

Сигнатуры proxy-инструментов один-в-один совпадают с familytree/mcp_server.py
(имена параметров важны: прокси передаёт dict аргументов в call_tool).

Подводные камни (проверено 09.12.2026):
- FastMCP-хендлер уже исполняется внутри event loop → anyio.run()/asyncio.run()
  внутри хендлера запрещён («Already running asyncio in this thread»). Proxy-
  инструменты обязаны быть async def и ждать клиентов напрямую.
- Вывод netstat/tasklist в Windows — в ANSI-кодировке (CP1251/CP866), не UTF-8:
  subprocess с text=True упадёт UnicodeDecodeError. Захватывать байты и
  декодировать через mbcs с errors='replace' (PID-колонки — ASCII, не страдают).
- opencode НЕ перезапускает локальный stdio MCP-сервер при изменении его файла:
  после правки mcp_supervisor.py нужно убить процесс прокси (иначе останется
  старая версия), opencode поднимет новый при следующем вызове.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from mcp.server.fastmcp import FastMCP
from mcp.types import TextContent

def _env(name: str, default: str = "") -> str:
    """Двухуровневый поиск env: KINLEDGER_<name> приоритетнее legacy-алиаса
    FAMILYTREE_<name> (переименование 23.12.2026; тот же порядок, что в
    familytree/config.py). Пустое значение = не задано."""
    for prefix in ("KINLEDGER", "FAMILYTREE"):
        value = os.environ.get(f"{prefix}_{name}")
        if value:
            return value
    return default


HOST = _env("HOST", "127.0.0.1")
PORT = int(_env("PORT", "8770"))
BASE_URL = f"http://{HOST}:{PORT}"
PROJECT_DIR = Path(
    _env("PROJECT_DIR", str(Path(__file__).resolve().parent.parent))
)
LOG_FILE = Path(os.environ.get("TEMP", "/tmp")) / "familytree_backend.log"

# Security-слой (21.12.2026): при заданном токене (KINLEDGER_TOKEN или
# legacy FAMILYTREE_TOKEN) бэкенд требует Bearer-токен на /api/* и /mcp —
# прокси передаёт ТОТ ЖЕ токен заголовком. Пустой → None: запросы без
# заголовка (auth выключен / localhost).
TOKEN = _env("TOKEN", "").strip()


def _auth_headers() -> dict[str, str] | None:
    """Заголовок Authorization для запросов к бэкенду; None — если токена нет."""
    if not TOKEN:
        return None
    return {"Authorization": f"Bearer {TOKEN}"}


# --------------------------------------------------------------------------
# lifecycle helpers
# --------------------------------------------------------------------------


def _port_busy() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((HOST, PORT)) == 0


def _health() -> dict | None:
    """GET /api/health; None если сервер не отвечает."""
    try:
        r = httpx.get(f"{BASE_URL}/api/health", timeout=2.0, headers=_auth_headers())
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return None


def _wait_health(timeout: float = 15.0) -> dict | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        h = _health()
        if h is not None:
            return h
        time.sleep(0.3)
    return None


def _run_capture(args: list[str]) -> str:
    """subprocess.run с байтовым захватом: вывод Windows-утилит в CP1251/CP866,
    декодируем через mbcs с replace (PID-колонки — ASCII, не страдают)."""
    r = subprocess.run(args, capture_output=True, timeout=5)
    return (r.stdout or b"").decode("mbcs", errors="replace")


def _find_server_pids() -> list[int]:
    """PID'ы, слушающие PORT (netstat -ano; точное совпадение порта)."""
    pids: set[int] = set()
    try:
        out = _run_capture(["netstat", "-ano", "-p", "TCP"])
    except Exception:
        return []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and "LISTENING" in line:
            addr = parts[1]
            if addr.rsplit(":", 1)[-1] == str(PORT):
                try:
                    pids.add(int(parts[-1]))
                except ValueError:
                    pass
    return sorted(pids)


def _pid_alive(pid: int) -> bool:
    try:
        if os.name == "nt":
            r = _run_capture(["tasklist", "/FI", f"PID eq {pid}", "/NH"])
            return str(pid) in r
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def _kill_pid(pid: int) -> None:
    """Остановить процесс: сначала мягко, затем жёстко."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid)],
                           capture_output=True, timeout=5)
            time.sleep(1.0)
            if _pid_alive(pid):
                subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                               capture_output=True, timeout=5)
        else:
            os.kill(pid, signal.SIGTERM)
            time.sleep(1.0)
            if _pid_alive(pid):
                os.kill(pid, signal.SIGKILL)
    except Exception:
        pass


# процесс, запущенный НАМИ этим прокси (чужие серверы не трогаем без force)
_own_proc: subprocess.Popen | None = None


# --------------------------------------------------------------------------
# proxy helpers
# --------------------------------------------------------------------------


async def _call_backend(tool_name: str, arguments: dict[str, Any]) -> str:
    """Один прокси-вызов: streamable-сессия → call_tool → закрыть."""
    async with streamablehttp_client(
        BASE_URL + "/mcp", headers=_auth_headers()
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments)
    chunks = [c.text for c in result.content if isinstance(c, TextContent)]
    text = "\n".join(chunks) if chunks else ""
    if getattr(result, "isError", False):
        return f"Ошибка бэкенда: {text}"
    return text


async def _proxy(tool_name: str, arguments: dict[str, Any]) -> str:
    """Прокси-вызов. Async: MCP-хендлер уже работает внутри event loop,
    anyio.run() внутри хендлера запрещён («Already running asyncio»)."""
    if not _port_busy():
        return (
            f"Бэкенд не запущен ({BASE_URL}). Вызови backend_start(), "
            "затем повтори операцию."
        )
    try:
        return await _call_backend(tool_name, arguments)
    except (httpx.ConnectError, ConnectionError, OSError):
        return (
            f"Бэкенд не отвечает на {BASE_URL}/mcp (возможно, останавливается "
            "или падает). Проверь backend_status()."
        )
    except Exception as e:
        return f"Proxy-вызов {tool_name} не удался: {type(e).__name__}: {e}"


# --------------------------------------------------------------------------
# FastMCP server
# --------------------------------------------------------------------------

mcp = FastMCP(
    "familytree-supervisor",
    instructions=(
        "Supervisor-прокси приложения «Родовое» (семейное генеалогическое "
        "дерево). Жизненный цикл: backend_start() → работа с деревом → "
        "backend_stop(). Инструменты взаимодействия с деревом (tree_overview, "
        "list_people, get_person, get_tree_structure, add_person, "
        "update_person, delete_person, add_family, update_family, "
        "remove_family, add_relationship, remove_relationship, "
        "attach_media, list_media, delete_media, update_media, set_avatar, set_family_name, "
        "get_tree_notes, set_tree_notes, get_revision) проксируются "
        "в бэкенд; при остановленном бэкенде вернут подсказку запустить его. "
        "Tree-уровневые тулы (tree_overview, list_people, get_tree_structure, "
        "add_person, get_tree_notes, set_tree_notes) принимают необязательный "
        "tree_id: пусто — первое дерево; если в БД несколько деревьев, tree_id "
        "обязателен (иначе ошибка со списком деревьев — id + имя). "
        "ID людей — UUID или точное имя."
    ),
)

# ------------------------- lifecycle tools -------------------------


@mcp.tool()
def backend_start(wait_seconds: int = 15) -> str:
    """Запустить бэкенд «Родового» (python run.py в каталоге проекта) и дождаться готовности.

    wait_seconds — максимум секунд ожидания health (деф. 15). Если бэкенд уже
    работает — вернёт текущий health без запуска нового процесса.
    """
    global _own_proc
    h = _health()
    if h is not None:
        return f"Бэкенд уже запущен: {json.dumps(h, ensure_ascii=False)}"
    if _port_busy():
        pids = _find_server_pids()
        return (
            f"Порт {PORT} занят процессом(ами) {pids}, но /api/health не "
            "отвечает. Вероятно, это чужой сервер — останови его вручную или "
            "укажи другой KINLEDGER_PORT."
        )
    try:
        kwargs: dict[str, Any] = dict(
            cwd=str(PROJECT_DIR),
            stdout=LOG_FILE.open("ab"),
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        if os.name == "nt":
            kwargs["creationflags"] = (
                subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
            )
        _own_proc = subprocess.Popen([sys.executable, "run.py"], **kwargs)
    except Exception as e:
        return f"Не удалось запустить бэкенд: {type(e).__name__}: {e}"
    h = _wait_health(timeout=max(3, wait_seconds))
    if h is None:
        return (
            f"Процесс запущен (PID {_own_proc.pid}), но health не ответил за "
            f"{wait_seconds} с. Смотри лог: {LOG_FILE}"
        )
    return (
        f"Бэкенд запущен (PID {_own_proc.pid}): "
        f"{json.dumps(h, ensure_ascii=False)}; лог: {LOG_FILE}"
    )


@mcp.tool()
def backend_stop(force: bool = False) -> str:
    """Остановить бэкенд «Родового».

    По умолчанию останавливается только процесс, запущенный этим прокси
    (backend_start). force=True — добить любой процесс, слушающий порт PORT
    (остережно: может задеть сторонний сервер на том же порту).
    """
    global _own_proc
    if not _port_busy():
        _own_proc = None
        return f"Бэкенд уже остановлен (порт {PORT} свободен)."
    pids = _find_server_pids()
    targets: list[int] = []
    if _own_proc is not None and _pid_alive(_own_proc.pid):
        targets.append(_own_proc.pid)
    elif force:
        targets = pids
    if not targets:
        return (
            f"Порт {PORT} слушается процессами {pids}, но это не процесс, "
            "запущенный этим прокси. Повтори с force=True, если нужно "
            "остановить его."
        )
    for pid in targets:
        _kill_pid(pid)
    time.sleep(0.5)
    alive = [pid for pid in targets if _pid_alive(pid)]
    _own_proc = None
    if alive:
        return f"Не удалось остановить: {alive}. Попробуй backend_stop(force=True)."
    return f"Бэкенд остановлен (PID {targets})."


@mcp.tool()
def backend_status() -> str:
    """Статус бэкенда: запущен ли, health, PID'ы на порту, лог-файл."""
    h = _health()
    busy = _port_busy()
    pids = _find_server_pids() if busy else []
    own = _own_proc is not None and _pid_alive(_own_proc.pid)
    return json.dumps(
        {
            "base_url": BASE_URL,
            "running": h is not None,
            "health": h,
            "port_busy": busy,
            "listening_pids": pids,
            "own_process": own,
            "log_file": str(LOG_FILE),
        },
        ensure_ascii=False,
        indent=2,
    )


# ------------------------- proxy tools -------------------------
# Сигнатуры повторяют familytree/mcp_server.py один-в-один (имена параметров —
# ключи в dict, который прокси передаёт в call_tool бэкенду).


@mcp.tool()
async def tree_overview(tree_id: str = "") -> str:
    """Статистика по дереву: имя семьи, число людей, поколения, состав по поколениям.
    tree_id — UUID дерева; пусто — первое дерево (если в БД несколько деревьев,
    tree_id обязателен — иначе ошибка со списком деревьев). [proxy]"""
    args: dict[str, Any] = {}
    if tree_id:
        args["tree_id"] = tree_id
    return await _proxy("tree_overview", args)


@mcp.tool()
async def list_people(query: str | None = None, tree_id: str = "") -> str:
    """Список людей дерева. query — поиск по подстроке в name/role/years/bio
    (регистронезависимо); поиск скоупится по дереву. tree_id — UUID дерева;
    пусто — первое дерево (если в БД несколько деревьев, tree_id обязателен —
    иначе ошибка со списком деревьев). [proxy]"""
    args: dict[str, Any] = {}
    if query is not None:
        args["query"] = query
    if tree_id:
        args["tree_id"] = tree_id
    return await _proxy("list_people", args)


@mcp.tool()
async def get_person(id_or_name: str) -> str:
    """Полная карточка человека: данные, медиа, родители, семьи, дети. Аргумент — UUID id ИЛИ точное имя. [proxy]"""
    return await _proxy("get_person", {"id_or_name": id_or_name})


@mcp.tool()
async def get_tree_structure(tree_id: str = "") -> str:
    """Вся структура дерева компактно: все люди + связи + семьи + поколения
    (скоупинг по одному дереву). tree_id — UUID дерева; пусто — первое
    дерево (если в БД несколько деревьев, tree_id обязателен — иначе ошибка
    со списком деревьев). [proxy]"""
    args: dict[str, Any] = {}
    if tree_id:
        args["tree_id"] = tree_id
    return await _proxy("get_tree_structure", args)


@mcp.tool()
async def add_person(
    name: str | None = None,
    role: str = "",
    years: str = "",
    bio: str = "",
    gender: str | None = None,
    parent_ids: list[str] | None = None,
    spouse_id: str | None = None,
    last_name: str | None = None,
    first_name: str | None = None,
    middle_name: str | None = None,
    name_note: str | None = None,
    tree_id: str = "",
) -> str:
    """Создать человека. ФИО (дельта 20.12.2026): нужно хотя бы одно из
    name/last_name/first_name; name вместе с любым ФИО-полем — ошибка
    (взаимоисключающие); при передаче last/first/middle name пересобирается
    на бэкенде, legacy-name заполняет поля парсером. parent_ids — id его
    родителей, spouse_id — id супруга (создаётся семья без дат; даты — через
    add_family). tree_id — UUID дерева, в которое создаётся человек; пусто —
    первое дерево (если в БД несколько деревьев, tree_id обязателен — иначе
    ошибка со списком деревьев). Возвращает созданного человека (с id) и
    созданные связи. [proxy]"""
    args: dict[str, Any] = {}
    if name is not None:
        args["name"] = name
    if last_name is not None:
        args["last_name"] = last_name
    if first_name is not None:
        args["first_name"] = first_name
    if middle_name is not None:
        args["middle_name"] = middle_name
    if name_note is not None:
        args["name_note"] = name_note
    if role:
        args["role"] = role
    if years:
        args["years"] = years
    if bio:
        args["bio"] = bio
    if gender is not None:
        args["gender"] = gender
    if parent_ids:
        args["parent_ids"] = parent_ids
    if spouse_id:
        args["spouse_id"] = spouse_id
    if tree_id:
        args["tree_id"] = tree_id
    return await _proxy("add_person", args)


@mcp.tool()
async def update_person(
    id: str,
    name: str | None = None,
    role: str | None = None,
    years: str | None = None,
    bio: str | None = None,
    gender: str | None = None,
    photo: str | None = None,
    photo_alt: str | None = None,
    last_name: str | None = None,
    first_name: str | None = None,
    middle_name: str | None = None,
    name_note: str | None = None,
) -> str:
    """Изменить поля человека (id или точное имя). Пустая строка — очистить поле;
    None — не трогать. ФИО (дельта 20.12.2026): при передаче last/first/middle/
    name_note бэкенд merge'ит их с существующими и пересобирает name; name
    вместе с любым ФИО-полем — ошибка (взаимоисключающие). [proxy]"""
    args: dict[str, Any] = {"id": id}
    for field, value in (
        ("name", name), ("role", role), ("years", years), ("bio", bio),
        ("gender", gender), ("photo", photo), ("photo_alt", photo_alt),
        ("last_name", last_name), ("first_name", first_name),
        ("middle_name", middle_name), ("name_note", name_note),
    ):
        if value is not None:
            args[field] = value
    return await _proxy("update_person", args)


@mcp.tool()
async def delete_person(id: str) -> str:
    """Удалить человека (связи и медиа-строки — каскадом; медиа-файлы удаляются
    с диска после коммита — P2-10). [proxy]"""
    return await _proxy("delete_person", {"id": id})


@mcp.tool()
async def add_bio_block(id_or_name: str, category: str, text: str, ord: int | None = None) -> str:
    """Добавить блок биографии человеку (id или точное имя). category — свободная
    непустая строка (рекоменд. summary|life|war|stories|documents|questions|legacy). [proxy]"""
    args: dict[str, Any] = {"id_or_name": id_or_name, "category": category, "text": text}
    if ord is not None:
        args["ord"] = ord
    return await _proxy("add_bio_block", args)


@mcp.tool()
async def update_bio_block(
    block_id: str,
    category: str | None = None,
    text: str | None = None,
    ord: int | None = None,
) -> str:
    """Частично обновить блок биографии (category/text/ord); None — не трогать. [proxy]"""
    args: dict[str, Any] = {"block_id": block_id}
    for field, value in (("category", category), ("text", text), ("ord", ord)):
        if value is not None:
            args[field] = value
    return await _proxy("update_bio_block", args)


@mcp.tool()
async def delete_bio_block(block_id: str) -> str:
    """Удалить блок биографии. [proxy]"""
    return await _proxy("delete_bio_block", {"block_id": block_id})


@mcp.tool()
async def add_relationship(a_id: str, b_id: str, type: str) -> str:
    """Добавить связь: type='parent_child' (a=родитель, b=ребёнок) или type='spouse'.
    type='spouse' — совместимый алиас add_family: создаёт семью БЕЗ дат. [proxy]"""
    return await _proxy("add_relationship",
                  {"a_id": a_id, "b_id": b_id, "type": type})


@mcp.tool()
async def remove_relationship(a_id: str, b_id: str, type: str) -> str:
    """Удалить связь: type='parent_child' (a=родитель, b=ребёнок) или type='spouse'.
    type='spouse' — совместимый алиас remove_family (удаляет семью пары). [proxy]"""
    return await _proxy("remove_relationship",
                  {"a_id": a_id, "b_id": b_id, "type": type})


@mcp.tool()
async def add_family(
    a_id: str,
    b_id: str,
    marriage_date: str = "",
    end_date: str = "",
    end_reason: str = "",
    note: str = "",
) -> str:
    """Создать семью (брачный союз) с периодом брака. a_id/b_id — UUID или точное
    имя. Даты — строки как есть: marriage_date — заключение брака; end_date —
    развод или смерть одного из супругов; end_reason — ''|'divorce'|'death'|
    'other' ('' — период открыт). note — пометка (напр. «предварительно»).
    Идемпотентно по паре. [proxy]"""
    args: dict[str, Any] = {"a_id": a_id, "b_id": b_id}
    if marriage_date:
        args["marriage_date"] = marriage_date
    if end_date:
        args["end_date"] = end_date
    if end_reason:
        args["end_reason"] = end_reason
    if note:
        args["note"] = note
    return await _proxy("add_family", args)


@mcp.tool()
async def update_family(
    family_id: str,
    marriage_date: str | None = None,
    end_date: str | None = None,
    end_reason: str | None = None,
    note: str | None = None,
) -> str:
    """Частично обновить семью (даты/причина/note); None — не трогать. Семья
    по id (из get_person/get_tree_structure). [proxy]"""
    args: dict[str, Any] = {"family_id": family_id}
    for field, value in (
        ("marriage_date", marriage_date), ("end_date", end_date),
        ("end_reason", end_reason), ("note", note),
    ):
        if value is not None:
            args[field] = value
    return await _proxy("update_family", args)


@mcp.tool()
async def remove_family(family_id: str) -> str:
    """Удалить семью (брачный союз) по id. [proxy]"""
    return await _proxy("remove_family", {"family_id": family_id})


@mcp.tool()
async def attach_media(
    person_id: str,
    source: str,
    kind: str | None = None,
    title: str = "",
    description: str = "",
) -> str:
    """Прикрепить медиа к человеку. source — локальный путь (файл копируется
    в data/media/<pid>/) или URL http(s) (kind по умолчанию 'link').
    title/description — подписи. [proxy]"""
    args: dict[str, Any] = {"person_id": person_id, "source": source}
    if kind is not None:
        args["kind"] = kind
    if title:
        args["title"] = title
    if description:
        args["description"] = description
    return await _proxy("attach_media", args)


@mcp.tool()
async def list_media(person_id: str) -> str:
    """Список медиа человека. [proxy]"""
    return await _proxy("list_media", {"person_id": person_id})


@mcp.tool()
async def delete_media(person_id: str, media_id: str) -> str:
    """Удалить медиа человека (строку БД + локальный файл). person_id — UUID или
    точное имя; media_id — UUID медиа (из list_media). [proxy]"""
    return await _proxy("delete_media",
                        {"person_id": person_id, "media_id": media_id})


@mcp.tool()
async def update_media(
    media_id: str,
    kind: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> str:
    """Частично обновить метаданные медиа (title/description/kind); None — не
    трогать. media_id — UUID медиа (из list_media). Файл не меняется. [proxy]"""
    args: dict[str, Any] = {"media_id": media_id}
    for field, value in (("kind", kind), ("title", title), ("description", description)):
        if value is not None:
            args[field] = value
    return await _proxy("update_media", args)


@mcp.tool()
async def set_avatar(person_id: str, source: str) -> str:
    """Установить фото человека (people.photo). source — локальный путь
    (файл копируется в data/media/<pid>/) или URL. [proxy]"""
    return await _proxy("set_avatar", {"person_id": person_id, "source": source})


@mcp.tool()
async def set_family_name(name: str) -> str:
    """Установить имя семьи (meta.family_name). [proxy]"""
    return await _proxy("set_family_name", {"name": name})


@mcp.tool()
async def get_tree_notes(tree_id: str = "") -> str:
    """Заметки дерева (текст). tree_id — UUID дерева; пусто — первое
    дерево (если в БД несколько деревьев, tree_id обязателен — иначе
    ошибка со списком деревьев). [proxy]"""
    return await _proxy("get_tree_notes", {"tree_id": tree_id})


@mcp.tool()
async def set_tree_notes(notes: str, tree_id: str = "") -> str:
    """Полная замена текста заметок дерева. notes — новый текст (пустая
    строка очищает). tree_id — UUID дерева; пусто — первое дерево (если
    в БД несколько деревьев, tree_id обязателен — иначе ошибка со списком
    деревьев). [proxy]"""
    return await _proxy("set_tree_notes", {"notes": notes, "tree_id": tree_id})


@mcp.tool()
async def get_revision() -> str:
    """Монотонная сигнатура изменений БД: целое число — счётчик ВСЕХ
    записей (REST, MCP, сид). Паритет REST GET /api/revision; фронтовое
    автообновление. Возвращает {"revision": <int>}. [proxy]"""
    return await _proxy("get_revision", {})


@mcp.tool()
async def get_ui_settings() -> str:
    """Настройки интерфейса: тема (dark/light), circle_size (px),
    font_size (px), texture_opacity (0–1), font_family (sans/serif/round),
    рубильник MCP (bool). [proxy]"""
    return await _proxy("get_ui_settings", {})


@mcp.tool()
async def update_ui_settings(patch_json: str) -> str:
    """Частично обновить настройки интерфейса. patch_json — JSON-объект
    с ключами: theme ("dark"|"light"), circle_size (80–200),
    font_size (12–20), texture_opacity (0–1), font_family ("sans"|"serif"|"round"),
    mcp_enabled (bool; false отключит и этот транспорт — только REST/UI). [proxy]"""
    return await _proxy("update_ui_settings", {"patch_json": patch_json})


# --------------------------------------------------------------------------


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
