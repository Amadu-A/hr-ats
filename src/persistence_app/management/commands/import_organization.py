# src/persistence_app/management/commands/import_organization.py
"""Воспроизводимый импорт организационной схемы через единый application use case."""

from __future__ import annotations

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from core import container
from domain.common import Actor, BusinessError
from infrastructure.imports import OrganizationPDFReader, read_workbook


class Command(BaseCommand):
    """По умолчанию только предварительный просмотр; запись включается явным --apply."""

    help = "Импорт PDF, XLSX или нормализованного JSON с предварительным просмотром"

    def add_arguments(self, parser):
        """Разделяет просмотр, применение и явную перезапись конфликтующих записей."""
        parser.add_argument("source")
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--overwrite", action="store_true")
        parser.add_argument("--report", default=".tmp/reports/organization-import.json")

    def handle(self, *args, **options):
        """Сохраняет персональный подробный отчёт только в закрытой .tmp, выводит агрегаты."""
        path, actor = Path(options["source"]), Actor("", admin=True)
        report_path = Path(options["report"]).resolve()
        if not report_path.is_relative_to((container.ROOT / ".tmp").resolve()):
            raise CommandError("Отчёт должен находиться внутри .tmp/")
        try:
            if path.suffix.lower() == ".pdf":
                source = OrganizationPDFReader().read(path.read_bytes())
                rows = source["rows"]
            elif path.suffix.lower() == ".xlsx":
                source, rows = {}, read_workbook(path.read_bytes())
            else:
                source = json.loads(path.read_text(encoding="utf-8"))
                rows = source["rows"] if isinstance(source, dict) else source
            # CLI — уполномоченная операторская операция без создания фиктивной учётной записи.
            actor = Actor(None, admin=True)
            report = container.directory_service().import_rows(
                actor, rows, apply=options["apply"], overwrite=options["overwrite"]
            )
            report.update(
                source_notes=source.get("source", "") if isinstance(source, dict) else "",
                ambiguities=source.get("ambiguous", []) if isinstance(source, dict) else [],
            )
            report_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            report_path.chmod(0o600)
            self.stdout.write(
                json.dumps(
                    {key: report[key] for key in ("created", "updated", "skipped", "applied")},
                    ensure_ascii=False,
                )
            )
            self.stdout.write(
                f"Конфликтов: {len(report['conflicts'])}; неоднозначностей источника: {len(report['ambiguities'])}; отчёт: {report_path.relative_to(container.ROOT)}"
            )
        except BusinessError as error:
            raise CommandError(error.message) from None
