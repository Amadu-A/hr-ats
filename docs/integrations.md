<!-- docs/integrations.md -->
# Настройка интеграций

Все прикладные настройки — `/integrations/`, доступ только с `configure`.
В таблице доступны включение, сохранение, фоновая проверка, время и код результата.
Пустой пароль сохраняет прежний; очистка подтверждается отдельным checkbox.
Credentials хранятся зашифрованными. Расширение сетевого allowlist и shared endpoints
не допускается из формы. OAuth использует одноразовый session-bound state с TTL 10 минут.

| Интеграция | Что заполнить | Что выполняется |
|---|---|---|
| SMTP | login/password, from, test recipient; SSL/TLS 465 или STARTTLS | Реальный login/NOOP и синтетическое письмо; приглашения, тестовые, офферы и напоминания через outbox |
| Docling | API key | Локальная конвертация и OCR при отсутствии нативного текста; проверка синтетическим PDF |
| VLM | Не требует API key | Только локальный логический `shared-vlm`; JSON schema, цитаты и предложения для HR |
| Embedding | Не требует API key | Векторы названий должностей в PostgreSQL, без рейтинга кандидатов |
| ASR | Проверенная локальная CPU-модель, основание обработки записи | Проектный faster-whisper worker; транскрипт и новые вопросы на подтверждение |
| HH | Client ID/Secret, callback; авторизация работодателя | Официальный OAuth, refresh, привязка external vacancy ID, пагинация откликов, дедупликация и чат |
| Google Calendar | Client ID/Secret, callback, OAuth и calendar ID | Стабильный ID события, создание/обновление/отмена; минимальные сведения |
| Яндекс Календарь | Login, пароль приложения и calendar ID | CalDAV на фиксированном домене; стабильный UID события |
| Контур.Фокус | Разрешённый API URL/key и подтверждённый контракт физлиц | При отсутствии контракта API блокирован; ручной PDF использует те же семь групп фактов |
| 1С | URL/login/password и согласованный кадровый HTTP-контракт | Кадровые события сохраняются durable; до контракта состояние blocked, вымышленные payload не отправляются |

Тестовый SMTP-режим включён по умолчанию. Все envelope recipients и To заменяются
тестовым адресом; CC/BCC не создаются. «Отправлено» появляется только после приёма
SMTP. При timeout/обрыве во время отправки состояние uncertain: перед ручным повтором
нужна проверка журнала SMTP. IMAP и автоматического чтения ответов нет.

Официальные контракты проверены при реализации:
[HH OpenAPI](https://api.hh.ru/openapi/redoc) — token endpoint `https://api.hh.ru/token`,
современные `/common/chats/...`; URL действий/коллекций берутся из ответа API.
[Google OAuth](https://developers.google.com/identity/protocols/oauth2/web-server),
[Google Calendar events](https://developers.google.com/workspace/calendar/api/v3/reference/events),
[CalDAV](https://caldav.readthedocs.io/v2.1.1/caldav/collection.html),
[Docling usage](https://github.com/docling-project/docling-serve/blob/main/docs/usage.md).
Фактическая схема shared Docling проверяется через его OpenAPI; multipart `/v1/convert/file`
использует `X-Api-Key`. Внешние токены и документы не передаются внешним AI API.
Для русского OCR baseline задаёт существующий CPU preset `tesseract` и языки
`iso:ru,iso:en`; сервер должен иметь `rus` и `eng` в `tesseract --list-langs`.
Это параметры конкретного запроса. Shared-модели и настройки контейнера не изменяются.
Коды `iso:` соответствуют [действующему контракту языков Docling](https://github.com/docling-project/docling/blob/main/docs/concepts/OCR.md).

HH и Google требуют зарегистрированного callback `/oauth/hh/` и
`/oauth/google_calendar/` на согласованном адресе приложения; домен должен входить
в доверенные Django origins. Для Google корпоративный OAuth обычно требует HTTPS
и настройки consent screen; отсутствие этих реквизитов не заменяется фиктивным успехом.
1С и Контур.Фокус API невозможно проверить без фактического кадрового/физлица-контракта.
Контракт номенклатуры другой системы не является кадровым API.

ASR использует собственный volume `/models`, CPU int8, один consumer и четыре CPU-потока.
Источник и точный commit весов задаются в `.env.example`; при запуске в UI/worker веса
не скачиваются. Подготовка сохраняет `quality.json` с реальным временем и WER русской
синтетической записи. Это smoke-тест, качество записей настоящих интервью измеряется
отдельно на материале с разрешённой обработкой. Ограничение `av<19` совместимо с
опубликованным faster-whisper 1.2.x: [изменение API PyAV](https://github.com/SYSTRAN/faster-whisper/issues/1492).
В runtime передаются только локальный путь модели и CPU-параметры.

Шаблоны писем в справочнике выбираются по имени события `assignment`, `offer`,
`interview`, `welcome`; поддерживаются `{{full_name}}` и `{{body}}`.
Пользовательский HTML и шаблонный Python-код не исполняются.
Чат HH загружает до 50 сообщений за запрос, поддерживает предыдущую страницу и
показывает только действия, разрешённые текущим ответом API; отправку подтверждает HR.
