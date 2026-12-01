<!-- README.md -->
# HR ATS · Нео-Терм

Внутренняя система подбора: заявки и Kanban-доска, анкеты, интервью и оценки,
последовательные согласования, тестовые задания, офферы, резерв, стажировка,
IT-заявки, онбординг и испытательный срок. Решения о найме принимает человек.
Интерфейс — Django Templates по `renders/neo_term_v12.html`; отдельные CSS/JS,
локальные шрифты. Пользователей и права назначает администратор.

`src/domain` — правила; `application` — операции и порты; `repositories` — ORM;
`persistence_app` / `accounts_app` — модели и миграции; `interface` — CBV/REST;
`infrastructure` — интеграции; `workers` — Celery; `core/container.py` — сборка.

В `.env` нужны `DJANGO_SECRET_KEY`, `POSTGRES_PASSWORD`, `RABBITMQ_PASSWORD`,
`INTEGRATION_CREDENTIALS_KEY`. При первом запуске отсутствующие собственные
секреты генерируются автоматически. При наличии БД/учётной записи потерянные
ключи необходимо восстановить: bootstrap не меняет существующие пароли.
Все поддерживаемые параметры и безопасные defaults — в `.env.example`.

Credentials интеграций можно задать в `.env` только для первоначального импорта
или в `/integrations/`: SMTP password, Docling API key, HH/Google OAuth credentials,
пароль приложения Яндекс Календаря, реквизиты 1С/Контур.Фокуса. После первого импорта
источником прикладных настроек является PostgreSQL. Повторный запуск их не сбрасывает.
Секреты шифруются Fernet и не возвращаются в формы/API. Сохраняйте внешний ключ
шифрования отдельно от БД. Тестовый режим SMTP заменяет всех адресатов тестовым ящиком.

На согласованном Docker host с существующей `ai-shared` и shared RabbitMQ:

```bash
bash scripts/up.sh
docker compose exec web python manage.py createsuperuser
```

Скрипт проверяет ресурсы, собственный RabbitMQ user/vhost `hr-ats`, миграции,
bootstrap и HTTP readiness; запускает только контейнеры этого проекта.
Внешний IP/порт и HTTPS согласуются до публикации. Безопасный baseline — loopback;
для HTTP-тестирования отдельно согласуются cookies и адреса Django. БД и файлы приватные.
up.sh подготавливает собственные CPU-веса ASR зафиксированной версии и выполняет русский
синтетический smoke-тест; shared GPU не используется. Справочники и реальные профили
загружаются отдельно; демонстрационные кандидаты в рабочую БД не добавляются.

Windows: `./ops/check-quality.ps1`. Если Windows PowerShell запрещает локальные
скрипты, запустите тот же файл командой
`powershell -ExecutionPolicy Bypass -File ./ops/check-quality.ps1`.
Linux, включая PostgreSQL и Chromium: `bash scripts/test.sh`.
Команды показывают логи; для внутренних прогонов можно явно перенаправить их в `.tmp/logs/`.
В Windows временные каталоги pytest и его кэш разделены по SID пользователя;
загруженные тестовые документы изолированы для каждого теста. Это позволяет
запускать проверку владельцу проекта и Codex без конфликта прав на приватные файлы.

Подробнее: [архитектура и контракты](docs/architecture.md),
[эксплуатация, импорт и восстановление](docs/operations.md),
[интеграции](docs/integrations.md).
