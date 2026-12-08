# src/infrastructure/imports.py
"""Чтение Excel и векторных организационных PDF без передачи персональных данных наружу."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict
from io import BytesIO

from openpyxl import Workbook, load_workbook
from pypdf import PdfReader

from domain.common import BusinessError


def stable_key(kind: str, value: str) -> str:
    """Ключ источника не раскрывает ФИО и не объединяет однофамильцев."""
    return "org:" + kind + ":" + hashlib.sha256(value.encode()).hexdigest()[:32]


PROFILE_COLUMNS = {
    "Обязанности": "duties",
    "Требования": "requirements",
    "Приветствуется": "welcome",
    "Условия": "terms",
    "График": "schedule",
    "Место работы": "location",
}


def profile_template() -> bytes:
    """Возвращает обычную таблицу профиля для заполнения HR."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Профиль"
    sheet.append(list(PROFILE_COLUMNS))
    for cell in sheet[1]:
        sheet.column_dimensions[cell.column_letter].width = 36
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def read_workbook(content: bytes) -> list[dict]:
    """Читает нормализованный шаблон kind/external_key/values, не исполняя формулы Excel."""
    try:
        import zipfile

        with zipfile.ZipFile(BytesIO(content)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                raise BusinessError("excel_size", "Превышен допустимый размер распакованной книги.")
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=False)
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
        if rows and rows[0][0] in PROFILE_COLUMNS:
            header = rows[0]
            values = [row for row in rows[1:] if any(row)]
            if (
                len(values) != 1
                or any(k not in PROFILE_COLUMNS for k in header)
                or len(set(header)) != len(header)
            ):
                raise BusinessError(
                    "excel_profile", "Заполните одну строку под заголовками шаблона профиля."
                )
            if any(str(v).startswith("=") for v in values[0] if v is not None):
                raise BusinessError("excel_formula", "Введите текст профиля без формул.")
            profile = {
                PROFILE_COLUMNS[k]: str(v)
                for k, v in zip(header, values[0], strict=True)
                if v is not None
            }
            workbook.close()
            return [{"kind": "positions", "values": {"profile": profile}}]
        if not rows or tuple(rows[0][:3]) != ("kind", "external_key", "values_json"):
            raise ValueError
        result = []
        for index, row in enumerate(rows[1:], 2):
            if not any(row):
                continue
            if any(isinstance(value, str) and value.startswith("=") for value in row):
                raise BusinessError(
                    "excel_formula", f"Строка {index}: формулы в импортируемых значениях запрещены."
                )
            values = json.loads(row[2] or "{}")
            if not isinstance(values, dict):
                raise ValueError
            values["external_key"] = str(row[1])
            result.append({"kind": str(row[0]), "values": values})
            if len(result) > 10000:
                raise BusinessError(
                    "import_limit", "В одном файле допускается не более 10000 строк."
                )
        workbook.close()
        return result
    except BusinessError:
        raise
    except Exception:
        raise BusinessError(
            "excel_format", "Некорректный Excel. Проверьте заголовки и заполните скачанный шаблон."
        ) from None


def workbook_template() -> bytes:
    """Создаёт синтетический шаблон, пригодный для всех справочников и маршрутов должностей."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Импорт"
    sheet.append(["kind", "external_key", "values_json"])
    sheet.append(["units", "synthetic-unit", '{"name":"Синтетический отдел"}'])
    sheet.append(
        [
            "positions",
            "synthetic-position",
            '{"name":"Тестовая должность","unit_key":"synthetic-unit","profile":{},"route":[]}',
        ]
    )
    sheet.column_dimensions["A"].width = 22
    sheet.column_dimensions["B"].width = 30
    sheet.column_dimensions["C"].width = 100
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


class OrganizationPDFReader:
    """Разбирает прямоугольные узлы и направленные линии исходной векторной схемы."""

    def read(self, content: bytes) -> dict:
        """Возвращает нормализованные строки и неоднозначности для предварительной проверки."""
        try:
            reader = PdfReader(BytesIO(content))
            if len(reader.pages) != 1:
                raise BusinessError(
                    "org_pdf_pages",
                    "Автоматический импорт поддерживает одностраничную векторную схему; для другого формата используйте Excel.",
                )
            boxes, texts, paths = self._geometry(reader.pages[0])
            nodes = self._nodes(boxes, texts)
            parents, ambiguous = self._parents(nodes, paths)
            rows = self._rows(nodes, parents)
            names = defaultdict(list)
            for index, node in enumerate(nodes):
                if node["person"]:
                    names[node["person"]].append(index)
            return {
                "rows": rows,
                "nodes": len(nodes),
                "ambiguous": ambiguous
                + [
                    {"reason": "Одинаковое имя в разных узлах не объединено", "nodes": indices}
                    for indices in names.values()
                    if len(indices) > 1
                ],
                "source": "Имена структурных узлов сохранены по подписям руководящих должностей; названия отсутствующих отделов не выдумываются.",
            }
        except BusinessError:
            raise
        except Exception:
            raise BusinessError(
                "org_pdf_invalid",
                "Не удалось разобрать векторную схему PDF. Используйте предварительно проверенный Excel.",
            ) from None

    def _geometry(self, page) -> tuple[list, list, list]:
        """Извлекает текст Unicode и геометрию PDF с устранением повторной отрисовки."""
        height, boxes, texts, paths, current = float(page.mediabox.height), set(), {}, [], []

        def point(x, y, matrix):
            """Переводит PDF координаты в систему с началом сверху слева."""
            return (
                round(float(x) * matrix[0] + float(y) * matrix[2] + matrix[4], 2),
                round(height - (float(x) * matrix[1] + float(y) * matrix[3] + matrix[5]), 2),
            )

        def text_visitor(text, cm, tm, font, size):
            """Сохраняет уникальный текстовый фрагмент в фактической позиции."""
            if text.strip():
                x, y = point(tm[4], tm[5], cm)
                texts[(x, y, text.strip())] = (x, y, text.strip())

        def operand(op, args, cm, tm):
            """Собирает только прямоугольники и открытые линейные connectors."""
            nonlocal current
            if op == b"re":
                x, y, width, size = [float(value) for value in args]
                if 35 < abs(width) < 400 and 18 < abs(size) < 100:
                    a, b = point(x, y, cm), point(x + width, y + size, cm)
                    boxes.add((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])))
                current = []
            elif op == b"m":
                current = [point(args[0], args[1], cm)]
            elif op == b"l":
                current.append(point(args[0], args[1], cm))
            elif op in (b"S", b"s"):
                if len(current) >= 2 and current[0] != current[-1] and op == b"S":
                    paths.append(current)
                current = []
            elif op in (b"f", b"f*", b"B", b"b", b"n", b"h"):
                current = []

        page.extract_text(visitor_text=text_visitor, visitor_operand_before=operand)
        return sorted(boxes, key=lambda box: (box[1], box[0])), list(texts.values()), paths

    def _nodes(self, boxes: list, texts: list) -> list[dict]:
        """Восстанавливает подписи внутри прямоугольников, сохраняя неопределённые имена пустыми."""
        nodes = []
        for box in boxes:
            fragments = [
                item
                for item in texts
                if box[0] <= item[0] <= box[2] and box[1] <= item[1] <= box[3]
            ]
            lines = defaultdict(list)
            for x, y, text in fragments:
                lines[round(y)].append((x, text))
            ordered = [
                (y, re.sub(r"\s*-\s*", "-", " ".join(text for _, text in sorted(parts))))
                for y, parts in sorted(lines.items())
            ]
            if not ordered:
                continue
            person_lines = [
                (y, text)
                for y, text in ordered
                if y - box[1] > 20
                and (
                    re.search(r"[А-ЯЁ]\s*\.\s*[А-ЯЁ]\s*\.", text)
                    or re.fullmatch(r"[А-ЯЁ][а-яё]+ [А-ЯЁ][а-яё]+", text)
                )
            ]
            person = " ".join(text for _, text in person_lines).strip().rstrip("*").strip()
            title = " ".join(text for y, text in ordered if (y, text) not in person_lines).strip()
            if title and title != "НЕОТЕРМ":
                nodes.append({"box": box, "title": title, "person": person})
        if not nodes:
            raise BusinessError("org_pdf_empty", "В PDF не найдены текстовые организационные узлы.")
        return nodes

    def _parents(self, nodes: list[dict], paths: list) -> tuple[dict, list]:
        """Прослеживает connectors назад до границы единственного родителя; не угадывает по близости."""

        def boundary(point, box, tolerance=6.5):
            """Проверяет контакт конца линии с рамкой организационного узла."""
            x, y = point
            return (
                box[0] - tolerance <= x <= box[2] + tolerance
                and box[1] - tolerance <= y <= box[3] + tolerance
                and min(abs(x - box[0]), abs(x - box[2]), abs(y - box[1]), abs(y - box[3]))
                < tolerance
            )

        def on_segment(point, a, b):
            """Находит Т-образное соединение с ранее начатой линией."""
            return abs(math.dist(a, point) + math.dist(point, b) - math.dist(a, b)) < 0.7

        parents, ambiguous = {}, []
        for index, node in enumerate(nodes):
            incoming = [
                path
                for path in paths
                if boundary(path[-1], node["box"]) and not boundary(path[0], node["box"])
            ]
            found, queue, visited = set(), [path[0] for path in incoming], set()
            while queue and len(visited) < 1000:
                position = queue.pop()
                if position in visited:
                    continue
                visited.add(position)
                matches = [
                    other
                    for other, item in enumerate(nodes)
                    if other != index and boundary(position, item["box"])
                ]
                if matches:
                    found.update(matches)
                    continue
                for path in paths:
                    if math.dist(position, path[0]) < 0.3:
                        continue
                    if any(
                        on_segment(position, a, b) for a, b in zip(path, path[1:], strict=False)
                    ):
                        queue.append(path[0])
            if len(found) == 1:
                parents[index] = found.pop()
            elif index != 0:
                ambiguous.append(
                    {
                        "node": index,
                        "title": node["title"],
                        "reason": "Линия не даёт однозначного родителя"
                        if incoming
                        else "Нет подтверждённого входящего connector",
                        "possible_parents": sorted(found),
                        "possible_parent_titles": [
                            nodes[parent]["title"] for parent in sorted(found)
                        ],
                    }
                )
        return parents, ambiguous

    def _rows(self, nodes: list[dict], parents: dict) -> list[dict]:
        """Сохраняет управленческие узлы как подразделения с дословными названиями из схемы."""
        leaders = set(parents.values()) | {
            index
            for index, node in enumerate(nodes)
            if index == 0
            or re.search(r"руководитель|директор|начальник|главный бухгалтер", node["title"], re.I)
        }
        keys = {index: stable_key("node", str(nodes[index]["box"])) for index in range(len(nodes))}
        rows, emitted = [], set()

        def unit(index, seen=None):
            """Эмитирует родителя прежде потомка и обнаруживает цикл исходной схемы."""
            seen = set() if seen is None else seen
            if index in emitted:
                return
            if index in seen:
                raise BusinessError("org_pdf_cycle", "В схеме обнаружен цикл connectors.")
            seen.add(index)
            parent = parents.get(index)
            while parent is not None and parent not in leaders:
                parent = parents.get(parent)
            if parent is not None:
                unit(parent, seen)
            values = {"external_key": keys[index], "name": nodes[index]["title"]}
            if nodes[index]["person"]:
                values["manager_key"] = stable_key("employee", keys[index])
            if parent is not None:
                values["parent_key"] = keys[parent]
            rows.append({"kind": "units", "values": values})
            emitted.add(index)

        for index in sorted(leaders):
            unit(index)
        positions = set()
        for index, node in enumerate(nodes):
            leader = index if index in leaders else parents.get(index)
            position_key = stable_key(
                "position", keys[leader if leader is not None else index] + node["title"]
            )
            unit_values = {"unit_key": keys[leader]} if leader is not None else {"unit_id": None}
            if position_key not in positions:
                rows.append(
                    {
                        "kind": "positions",
                        "values": {
                            "external_key": position_key,
                            "name": node["title"],
                            **unit_values,
                        },
                    }
                )
                positions.add(position_key)
            if node["person"]:
                rows.append(
                    {
                        "kind": "employees",
                        "values": {
                            "external_key": stable_key("employee", keys[index]),
                            "full_name": node["person"],
                            **unit_values,
                            "position_key": position_key,
                        },
                    }
                )
        return rows
