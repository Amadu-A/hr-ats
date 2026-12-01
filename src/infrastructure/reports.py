# src/infrastructure/reports.py
"""Формирование русскоязычных офферов и карточек согласования без исполнения шаблонного кода."""

from __future__ import annotations

from html import escape
from io import BytesIO

from docx import Document
from openpyxl import Workbook
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from domain.common import BusinessError

OFFER_LABELS = {
    "full_name": "Кандидат",
    "title": "Должность",
    "unit": "Подразделение",
    "manager": "Руководитель",
    "manager_genitive": "ФИО руководителя в родительном падеже",
    "manager_phone": "Телефон руководителя",
    "office": "Место работы",
    "schedule": "График",
    "start_date": "Дата выхода",
    "salary_probation": "Оклад на испытательном сроке, руб.",
    "salary_after": "Оклад после испытательного срока, руб.",
    "summary": "Подтверждённая фактическая сводка",
}


class ReportRenderer:
    """Выдаёт DOCX/XLSX/PDF из уже проверенного application DTO."""

    def __init__(self, font_path: str):
        """Использует локальный шрифт с кириллицей; внешние ресурсы не загружаются."""
        self.font_path = font_path

    def offer(self, data: dict, format_name: str, template: str = "") -> bytes:
        """Формирует редактируемое предложение с одной зафиксированной версией условий."""
        rows = [(label, str(data.get(key, ""))) for key, label in OFFER_LABELS.items()]
        if template:
            for key in OFFER_LABELS:
                template = template.replace("{{" + key + "}}", str(data.get(key, "")))
            rows.insert(0, ("Текст предложения", template))
        return self.render("Предложение о работе · Нео-Терм", rows, format_name)

    def render(self, title: str, rows: list[tuple[str, str]], format_name: str) -> bytes:
        """Сохраняет переносы длинного текста; формулы Excel экранируются как текст."""
        stream = BytesIO()
        if format_name == "docx":
            document = Document()
            document.add_heading(title, 0)
            table = document.add_table(rows=0, cols=2)
            table.style = "Light Shading Accent 1"
            for label, value in rows:
                cells = table.add_row().cells
                cells[0].text, cells[1].text = label, value
            document.save(stream)
        elif format_name == "xlsx":
            workbook = Workbook()
            sheet = workbook.active
            sheet.title = "Документ"
            sheet.append([title])
            for label, value in rows:
                sheet.append(
                    [label, "'" + value if value.startswith(("=", "+", "-", "@")) else value]
                )
            sheet.column_dimensions["A"].width, sheet.column_dimensions["B"].width = 42, 90
            from openpyxl.styles import Alignment

            for row in sheet:
                for cell in row:
                    cell.alignment = Alignment(wrap_text=True, vertical="top")
            workbook.save(stream)
        elif format_name == "pdf":
            try:
                if "ATS" not in pdfmetrics.getRegisteredFontNames():
                    pdfmetrics.registerFont(TTFont("ATS", self.font_path))
            except Exception:
                raise BusinessError(
                    "report_font", "Не настроен локальный шрифт PDF с кириллицей.", 503
                ) from None
            style = ParagraphStyle(
                "ATSBody",
                parent=getSampleStyleSheet()["BodyText"],
                fontName="ATS",
                fontSize=9,
                leading=13,
            )
            heading = ParagraphStyle(
                "ATSHeading",
                parent=style,
                fontSize=17,
                leading=23,
                textColor=colors.HexColor("#af2750"),
            )
            table_rows = [
                [
                    Paragraph(escape(label), style),
                    Paragraph(escape(value).replace("\n", "<br/>"), style),
                ]
                for label, value in rows
            ]
            table = Table(
                table_rows or [["", ""]], colWidths=[170, 345], hAlign="LEFT", splitInRow=1
            )
            table.setStyle(
                TableStyle(
                    [
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f5f4f2")),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                        ("TOPPADDING", (0, 0), (-1, -1), 10),
                        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#e2e0db")),
                    ]
                )
            )
            SimpleDocTemplate(
                stream, pagesize=A4, leftMargin=40, rightMargin=40, topMargin=40, bottomMargin=40
            ).build([Paragraph(escape(title), heading), Spacer(1, 18), table])
        else:
            raise BusinessError("export_format", "Поддерживаются DOCX, XLSX и PDF.")
        return stream.getvalue()
