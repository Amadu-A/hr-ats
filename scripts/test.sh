#!/usr/bin/env bash
# scripts/test.sh
# Единая Linux-проверка: lint, PostgreSQL, архитектура и браузер в изолированных ресурсах.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
mkdir -p .tmp/temp .tmp/logs .tmp/reports .tmp/coverage .tmp/browser
export PYTHONPYCACHEPREFIX="$PWD/.tmp/pycache"
export UV_CACHE_DIR="$PWD/.tmp/uv-cache"
export UV_PROJECT_ENVIRONMENT="$PWD/.tmp/venv"
export TMPDIR="$PWD/.tmp/temp"
export DJANGO_SETTINGS_MODULE=config.testing
export PYTHONIOENCODING=utf-8
if [[ "${1:-}" == --inside ]]; then
  ruff check .
  ruff format --check .
  python manage.py check
  python manage.py makemigrations --check --dry-run
  pytest -q --junitxml=.tmp/reports/linux-tests.xml
  exit 0
fi
# Только синтетические значения для интерполяции, реальные credentials тестам не передаются.
export DJANGO_SECRET_KEY=synthetic-testing-only
export POSTGRES_PASSWORD=isolated-tests-only
export RABBITMQ_PASSWORD=isolated-tests-only
export INTEGRATION_CREDENTIALS_KEY=c3ludGhldGljLXRlc3RzLWtleS0wMDAwMDAwMDAwMDA=
compose=(docker compose --env-file .env.example --profile tests)
"${compose[@]}" build tests
"${compose[@]}" up -d --wait --wait-timeout 120 test-postgres
# Только тестовые подпапки; рабочие данные и контейнеры не затрагиваются.
chmod 777 .tmp/reports .tmp/browser
"${compose[@]}" run --rm --no-deps tests
if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then git diff --check; git diff --cached --check; fi
