# tests/architecture/test_boundaries.py
"""Проверяет обязательные границы watch-service, документацию и frontend-инварианты ATS."""

import ast
import re
from pathlib import Path

from django.urls import URLPattern, get_resolver

ROOT = Path(__file__).resolve().parents[2]


def test_inner_layers_do_not_depend_on_frameworks():
    """Domain/application не импортируют concrete adapters, ORM, HTTP или Celery."""
    forbidden = (
        "django",
        "rest_framework",
        "celery",
        "httpx",
        "requests",
        "repositories",
        "infrastructure",
        "core.container",
    )
    for directory in ("domain", "application"):
        for path in (ROOT / "src" / directory).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                imports = (
                    [entry.name for entry in node.names]
                    if isinstance(node, ast.Import)
                    else [node.module or ""]
                    if isinstance(node, ast.ImportFrom)
                    else []
                )
                assert not any(name.startswith(forbidden) for name in imports), path
                if isinstance(node, ast.Attribute):
                    assert node.attr not in (
                        "objects",
                        "select_related",
                        "prefetch_related",
                        "select_for_update",
                    ), path


def test_transport_and_workers_have_no_orm():
    """Фреймворк identity разрешён, но SQL/model imports отсутствуют в HTTP и Celery tasks."""
    for directory in ("interface", "workers"):
        for path in (ROOT / "src" / directory).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom):
                    assert not (node.module or "").startswith(
                        ("persistence_app.models", "repositories", "infrastructure")
                    ), path
                if isinstance(node, ast.Attribute):
                    assert node.attr not in ("objects", "select_related", "prefetch_related"), path


def test_project_routes_use_cbv():
    """Все собственные endpoints подключены как class-based views."""
    for pattern in get_resolver().url_patterns:
        if isinstance(pattern, URLPattern):
            assert getattr(pattern.callback, "view_class", None), pattern


def test_russian_source_documentation():
    """Каждый Python module/class/function проекта имеет русскую документацию."""
    for path in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert path.read_text(encoding="utf-8").startswith(
            "# " + path.relative_to(ROOT).as_posix()
        ), path
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                assert re.search("[А-Яа-яЁё]", ast.get_docstring(node) or ""), (
                    path,
                    getattr(node, "name", "module"),
                )


def test_frontend_has_separate_safe_scripts_and_styles():
    """HTML не содержит inline обработчиков/стилей, JS не использует raw innerHTML."""
    for path in (ROOT / "templates").rglob("*.html"):
        content = path.read_text(encoding="utf-8")
        assert not re.search(r"\son\w+\s*=", content, re.I), path
        assert "<style" not in content and " style=" not in content, path
        for tag in re.findall(r"<script\b[^>]*>", content):
            assert "src=" in tag and "defer" in tag, path
    for path in (ROOT / "static/js").rglob("*.js"):
        assert ".innerHTML" not in path.read_text(encoding="utf-8"), path
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    assert "driver: nvidia" not in compose and "device_ids" not in compose
    assert "shared-vlm:" not in compose and "rabbitmq:" not in compose
