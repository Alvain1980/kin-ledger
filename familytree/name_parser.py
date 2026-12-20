"""Парсер ФИО человека (дельта 20.12.2026, решение владельца — вариант A).

Три поля (last_name/first_name/middle_name) — источник истины; колонка name —
вычисляемая display-строка «Фамилия Имя Отчество (note)», пересобираемая
формулой join_person_name при каждой записи.

Конвенция воспроизводит фронтенд splitName() (frontend-react/src/mermaidGraph.ts:
1-е слово = фамилия, 2-е = имя, остаток = отчество; спец-случай «(урожд. Фамилия)»)
+ обрабатывает аномалии порядка слов (живые записи в непостоянном порядке,
например «Анатольевич Пётр» вместо канонического
«Петров Пётр Анатольевич»).

Правила разбора (parse_person_name):
1. Скобочные хвосты «(…)» в конце строки (могут быть несколько, join через
   пробел) → name_note; остаток — слова. Девичья фамилия из «(урожд. X)» НЕ
   равна last_name — она живёт в name_note.
2. Отчество = слово с суффиксом (lower, без дефиса): -ович, -евич, -ич, -ична, -евна,
   -овна, -инична, -нична.
3. Ровно одно отчество И оно на 3-й позиции (индекс 2) при длине 3 слова —
   канон: w0=last, w1=first, w2=middle.
4. Отчество есть, но НЕ на 3-й позиции — аномалия порядка: middle=отчество;
   surname-like слово → last; оставшееся единственное слово → first; иначе
   ambiguous=True (best guess по позиции: last — самое левое surname-like или
   w0, first — следующее за ним слово).
5. Без отчества: ровно одно surname-like слово → оно last, другое (если есть)
   → first; ни одного или два+ surname-like → best guess w0=last +
   ambiguous=True; одно слово целиком → first.
6. Тех-строки — все поля пустые, ambiguous=False (вызывающий НЕ трогает поля
   записи, legacy-поведение): пустой результат; строки с [ / ]; строки с
   цифрами (проверка по базе БЕЗ извлечённых хвостов — «(ум. 1943)» не
   тех-строка); слова короче 2 букв («А А» — инициалы); строки из
   generic-слов-заглушек («Новый человек» — дефолтный payload фронтенда
   DataScreen.tsx).

Surname-like суффиксы (lower): -ов, -ев, -ин, -ина, -кова, -ева, -ская, -кий,
-цкая. Суффикс «-ко» сознательно НЕ включён (высокий процент ложных срабатываний
на украинских именах/фамилиях); такие слова считаются не-surname-like, и
результат помечается ambiguous при неочевидном раскладе.

Замечание: женские фамилии на «-ова» без коva/ева-основы (напр. «Мельникова»)
под список не подпадают (в списке есть «кова»/«ева», но не голое «-ова» —
решение владельца); «Волкова» оканчивается на «кова» и surname-like.

Транслитерация и «ё»/«е» в разборе НЕ нормализуются (поиск в db работает
через .lower()); регистр слов сохраняется как в исходной строке.
"""

from __future__ import annotations

import re

# Суффиксы отчеств (lower, endswith; дефис в запись НЕ входит).
PATRONYMIC_SUFFIXES = ("ович", "евич", "ич", "ична", "евна", "овна", "инична", "нична")

# Суффиксы фамилий (lower, endswith; дефис не входит). «-ко» НЕ включён (см. docstring).
SURNAME_SUFFIXES = ("ов", "ев", "ин", "ина", "кова", "ева", "ская", "кий", "цкая")

# Generic-слова-заглушки: имя целиком из них → тех-строка (поля не трогаем).
# «Новый человек» — дефолтный payload создания персоны на фронте (DataScreen.tsx).
GENERIC_WORDS = {"человек", "новый", "имя", "особа", "персона"}

# Скобочный хвост: ОДНА группа «(…)» в конце строки. Цикл в parse_person_name
# снимает хвосты по одному (правый → левый), порядок сохраняется; повторяющаяся
# capturing group в одном regex схлопывала бы несколько хвостов в последний.
_TAIL_NOTES_RE = re.compile(r"\s*\(([^)]*)\)\s*$")


def _is_patronymic(word: str) -> bool:
    w = word.lower()
    return any(w.endswith(s) for s in PATRONYMIC_SUFFIXES)


def _is_surname_like(word: str) -> bool:
    w = word.lower()
    return any(w.endswith(s) for s in SURNAME_SUFFIXES)


def _is_tech(name: str) -> bool:
    """Тех-строка: скобки/цифры внутри, слова короче 2 букв, generic-заглушки."""
    if "[" in name or "]" in name:
        return True
    if any(ch.isdigit() for ch in name):
        return True
    words = name.split()
    if any(len(w) < 2 for w in words):
        return True
    if words and all(w.lower() in GENERIC_WORDS for w in words):
        return True
    return False


def _empty_result() -> dict:
    return {
        "last_name": "",
        "first_name": "",
        "middle_name": "",
        "name_note": "",
        "ambiguous": False,
    }


def parse_person_name(name: str) -> dict:
    """ФИО-строка → {last_name, first_name, middle_name, name_note, ambiguous}.

    ambiguous=True — разбор неоднозначен (best guess по позиции); вызывающий
    должен пометить запись на ручную проверку (миграция логирует такие случаи).
    Пустые поля + ambiguous=False — тех-строка/пусто: поля записи НЕ трогать.
    """
    if not name or not name.strip():
        return _empty_result()

    rest = name.strip()

    # 1. Скобочные хвосты в конце (возможно несколько): «Имя Фамилия (урожд. X)
    # (ум. 1943)» → note = "(урожд. X) (ум. 1943)".
    notes: list[str] = []
    while True:
        m = _TAIL_NOTES_RE.search(rest)
        if not m:
            break
        inner = m.group(1)
        if inner:
            notes.append("(" + inner + ")")
        rest = rest[: m.start()].strip()
    note = " ".join(reversed(notes))  # хвосты в исходном порядке (левый — раньше)

    # Тех-проверка — по базе БЕЗ извлечённых note: цифра внутри хвоста
    # («(ум. 1943)») не повод отбрасывать всю строку (note уже в name_note).
    if _is_tech(rest):
        return _empty_result()

    words = rest.split()
    if not words:
        # Note-only строка («(урожд. Мельникова)», тела нет): хвосты уже извлечены
        # — не выбрасываем их (фикс-раунд 20.12.2026). Совсем пустая база без
        # хвостов — как прежде: _empty_result().
        if note:
            result = _empty_result()
            result["name_note"] = note
            return result
        return _empty_result()

    # 2. Отчества.
    patrs = [w for w in words if _is_patronymic(w)]

    # 3. Канон: ровно одно отчество, длина 3, оно на позиции 2 (третье слово).
    if len(patrs) == 1 and len(words) == 3 and words.index(patrs[0]) == 2:
        return {
            "last_name": words[0],
            "first_name": words[1],
            "middle_name": patrs[0],
            "name_note": note,
            "ambiguous": False,
        }

    result = _empty_result()
    result["name_note"] = note

    if patrs:
        # 4. Аномалия порядка (отчество не на 3-й позиции или слов != 3).
        result["middle_name"] = patrs[0]
        if len(patrs) > 1:
            # Два и более «отчеств» — разбор неоднозначен; остальные слова —
            # как при отсутствии отчества.
            result["ambiguous"] = True
            others = words[1:]
            surnames = [w for w in others if _is_surname_like(w)]
            if surnames:
                result["last_name"] = surnames[0]
                rem = [w for w in others if w != surnames[0]]
            else:
                result["last_name"] = others[0]
                rem = others[1:]
            result["first_name"] = rem[0] if rem else ""
            if len(others) > 2:
                result["ambiguous"] = True
            return result
        others = [w for w in words if w != patrs[0]]
        surnames = [w for w in others if _is_surname_like(w)]
        if len(surnames) == 1:
            result["last_name"] = surnames[0]
            rem = [w for w in others if w != surnames[0]]
            if len(rem) == 1:
                result["first_name"] = rem[0]  # однозначный разбор аномалии
            else:
                result["first_name"] = rem[0] if rem else ""
                result["ambiguous"] = True  # >1 слова вне отчества/фамилии
            return result
        if len(surnames) > 1:
            # Несколько фамилий — best guess: самое левое surname-like → last.
            result["last_name"] = surnames[0]
            rem = [w for w in others if w != surnames[0]]
            result["first_name"] = rem[0] if rem else ""
            result["ambiguous"] = True
            return result
        # Нет surname-like слов: best guess по позиции.
        if len(others) == 1:
            result["first_name"] = others[0]  # «Иванович Пётр» → first
        elif others:
            result["last_name"] = others[0]
            result["first_name"] = others[1]
            result["ambiguous"] = True
        return result

    # 5. Без отчества.
    surnames = [w for w in words if _is_surname_like(w)]
    if len(words) == 1:
        result["first_name"] = words[0]  # «Глеб»
        return result
    if len(surnames) == 1:
        result["last_name"] = surnames[0]
        rem = [w for w in words if w != surnames[0]]
        if len(words) == 2:
            result["first_name"] = rem[0]  # «Смирнов Фёдор» / «Пётр Соколов»
        else:
            # 3+ слов без отчества: best guess — первое НЕ-фамилия слово.
            result["first_name"] = rem[0] if rem else ""
            result["ambiguous"] = True
        return result
    # Ни одного или два+ surname-like → best guess w0=last + ambiguous.
    result["last_name"] = words[0]
    if len(words) >= 2:
        result["first_name"] = words[1]
    result["ambiguous"] = True
    return result


def join_person_name(last_name: str, first_name: str, middle_name: str, name_note: str) -> str:
    """Поля → display-строка name: «Фамилия Имя Отчество (note)».

    Части склеиваются через один пробел, stripped; пустые части (и пробельные)
    пропускаются. Если база пуста, а note есть — name = сама note
    («(урожд. Мельникова)»), legacy-строка не сохраняется. Точный roundtrip для
    канонических записей: parse → join воспроизводит исходную строку посимвольно.
    """
    base = " ".join(
        s.strip() for s in (last_name, first_name, middle_name) if s and s.strip()
    )
    return " ".join(s for s in (base, (name_note or "").strip()) if s)
