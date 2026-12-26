"""FamilyTree supervisor MCP (stdio) — прокси между LLM и приложением «Родовое».

Слои:
  lifecycle  — запуск/остановка/статус бэкенда (прямые HTTP-вызовы к :8770);
  proxy      — инструменты familytree проксируются в streamable-HTTP сессию
               бэкенда на каждый вызов (backend может быть остановлен между
               вызовами — proxy-вызовы вернут подсказку запустить backend);
  enrich     — мутационные тулы в конец успешного ответа добавляют post-read
               изменённой сущности + текущий revision (дельта 26.12.2026).

Пост-рид мутаций (дельта 26.12.2026, директива владельца «в методы MCP
добавить в конец чтение БД и обновление интерфейса»): _mutate — обёртка
мутационных тулов — после успешного вызова бэкенда добавляет К ТЕКСТУ ответа
(text + '\n\n' + трейлер; формат ответа мутации НЕ меняется): post-read
изменённой сущности через существующие read-тулы (get_person /
get_tree_notes; у семейных тулов read-тула нет — пометка с подсказкой) +
текущий revision (get_revision отдельным вызовом — доказательство, что
счётчик сдвинулся и UI обновится поллингом за ≤5с). Ошибка мутации
(isError / JSON {"error": …} в ответе / транспортная недоступность) →
ответ как есть, без трейлера. Признак успеха структурный (_proxy_result:
isError + json.loads-проверка ключа "error"), не сравнение строк.
Обогащение живёт ТОЛЬКО на стороне supervisor'а: бэкенд-тесты (бьют в /mcp
напрямую, exact-match ассерты) не затронуты.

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


async def _call_backend_result(tool_name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    """Один прокси-вызов → (success, text). success=False — бэкенд вернул
    isError (text — текст ошибки без префикса). Транспортные исключения НЕ
    ловятся — их обрабатывает вызывающий (_proxy_result/_post_read_fetch)."""
    async with streamablehttp_client(
        BASE_URL + "/mcp", headers=_auth_headers()
    ) as (read, write, _):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool(tool_name, arguments)
    chunks = [c.text for c in result.content if isinstance(c, TextContent)]
    text = "\n".join(chunks) if chunks else ""
    return (not getattr(result, "isError", False)), text


async def _call_backend(tool_name: str, arguments: dict[str, Any]) -> str:
    """Один прокси-вызов: streamable-сессия → call_tool → закрыть.
    isError → строка «Ошибка бэкенда: {text}» (формат, привычный read-тулам)."""
    ok, text = await _call_backend_result(tool_name, arguments)
    return text if ok else f"Ошибка бэкенда: {text}"


def _backend_json_error(text: str) -> bool:
    """Логическая ошибка бэкенда в УСПЕШНОМ ответе: JSON-объект с ключом
    "error". Бэкенд отдаёт ошибки тулов обычным возвращаемым значением
    (isError=False — familytree/mcp_server.py возвращает _json({"error": …})),
    поэтому признак успеха структурный, а не isError-only. Проверка через
    json.loads — НЕ сравнение строк. Успешные ответы мутаций ключа "error"
    не содержат (проверено по familytree/mcp_server.py, 26.12.2026)."""
    try:
        data = json.loads(text)
    except ValueError:
        return False
    return isinstance(data, dict) and "error" in data


async def _proxy_result(tool_name: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    """Прокси-вызов с явным признаком успеха: (success, text).

    success=True — бэкенд ответил без isError и без JSON-ошибки {"error": …};
    text — ответ как есть. success=False — транспортная недоступность или
    ошибка бэкенда; text — строка в прежнем формате _proxy («Бэкенд не
    запущен…», «Бэкенд не отвечает…», «Proxy-вызов … не удался…»,
    «Ошибка бэкенда: …»; для JSON-ошибки — ответ как есть). Мутационная
    обёртка (_mutate) по success решает: трейлер или ответ как есть.
    """
    if not _port_busy():
        return False, (
            f"Бэкенд не запущен ({BASE_URL}). Вызови backend_start(), "
            "затем повтори операцию."
        )
    try:
        ok, text = await _call_backend_result(tool_name, arguments)
    except (httpx.ConnectError, ConnectionError, OSError):
        return False, (
            f"Бэкенд не отвечает на {BASE_URL}/mcp (возможно, останавливается "
            "или падает). Проверь backend_status()."
        )
    except Exception as e:
        return False, f"Proxy-вызов {tool_name} не удался: {type(e).__name__}: {e}"
    if not ok:
        return False, f"Ошибка бэкенда: {text}"
    if _backend_json_error(text):
        return False, text
    return True, text


async def _proxy(tool_name: str, arguments: dict[str, Any]) -> str:
    """Прокси-вызов (read-тулы): текст как раньше (тонкая обёртка над
    _proxy_result — success отбрасывается). Async: MCP-хендлер уже работает
    внутри event loop, anyio.run() внутри хендлера запрещён
    («Already running asyncio»)."""
    _, text = await _proxy_result(tool_name, arguments)
    return text


# --------------------------------------------------------------------------
# post-read трейлер мутаций (дельта 26.12.2026)
# --------------------------------------------------------------------------
# Директива владельца 26.12.2026: «в методы MCP добавить в конец чтение БД и
# обновление интерфейса». Чистые функции (post_read_plan, build_trailer) — без
# сети, юнит-тестируемые (tests/test_mcp_supervisor_trailer.py); async-часть
# (_post_read_fetch/_fetch_revision/_post_read/_mutate) ходит в бэкенд.

_FAMILY_NO_READ_MARK = (
    "post-read семьи: read-тула нет "
    "(список семей — tree_overview/get_tree_structure)"
)

# update_ui_settings: пост-рид не нужен по смыслу — ответ мутации уже содержит
# полный набор настроек (сверено: familytree/mcp_server.py → patch_settings).
# В реестре supervisor'а ЕСТЬ read-тул get_ui_settings, поэтому пометка — не
# «read-тула нет» (это было бы неправдой), а честная причина избыточности.
_UI_SETTINGS_NO_READ_MARK = (
    "post-read настроек интерфейса не нужен: "
    "ответ update_ui_settings уже содержит полный набор настроек"
)


def _person_id_from_json(text: str, *path: str) -> str | None:
    """Непустая строка из JSON-ответа по пути ключей; None — чего нет или
    ответ не JSON. Используется для add_person ({"person": {"id": …}}) и
    update_media ({"media": {"person_id": …}}) — id пост-рида берётся из
    ответа мутации, в arguments их нет."""
    try:
        data = json.loads(text)
    except ValueError:
        return None
    node: Any = data
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return node if isinstance(node, str) and node else None


# Результат post_read_plan: либо (read_tool, read_args) для вызова пост-рида,
# либо (None, пометка-строка) — пост-рида нет (печатается в трейлер как есть).
ReadPlan = tuple[str | None, dict[str, Any] | str | None]


def post_read_plan(
    tool_name: str,
    arguments: dict[str, Any],
    mutation_text: str = "",
) -> ReadPlan:
    """Чистый маппинг мутационного тула на пост-рид (без сети).

    Возвращает (read_tool, read_args) — вызов через _call_backend; либо
    (None, пометка) — пост-рида нет, пометка печатается в трейлер КАК ЕСТЬ:
      - add_person/update_person — id человека из ответа мутации
        ({"person": {"id": …}}, канонический UUID). update_person принимает и
        UUID, и точное имя: после переименования пост-рид по исходному
        аргументу искал бы СТАРОЕ имя → «person not found» (ревью
        26.12.2026); id не извлечён — «post-read недоступен: id не извлечён»;
      - delete_person — get_person(id из arguments): после удаления
        отсутствие персоны = подтверждение удаления;
      - update_media — person_id медиа из ответа ({"media": {"person_id": …}};
        в arguments update_media person_id нет);
      - set_avatar/attach_media/delete_media — get_person(person_id);
      - add_relationship/remove_relationship — ТИПО-ЗАВИСИМО (ревью
        26.12.2026): type='parent_child' → РЕБЁНОК (b_id; бэкенд: a=родитель,
        b=ребёнок, ответ содержит parent_id/child_id); type='spouse' (алиас
        семьи) → a_id;
      - add_bio_block — get_person(id_or_name из arguments): блок живёт
        внутри персоны, карточка подтвердит;
      - update_bio_block/delete_bio_block — person_id из ответа мутации
        ({"block": {"person_id": …}} — строка bio_blocks содержит person_id;
        в arguments только block_id). Ответ delete_bio_block — лишь
        {"ok", "deleted_id"} → фактически всегда пометка (сверено с
        familytree/mcp_server.py);
      - update_ui_settings — пост-рид не нужен: ответ уже содержит полный
        набор настроек (_UI_SETTINGS_NO_READ_MARK);
      - set_tree_notes — get_tree_notes(tree_id);
      - add_family/update_family/remove_family/set_family_name — read-тула
        семьи нет (список семей — tree_overview/get_tree_structure);
      - прочие тулы — «нет маппинга» (защитная ветка).
    """
    if tool_name in ("add_person", "update_person"):
        pid = _person_id_from_json(mutation_text, "person", "id")
        if pid is None:
            return None, "post-read недоступен: id не извлечён"
        return "get_person", {"id_or_name": pid}
    if tool_name == "delete_person":
        pid = arguments.get("id")
        if not pid:
            return None, f"post-read недоступен: id не передан ({tool_name})"
        return "get_person", {"id_or_name": pid}
    if tool_name == "update_media":
        pid = _person_id_from_json(mutation_text, "media", "person_id")
        if pid is None:
            return None, (
                "post-read недоступен: person_id не извлечён "
                "из ответа update_media"
            )
        return "get_person", {"id_or_name": pid}
    if tool_name in ("set_avatar", "attach_media", "delete_media"):
        pid = arguments.get("person_id")
        if not pid:
            return None, f"post-read недоступен: person_id не передан ({tool_name})"
        return "get_person", {"id_or_name": pid}
    if tool_name in ("add_relationship", "remove_relationship"):
        # Типо-зависимый маппинг: parent_child — пост-рид ребёнка (b_id),
        # spouse — a_id (семейный алиас). Сверено с бэкендом: a=родитель,
        # b=ребёнок; ответ add_relationship содержит parent_id/child_id.
        if arguments.get("type") == "parent_child":
            pid, key = arguments.get("b_id"), "b_id"
        else:
            pid, key = arguments.get("a_id"), "a_id"
        if not pid:
            return None, f"post-read недоступен: {key} не передан ({tool_name})"
        return "get_person", {"id_or_name": pid}
    if tool_name == "add_bio_block":
        pid = arguments.get("id_or_name")
        if not pid:
            return None, f"post-read недоступен: id_or_name не передан ({tool_name})"
        return "get_person", {"id_or_name": pid}
    if tool_name in ("update_bio_block", "delete_bio_block"):
        # person_id в arguments НЕТ (только block_id) — извлекаем из ответа
        # мутации (строка bio_blocks содержит person_id NOT NULL). У
        # delete_bio_block ответ лишь {"ok", "deleted_id"} → фактически
        # всегда пометка (сверено с бэкендом 26.12.2026).
        pid = _person_id_from_json(mutation_text, "block", "person_id")
        if pid is None:
            return None, "post-read недоступен: person_id не извлечён"
        return "get_person", {"id_or_name": pid}
    if tool_name == "update_ui_settings":
        return None, _UI_SETTINGS_NO_READ_MARK
    if tool_name == "set_tree_notes":
        return "get_tree_notes", {"tree_id": arguments.get("tree_id", "")}
    if tool_name in ("add_family", "update_family", "remove_family", "set_family_name"):
        return None, _FAMILY_NO_READ_MARK
    return None, f"post-read недоступен: нет маппинга для {tool_name}"


def build_trailer(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    post_read_text: str | None = None,
    revision: int | None = None,
    post_read_error: str | None = None,
    no_read_mark: str | None = None,
    revision_error: str | None = None,
) -> str:
    """Чистая сборка трейлера пост-рида (без сети — юнит-тестируемая).

    Формат (приклеивается к ответу мутации как text + '\\n\\n' + трейлер —
    формат ответа мутации не меняется):
        --- post-read (revision N) ---
        <ответ пост-рида или пометка>
        [revision недоступен: <err>]   ← если revision не получен

    Ветки (требование 26.12.2026):
    - пост-рид успешен → текст ответа КАК ЕСТЬ (включая JSON {"error": …} —
      для delete_person отсутствие персоны = подтверждение удаления);
    - пост-рид упал (транспорт) → «post-read недоступен: <err>»;
    - пост-рида не было (нет маппинга) → no_read_mark КАК ЕСТЬ (причина из
      post_read_plan; если не передан — выводится из плана);
    - revision упал → пометка «revision недоступен: <err>»;
    - оба упали → блок с обеими пометками.
    """
    rev_label = str(revision) if revision is not None else "недоступен"
    lines = [f"--- post-read (revision {rev_label}) ---"]
    if post_read_text is not None:
        lines.append(post_read_text)
    elif no_read_mark is not None:
        lines.append(no_read_mark)
    elif post_read_error is not None:
        lines.append(f"post-read недоступен: {post_read_error}")
    else:
        _, reason = post_read_plan(tool_name, arguments or {})
        lines.append(reason or f"post-read недоступен: нет маппинга для {tool_name}")
    if revision is None and revision_error:
        lines.append(f"revision недоступен: {revision_error}")
    return "\n".join(lines)


async def _post_read_fetch(
    read_tool: str, read_args: dict[str, Any]
) -> tuple[str | None, str | None]:
    """Вызов read-тула пост-рида: (ответ, None) при ЛЮБОМ ответе бэкенда —
    включая JSON {"error": …} и isError-строки (ответ есть → пост-рид
    состоялся; для delete_person отсутствие персоны = подтверждение удаления);
    (None, строка) — бэкенд транспортно недоступен."""
    if not _port_busy():
        return None, f"Бэкенд не запущен ({BASE_URL})"
    try:
        return await _call_backend(read_tool, read_args), None
    except (httpx.ConnectError, ConnectionError, OSError):
        return None, f"Бэкенд не отвечает на {BASE_URL}/mcp"
    except Exception as e:
        return None, f"Proxy-вызов {read_tool} не удался: {type(e).__name__}: {e}"


async def _fetch_revision() -> tuple[int | None, str | None]:
    """get_revision ОТДЕЛЬНЫМ вызовом после успешной мутации (не парсится из
    ответа мутации): (revision, None) или (None, пометка)."""
    text, err = await _post_read_fetch("get_revision", {})
    if err is not None:
        return None, err
    try:
        data = json.loads(text)
    except ValueError:
        return None, f"ответ get_revision не JSON: {text!r}"
    rev = data.get("revision") if isinstance(data, dict) else None
    if isinstance(rev, bool) or not isinstance(rev, int):
        return None, f"revision не извлечён из ответа get_revision: {text!r}"
    return rev, None


async def _post_read(
    tool_name: str, arguments: dict[str, Any], mutation_text: str
) -> tuple[str | None, str | None, str | None]:
    """Пост-рид изменённой сущности по маппингу post_read_plan.

    Возвращает (post_read_text, post_read_error, no_read_mark): по одному
    непустому элементу (или все None — защитная ветка). Транспортная ошибка
    пост-рида → post_read_error (сырая строка; build_trailer оформит
    «post-read недоступен: …»); отсутствие маппинга → no_read_mark из плана.
    """
    read_tool, plan_info = post_read_plan(tool_name, arguments, mutation_text)
    if read_tool is None:
        return None, None, plan_info
    text, err = await _post_read_fetch(read_tool, plan_info)
    if err is not None:
        return None, err, None
    return text, None, None


async def _mutate(tool_name: str, arguments: dict[str, Any]) -> str:
    """Мутационный прокси-вызов с трейлером (дельта 26.12.2026).

    Успех (_proxy_result.success) → К ТЕКСТУ ответа добавляется пост-рид
    изменённой сущности + текущий revision (text + '\\n\\n' + трейлер — формат
    ответа мутации не меняется). Ошибка/недоступность → ответ как есть, без
    трейлера (пост-рид и revision не вызываются).
    """
    success, text = await _proxy_result(tool_name, arguments)
    if not success:
        return text
    post_read_text, post_read_error, no_read_mark = await _post_read(
        tool_name, arguments, text
    )
    revision, revision_error = await _fetch_revision()
    trailer = build_trailer(
        tool_name,
        arguments,
        post_read_text,
        revision,
        post_read_error=post_read_error,
        no_read_mark=no_read_mark,
        revision_error=revision_error,
    )
    return f"{text}\n\n{trailer}"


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
        "ID людей — UUID или точное имя. "
        "Мутационные тулы (add/update/delete/remove/set/attach_*) в конец "
        "успешного ответа добавляют пост-рид изменённой сущности (или пометку "
        "о его недоступности) и revision "
        "(счётчик записей БД — по нему UI обновляется поллингом за ≤5с); "
        "при ошибке возвращается ответ бэкенда без пост-рида."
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
    return await _mutate("add_person", args)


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
    return await _mutate("update_person", args)


@mcp.tool()
async def delete_person(id: str) -> str:
    """Удалить человека (связи и медиа-строки — каскадом; медиа-файлы удаляются
    с диска после коммита — P2-10). [proxy]"""
    return await _mutate("delete_person", {"id": id})


@mcp.tool()
async def add_bio_block(id_or_name: str, category: str, text: str, ord: int | None = None) -> str:
    """Добавить блок биографии человеку (id или точное имя). category — свободная
    непустая строка (рекоменд. summary|life|war|stories|documents|questions|legacy).
    В конец успешного ответа добавляется пост-рид (карточка персоны) + revision.
    [proxy]"""
    args: dict[str, Any] = {"id_or_name": id_or_name, "category": category, "text": text}
    if ord is not None:
        args["ord"] = ord
    return await _mutate("add_bio_block", args)


@mcp.tool()
async def update_bio_block(
    block_id: str,
    category: str | None = None,
    text: str | None = None,
    ord: int | None = None,
) -> str:
    """Частично обновить блок биографии (category/text/ord); None — не трогать.
    В конец успешного ответа добавляется пост-рид (карточка персоны — person_id
    из ответа) + revision. [proxy]"""
    args: dict[str, Any] = {"block_id": block_id}
    for field, value in (("category", category), ("text", text), ("ord", ord)):
        if value is not None:
            args[field] = value
    return await _mutate("update_bio_block", args)


@mcp.tool()
async def delete_bio_block(block_id: str) -> str:
    """Удалить блок биографии. В конец успешного ответа добавляется revision
    (пост-рид карточки персоны недоступен: ответ содержит лишь deleted_id).
    [proxy]"""
    return await _mutate("delete_bio_block", {"block_id": block_id})


@mcp.tool()
async def add_relationship(a_id: str, b_id: str, type: str) -> str:
    """Добавить связь: type='parent_child' (a=родитель, b=ребёнок) или type='spouse'.
    type='spouse' — совместимый алиас add_family: создаёт семью БЕЗ дат. [proxy]"""
    return await _mutate("add_relationship",
                  {"a_id": a_id, "b_id": b_id, "type": type})


@mcp.tool()
async def remove_relationship(a_id: str, b_id: str, type: str) -> str:
    """Удалить связь: type='parent_child' (a=родитель, b=ребёнок) или type='spouse'.
    type='spouse' — совместимый алиас remove_family (удаляет семью пары). [proxy]"""
    return await _mutate("remove_relationship",
                  {"a_id": a_id, "b_id": b_id, "type": type})


@mcp.tool()
async def add_family(
    a_id: str,
    b_id: str,
    marriage_date: str = "",
    end_date: str = "",
    end_reason: str = "",
    note: str = "",
    marriage_order_a: int | None = None,
    marriage_order_b: int | None = None,
) -> str:
    """Создать семью (брачный союз) с периодом брака. a_id/b_id — UUID или точное
    имя. Даты — строки как есть: marriage_date — заключение брака; end_date —
    развод или смерть одного из супругов; end_reason — ''|'divorce'|'death'|
    'other' ('' — период открыт). note — пометка (напр. «предварительно»).
    marriage_order_a/marriage_order_b — персонные порядковые номера брака
    (целое >= 1; None — не задан): для person_a/person_b раздельно, у супругов
    могут различаться. Идемпотентно по паре. [proxy]"""
    args: dict[str, Any] = {"a_id": a_id, "b_id": b_id}
    if marriage_date:
        args["marriage_date"] = marriage_date
    if end_date:
        args["end_date"] = end_date
    if end_reason:
        args["end_reason"] = end_reason
    if note:
        args["note"] = note
    if marriage_order_a is not None:
        args["marriage_order_a"] = marriage_order_a
    if marriage_order_b is not None:
        args["marriage_order_b"] = marriage_order_b
    return await _mutate("add_family", args)


@mcp.tool()
async def update_family(
    family_id: str,
    marriage_date: str | None = None,
    end_date: str | None = None,
    end_reason: str | None = None,
    note: str | None = None,
    marriage_order_a: int | None = None,
    marriage_order_b: int | None = None,
) -> str:
    """Частично обновить семью (даты/причина/note/персонные номера); None —
    не трогать. marriage_order_a/marriage_order_b — порядковые номера брака
    для person_a/person_b раздельно (целое >= 1 при явной передаче).
    Семья по id (из get_person/get_tree_structure). [proxy]"""
    args: dict[str, Any] = {"family_id": family_id}
    for field, value in (
        ("marriage_date", marriage_date), ("end_date", end_date),
        ("end_reason", end_reason), ("note", note),
        ("marriage_order_a", marriage_order_a),
        ("marriage_order_b", marriage_order_b),
    ):
        if value is not None:
            args[field] = value
    return await _mutate("update_family", args)


@mcp.tool()
async def remove_family(family_id: str) -> str:
    """Удалить семью (брачный союз) по id. [proxy]"""
    return await _mutate("remove_family", {"family_id": family_id})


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
    return await _mutate("attach_media", args)


@mcp.tool()
async def list_media(person_id: str) -> str:
    """Список медиа человека. [proxy]"""
    return await _proxy("list_media", {"person_id": person_id})


@mcp.tool()
async def delete_media(person_id: str, media_id: str) -> str:
    """Удалить медиа человека (строку БД + локальный файл). person_id — UUID или
    точное имя; media_id — UUID медиа (из list_media). [proxy]"""
    return await _mutate("delete_media",
                        {"person_id": person_id, "media_id": media_id})


@mcp.tool()
async def update_media(
    media_id: str,
    kind: str | None = None,
    title: str | None = None,
    description: str | None = None,
    rotation: int | None = None,
) -> str:
    """Частично обновить метаданные медиа (title/description/kind/rotation);
    None — не трогать. media_id — UUID медиа (из list_media). Файл не меняется.
    rotation — ручной поворот фото в градусах, кратные 90; отрицательные
    нормализуются бэкендом в [0, 360) (напр. -90 → 270). [proxy]"""
    args: dict[str, Any] = {"media_id": media_id}
    for field, value in (
        ("kind", kind), ("title", title), ("description", description),
        ("rotation", rotation),
    ):
        if value is not None:
            args[field] = value
    return await _mutate("update_media", args)


@mcp.tool()
async def set_avatar(person_id: str, source: str) -> str:
    """Установить фото человека (people.photo). source — локальный путь
    (файл копируется в data/media/<pid>/) или URL. [proxy]"""
    return await _mutate("set_avatar", {"person_id": person_id, "source": source})


@mcp.tool()
async def set_family_name(name: str) -> str:
    """Установить имя семьи (meta.family_name). [proxy]"""
    return await _mutate("set_family_name", {"name": name})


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
    return await _mutate("set_tree_notes", {"notes": notes, "tree_id": tree_id})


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
    mcp_enabled (bool; false отключит и этот транспорт — только REST/UI).
    Ответ содержит полный набор настроек; в конец успешного ответа добавляется
    revision (пост-рид не нужен). [proxy]"""
    return await _mutate("update_ui_settings", {"patch_json": patch_json})


# --------------------------------------------------------------------------


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
