# Dockerfile
# Общий CPU-образ ATS, отдельные стадии ops/testing/asr и изолированный backup без shared runtimes.
FROM python:3.12-slim-bookworm AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.11.26 /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONPATH=/app/src PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_CACHE_DIR=/app/.tmp/uv-cache UV_PROJECT_ENVIRONMENT=/app/.tmp/venv PATH=/app/.tmp/venv/bin:$PATH TMPDIR=/app/.tmp/temp HF_HOME=/app/.tmp/hf-cache
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core ffmpeg libgomp1 ca-certificates && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock .env.example ./
RUN uv sync --frozen --no-dev
RUN mkdir -p .tmp/temp .tmp/reports private-media && useradd --uid 10001 --create-home ats

FROM dependencies AS base
COPY src ./src
COPY templates ./templates
COPY static ./static
COPY manage.py ./
RUN mkdir -p .tmp/temp .tmp/reports private-media && APP_ENV=testing DJANGO_SECRET_KEY=build-time-placeholder DATABASE_ENGINE=sqlite python manage.py collectstatic --noinput
RUN chmod -R a+rX src templates static && chmod a+r manage.py .env.example pyproject.toml uv.lock && chown -R ats:ats /app
USER ats
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--threads", "4", "--timeout", "180", "--access-logfile", "-", "--access-logformat", "%(h)s %(m)s %(U)s %(s)s %(L)s"]

FROM base AS ops
ENTRYPOINT ["python", "-m", "core.bootstrap"]

FROM base AS asr
USER root
RUN apt-get update && apt-get install -y --no-install-recommends espeak-ng && rm -rf /var/lib/apt/lists/* && uv sync --frozen --no-dev --extra asr && chown -R ats:ats /app
USER ats
CMD ["celery", "-A", "workers.celery_app", "worker", "--loglevel=INFO", "--concurrency=1", "--hostname=asr@%h", "-Q", "hr-ats.asr", "--soft-time-limit=14400", "--time-limit=14700"]

FROM dependencies AS testing
USER root
ENV PLAYWRIGHT_BROWSERS_PATH=/app/.tmp/playwright
RUN uv sync --frozen
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && uv run --no-sync playwright install --with-deps --no-shell chromium && rm -rf /var/lib/apt/lists/*
COPY src ./src
COPY templates ./templates
COPY static ./static
COPY manage.py ./
COPY tests ./tests
COPY ops ./ops
COPY scripts ./scripts
COPY renders ./renders
COPY compose.yaml .gitignore Dockerfile ./
RUN chown -R ats:ats /app
USER ats
CMD ["bash", "scripts/test.sh", "--inside"]

FROM postgres:17.11-bookworm AS backup
COPY scripts/backup.sh /usr/local/bin/hr-ats-backup
ENTRYPOINT ["bash", "/usr/local/bin/hr-ats-backup"]
