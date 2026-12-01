<!-- docs/operations.md -->
# Запуск, проверка и восстановление

Основные команды из корня: `bash scripts/up.sh`, `bash scripts/test.sh`,
`./ops/check-quality.ps1`. Docker/Compose должны быть установлены; запуск не устанавливает
драйверы, не создаёт shared network, не перезапускает shared сервисы и соседние проекты.
Baseline `.env.example` → приватный `.env` → окружение процесса одинаково применяется
Pydantic и Compose. После изменения инфраструктурных параметров нужен повторный up.sh.
Прикладные интеграции применяют настройки БД к новым операциям без restart.

Перед внешней публикацией проверяются docker ps, compose ls и ss; адрес, TLS и
LAN/VPN доступ согласуются с владельцем. DEBUG выключен. Для HTTPS используются
secure cookies и доверенные origins. Временные тестовые credentials не подходят
для предоставления доступа сотрудникам; пароль меняется через штатную админку.

Фактическая готовность:

```bash
docker compose ps
docker compose exec -T web python -c 'import urllib.request; print(urllib.request.urlopen("http://localhost:8000/health/ready",timeout=5).read().decode())'
docker compose logs --tail=100 web worker scheduler
```

`/health/live` проверяет HTTP-процесс, `/health/ready` — мигрированную БД и private storage.
Отсутствие credentials необязательного API не выключает ручную работу web.
Состояние внешних интеграций проверяется в `/integrations/`; заполненность формы
не является доказательством подключения. `/api/docs/` доступен административному пользователю.

Организационная структура передаётся по SSH в закрытую `.tmp/input/`, вне Git.
PDF-парсер использует Unicode-текст, прямоугольники и направленные connectors;
неясные связи остаются в отчёте, ФИО не дополняются. Структурные узлы называются
дословными подписями управленческих должностей: отсутствующие названия отделов
не выдумываются. Однофамильцы и одноимённые узлы не объединяются автоматически.
Нормализованный Excel доступен в интерфейсе справочников. Preview не меняет БД;
применение и перезапись ручных изменений — отдельные явные действия.

```bash
cat .tmp/input/structure.pdf | docker compose exec -T web python -c 'import sys,pathlib; p=pathlib.Path(".tmp/temp/organization.pdf"); p.write_bytes(sys.stdin.buffer.read()); p.chmod(0o600)'
docker compose exec -T web python manage.py import_organization .tmp/temp/organization.pdf
# После проверки preview — отдельная команда импорта:
docker compose exec -T web python manage.py import_organization .tmp/temp/organization.pdf --apply
# Отдельная команда фактического SQL-отчёта:
docker compose exec -T web python manage.py organization_report
```

Подробный персональный отчёт хранится в контейнере `.tmp/reports/organization-import.json`
с правами 600. В логи выводятся только агрегаты. Повторный импорт не дублирует записи;
конфликтующая ручная правка не перезаписывается без `--overwrite`.

Backup-контейнер ежедневно сохраняет PostgreSQL custom dump и архив private media
в закрытый project volume `hr-ats_backups`, retention 30 дней. Внешний ключ Fernet
необходимо сохранять отдельно в защищённой копии `.env`; без него credentials не восстановить.

```bash
docker compose run --rm --no-deps backup --once
docker compose exec -T backup ls /backups
# Выбрать фактический dump из списка: восстановление проверяется в отдельной временной БД.
docker compose run --rm --no-deps backup --verify /backups/hr-ats-YYYYMMDDTHHMMSS.dump
```

Восстановление рабочих данных выполняется оператором после остановки только ATS
workers/web и проверки выбранного snapshot. Нельзя восстанавливать поверх текущей БД
без согласованного окна. Новая БД для проверки называется `hr_ats_restore_*` и удаляется
после проверки; рабочие БД, volumes и очереди не удаляются.

Перед обновлением up.sh сохраняет старый образ и backup. Если readiness новой версии
не проходит, возвращает старый образ web/worker/scheduler. Автоматического отката
рабочих данных и destructive migration нет; несовместимая миграция требует отдельной
процедуры восстановления snapshot. При первом запуске предыдущей версии ATS нет.
Для обновления исходников — `git pull --ff-only origin main`, затем up.sh и test.sh.

При доступе через SSH-туннель baseline loopback не публикует сервис в LAN:

```powershell
ssh -N -L 8093:127.0.0.1:8093 main@aistation
```

Открыть `http://localhost:8093/`, администрирование — `/admin/`, интеграции — `/integrations/`.
Для LAN/HTTPS перед изменением bind/hosts/origins/cookies необходимо согласовать схему.

На aistation согласована HTTP-публикация `http://192.168.55.3:8093/`.
Серверный `compose.override.yaml` исключён из Git; Compose автоматически применяет
его при `bash scripts/up.sh` и обычных операторских командах. `.env` содержит только
секреты. Значения environment читает существующий Pydantic Settings.
Для этого host override имеет следующее содержимое (требуется Compose >= 2.24.4):

```yaml
# compose.override.yaml
services:
  web:
    ports: !override
      - "192.168.55.3:8093:8000"
    environment:
      DJANGO_ALLOWED_HOSTS: "localhost,127.0.0.1,192.168.55.3"
      DJANGO_CSRF_TRUSTED_ORIGINS: "http://192.168.55.3:8093"
      DJANGO_SECURE_COOKIES: "false"
      DJANGO_SSL_REDIRECT: "false"
```

`!override` заменяет исходную публикацию целиком. После изменения достаточно
`docker compose config --quiet` и
`docker compose up -d --no-build --no-deps --wait web`. Откат этого переключения:
переместить override в закрытую `.tmp/`, повторить ту же команду и открыть
прежний SSH-туннель. БД и shared services не пересоздаются.
Для HTTPS необходимо отдельно настроить TLS, доверенный origin и secure cookies.

Все подключения project volumes используют `nocopy`: backup не меняет владельца
пустого media. Перед запуском короткий init-helper устанавливает права только
корня собственного `hr-ats_media`; runtime web/workers остаётся non-root без capabilities.
Подготовка ASR имеет временный DAC_OVERRIDE для записи весов и удаляется по завершении;
обычный ASR worker работает без capabilities и читает weights volume только read-only.
Первый запуск не содержит предыдущего развёртывания; последующие сохраняют старые
образы web/worker/scheduler/ASR. Ошибка readiness после замены контейнеров запускает
возврат сохранённых образов. Ошибка сборки до замены оставляет старые процессы работать.

Ручной положительный сценарий: создать заявку, взять в подбор, добавить кандидата,
заполнить анкету, завершить HR-интервью и сохранить мнение; назначенный участник
выполняет своё согласование с комментарием. Отрицательный сценарий: отправить анкету
с заполнением менее 70% или принять решение чужого шага — операция отклоняется.
В «Новых сотрудниках» доступны назначение поручений, недельная отметка ФРД и история;
IT-пункт завершается только после фактического выполнения IT-заявки.
