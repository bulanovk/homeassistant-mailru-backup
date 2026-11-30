# Mail.ru Cloud Backup — дизайн интеграции для Home Assistant

- **Дата**: 2026-11-30
- **Статус**: черновик на утверждение. Builder-check пройден 2026-11-30, ответы автора внесены. Все «живые гейты» (live acceptance gates) НЕ проверены — их выполняет автор по чеклисту (см. ниже). Ничего не реализовано.
- **Выбранный подход**: чистый WebDAV поверх `aiowebdav2` **0.6.x** (версия, которую пинит core-интеграция `webdav` в HA 2026.6–2026.11). Нативный API cloud.mail.ru сознательно НЕ используется.
- **Поддерживаемые версии**: HA 2026.6.0 – 2026.11.x, `aiowebdav2>=0.6.2,<0.7`. При выходе HA 2026.12 (core переходит на aiowebdav2 1.x) — релиз плагина v0.2 с клиентским слоем под 1.x.
- **Референс архитектуры**: `/wrk/homeassistant-yandex-backup` (кастомная интеграция `yandex_disk_backup`).

## Intent (зачем)

Дать пользователям Home Assistant в РФ провайдер бэкапов в Облаке Mail.ru, устанавливаемый через HACS, с тем же UX и надёжностью, что у yandex-плагина: автоматические и ручные бэкапы, отдельная папка на каждый инстанс HA, полные метаданные бэкапов, reauth/reconfigure, диагностика, RU/EN-локализация.

Почему WebDAV, а не нативный API (решение принято пользователем после исследования):
- WebDAV — официально поддерживаемый Mail.ru способ доступа для сторонних клиентов (`https://webdav.cloud.mail.ru`, help.mail.ru/cloud_web/webdav).
- Нативный API (`api/m1`) неофициальный: регистрация загрузки, создание папок и листинг идут через реверс-инженерный бинарный протокол; публичной документации нет; поддерживаемого Python-клиента нет; свежие баги rclone (листинг >8000 элементов — #10302, 406 на biz.mail.ru-аккаунтах — #9214).
- Core-интеграция `webdav` (HA ≥2025.3) уже явно поддерживает Mail.ru и покрывает все операции бэкапа; наш плагин добавляет фирменный UX, специфичные проверки и мульти-инстансность.

## Goals (проверяемые)

1. Кастомная интеграция `mailru_cloud_backup` (HACS, `custom_components/`), регистрирующая `BackupAgent` в HA: upload / download / list / get / delete.
2. Настройка только через UI (config flow): email + пароль приложения + папка инстанса. Никаких YAML и никаких основных паролей аккаунта.
3. Отдельная папка на каждый инстанс HA (мульти-инстанс на одном аккаунте), предложение имени из `hass.config.location_name` с дедупликацией.
4. Полные метаданные бэкапа в sidecar `.metadata.json`; **формат имён и sidecar совместим с core-интеграцией `webdav`**, чтобы оба клиента видели одни и те же бэкапы в одной папке.
5. Reauth (смена пароля приложения) и reconfigure (смена папки) без потери существующих бэкапов; ничего автоматически не перемещается и не удаляется.
6. Диагностика с редактированием секретов; строки en/ru; тесты с моками (цель покрытия ≥80%, CI-порог как в референсе).
7. Документация: честная граница безопасности + рецепт «отдельный аккаунт» для истинной изоляции (оба сценария поддержаны одним кодом).

## Non-goals и границы безопасности

- **НЕ** клиент нативного API (api/v2, api/m1, бинарный протокол, dispatcher, put-by-hash).
- **НЕ** own retention/rotation/encryption: HA сам управляет retention и шифрованием бэкапов (пароль бэкапа). Плагин только исполняет upload/delete по команде HA.
- **НЕ** серверная папочная изоляция. У Mail.ru нет аналога Яндекс `app_folder`: пароли приложения ограничиваются только сервисом («Полный доступ к Облаку» и т.п.), не папкой (help.mail.ru/mail/security/protection/external). Выделенная папка — **организационная граница, не граница авторизации**: украденный пароль приложения даёт доступ ко всему Облаку аккаунта. Это явно пишется в README и в строках config flow. Запрещено выдавать папку за изоляцию.
- **НЕ** автоматическая миграция данных (из yandex-плагина, из core webdav, между папками). Совместимость формата делает ручное переключение бесшовным, но ничего не копируется автоматически.
- **НЕ** координация между инстансами HA (общая папка двумя инстансами — ответственность пользователя, как в референсе).
- Секреты (пароль приложения) никогда не логируются; в диагностике редактируются. Хранение — в config entry (`.storage/`, plain JSON, как у всех HA-интеграций; не шифруется плагином — честно документировать).

## Constraints (подтверждено исследованием)

| Факт | Источник | Следствие для дизайна |
|---|---|---|
| WebDAV: Basic auth, логин = полный email, пароль = пароль приложения (обязателен с 01.2022) | help.mail.ru/cloud_web/webdav; живой probe 2026-11-30 (401, `Www-Authenticate: basic realm="Dav"`) | Config flow: email + app password. Основной пароль не принимать. |
| PROPPATCH → 501 Not Implemented | home-assistant/core#140153 (исправлено в HA 2025.4 отказом от свойств) | Никогда не вызывать set_property/set_properties. Метаданные — только sidecar-файл. |
| LOCK не поддерживается (davfs2 требует `use_locks 0`) | help.mail.ru/cloud_web/webdav | Не вызывать lock/unlock; DAV class 1. |
| mtime не сохраняется (даты 1970), хешей нет | Far-NetBox#317; rclone webdav docs | Дата бэкапа — только из sidecar; fallback — имя файла/`mtime` сервера, не полагаться. |
| Квота через PROPFIND (RFC 4331) — не подтверждена | нет свидетельств | `client.quota()` пробовать; при отсутствии — preflight места пропускается (не ошибка). Живой гейт. |
| Бесплатный тариф: файл ≤2 GiB; имена case-insensitive, часть пунктуации заменяется | rclone.org/mailru | Маппить 413/507 в понятные ошибки; валидация имён папок; документировать лимит. Живой гейт на поведение WebDAV при >2 GiB. |
| Пароль приложения: возможно нужен широкий scope («Почта, Облако, Календарь»); «только Облако/WebDAV» у некоторых клиентов не работал | rclone.org/mailru, AeroFTP#923 (оба могли использовать нативный API, не WebDAV) | Живой гейт: проверить минимальный работающий scope для чистого WebDAV. В UI — инструкция с ссылкой на создание пароля. |
| aiowebdav2 0.6.2 — пин core в HA 2026.6–2026.11; 1.x — только dev (2026.12+), API несовместимы | проверка core по тегам (builder-check) | Зависимость `aiowebdav2>=0.6.2,<0.7`; минимум HA **2026.6.0** (не 2026.3: там core пинит 0.6.1). Наша зависимость совпадает с core-пином → установка не ломает core webdav. |
| Core webdav naming: `suggested_filename(backup)` (оканчивается `.tar`) + `<base>.metadata.json`; индексация по `backup_id` из sidecar (внутренний ID HA) | home-assistant/core webdav/backup.py | Повторить формат 1:1 для совместимости. |
| **Конфликт общей зависимости**: HA 2026.3 пинит `aiowebdav2==0.6.1`, HA 2026.6–2026.11 — `==0.6.2`; 1.x только в dev (будущий 2026.12). Requirements кастомной интеграции ставятся в то же окружение и перекрывают core-пин; API 0.6.x и 1.x несовместимы (`list_files/upload_iter/download_iter/clean` против `list/write/iter_read/delete`) | проверка исходников core по тегам и aiowebdav2 (builder-check 2026-11-30) | Версия клиента и минимум HA — отдельное решение (см. «Решения…»); установка не должна ломать core webdav на поддерживаемых версиях HA. |

## Архитектура

Структура повторяет референс (проверенные паттерны), домен `mailru_cloud_backup`:

```
custom_components/mailru_cloud_backup/
├── __init__.py         # async_setup_entry: клиент в runtime_data, регистрация агентов, listeners
├── backup.py           # MailruCloudBackupAgent + async_get_backup_agents / listener-регистрация
├── config_flow.py      # user (email+пароль+папка), reauth, reconfigure, migration_hint
├── const.py            # DOMAIN, WEBDAV_URL, ключи, таймауты, CHUNK_SIZE, TO_REDACT
├── paths.py            # валидация папки инстанса, resolve_base_path, join_filename (порт из референса)
├── storage.py          # async_ensure_folder (mkdir parents), FolderIsFileError (порт из референса)
├── diagnostics.py      # редактирование пароля
├── manifest.json       # dependencies: ["backup"], requirements: ["aiowebdav2>=0.6.2,<0.7"], version 0.1.0
├── strings.json
├── translations/{en,ru}.json
└── brand/              # иконки (локальный brand, HA ≥2026.3)
```

Клиент: `aiowebdav2` **0.6.x** — тот же API, что использует core webdav в HA 2026.6–2026.11 (`list_files`, `upload_iter`, `download_iter`, `clean`; точные сигнатуры и конструктор — по коду 0.6.2 при реализации). Создание/закрытие — в `async_setup_entry`/`async_unload_entry`; переиспользование сессии HA — если 0.6.x поддерживает, иначе собственная сессия с корректным закрытием (уточнить по коду). **Не использовать API 1.x** (`list/write/iter_read/delete`, `ClientOptions`) — он сломает core webdav на поддерживаемых версиях HA.

Регистрация агентов — как в референсе: `async_get_backup_agents(hass)` + `async_register_backup_agents_listener` в backup.py, уведомление через `entry.async_on_state_change`; платформ нет (`PLATFORMS = []`).

### Операции агента

- **upload**: имя = `suggested_filename(backup)`; путь = `join_filename(base, name)`. Preflight: квота (если 0.6.x и сервер отдают) → `BackupAgentError` при нехватке места с GB в сообщении; если квота недоступна — пропустить. `_ensure_backup_folder()` (создание папок рекурсивно). Стриминг: `await open_stream()` → `upload_iter(path, stream, content_length=backup.size, ...)` (0.6.x; прогресс-колбэк — по наличию в 0.6.x). Затем sidecar `<base>.metadata.json` = `backup.as_dict()` JSON. Верификация: размер удалённого файла (stat/info 0.6.x — уточнить) vs `backup.size` — только warning при расхождении (как в референсе). Инвалидация кэша листинга.
- **download**: resolve по кэшу метаданных → `download_iter(tar_path)` (стриминг, chunk 4 MB, общий таймаут 12 h как в core). `async_download_backup` — обычный async def, возвращающий AsyncIterator (ошибки resolve маппятся до начала стрима — паттерн референса).
- **delete**: удаление tar и sidecar через API 0.6.x (`clean`/delete — уточнить по коду; ошибка sidecar — warning). 404 = уже удалён, не ошибка. **Семантика DELETE у Mail.ru (корзина или безвозвратно) — живой гейт**; в README описать фактическое поведение.
- **list**: `list_files(base)` → фильтр файлов `.tar`/`.tar.gz` → загрузка sidecar (≤4 параллельно, как в core) → `AgentBackup.from_dict`; без sidecar — fallback из имени/стата (protected=False). Кэш 300 с, инвалидация после upload/delete. Папки нет → создать, вернуть `[]`.
- **get**: из кэша/sidecar; неизвестный id → `BackupNotFound`.
- **backup_id**: следуем core webdav — sidecar хранит внутренний `backup_id` HA, индексация по нему; имя файла — `suggested_filename`. (Сознательно ОТЛИЧАЕТСЯ от yandex-плагина, где backup_id = имя файла; приоритет — совместимость с core webdav.)

### Config flow

1. `user`: поля email, app password (password selector), папка инстанса (предложение из `location_name`, дедупликация «Home 2»…). Подсказка со ссылкой на создание пароля приложения (account.mail.ru → Безопасность → Пароли для внешних приложений; scope «Полный доступ к Облаку», минимальный работающий — уточнить живым гейтом). Валидация: `list_files("/")` + создание базовой папки + проба квоты (нефатальна, если доступна в 0.6.x). Ошибки: `invalid_auth` (401/403), `cannot_connect`, `folder_is_file`, `invalid_folder`.
2. `unique_id` = `<email lowercase>:<folder slug>`; `_abort_if_unique_id_configured`.
3. `reauth`: при 401 в операциях → `ConfigEntryAuthFailed` → шаг reauth (повторный ввод пароля для того же email; email не меняется) → валидация → обновление entry.
4. `reconfigure`: смена папки/email → повторная валидация; при смене базового пути — шаг `migration_hint` (плейсхолдеры old_path/new_path, ничего не перемещается), как в референсе.
5. Reconfigure/reauth не проверяют «тот же аккаунт» жёстко (пароль приложения не несёт uid); unique_id по email+папке.

### Маппинг ошибок

| Ситуация | Исключение HA | Сообщение |
|---|---|---|
| 401/403 | `ConfigEntryAuthFailed` (setup) / reauth + `BackupAgentError` (операции) | «Authentication failed. Please reconfigure.» |
| 404 на файл | `BackupAgentError` / `BackupNotFound` (get) | «Backup not found.» |
| 413 | `BackupAgentError` | «File too large for Mail.ru Cloud (free plan limit 2 GiB).» |
| 507 / overquota | `BackupAgentError` | «Insufficient storage on Mail.ru Cloud.» |
| 429, 5xx, таймауты, сетевые | `BackupAgentUnreachableError` | «Cannot connect to Mail.ru Cloud.» |
| Прочие WebDAV-ошибки | `BackupAgentUnreachableError(str(err))` | — |

Точные имена исключений aiowebdav2 (`UnauthorizedError` и др.) уточнить по коду библиотеки при реализации — оставлено билдеру.

### Локализация доступа (решение пользователя)

- **Дефолт (тот же аккаунт)**: пароль приложения с облачным scope + выделенная папка `/Home Assistant Backups/<instance>`. В README и строках flow честно: папка — организационная граница; пароль приложения имеет доступ ко всему Облаку (но не к Почте/Календарю при облачном scope).
- **Рецепт «отдельный аккаунт» (истинная изоляция)**: документация пошагово — создать второй аккаунт Mail.ru только для бэкапов, пароль приложения в нём, настроить плагин на него. Код тот же. Опционально: shared folder с основного аккаунта для видимости бэкапов в основном Облаке — только как заметка в доке, требует живой проверки WebDAV shared folders (не входит в объём реализации).
- Никаких утверждений об изоляции в UI/доке beyond этого.

## Репозиторий и брендинг

- GitHub: `https://github.com/bulanovk/homeassistant-mailru-backup` (guess автора, подтверждён; заменить при расхождении). manifest `documentation`/`issue_tracker` → этот URL.
- Лицензия: MIT (как в референсе).
- Иконки: нейтральное облако (`brand/icon.png`, `icon@2x.png`), без логотипа Mail.ru (товарный знак).
- `hacs.json`: `{"name": "Mail.ru Cloud Backup", "homeassistant": "2026.6.0"}`.

## Тесты и CI

- Обвязка как в референсе: БЕЗ pytest-homeassistant-custom-component; ручные моки `hass`, `ConfigEntry`, клиента aiowebdav2 0.6.x (AsyncMock: list_files/upload_iter/download_iter/clean/mkdir/quota — по фактическому API), autouse-патч `async_get_clientsession`. Загрузчик модулей через importlib (порт conftest референса), Windows-моки fcntl/resource.
- Обязательные тесты: upload (стриминг, content_length, sidecar, preflight quota при наличии/отсутствии, нехватка места), download (resolve, стрим, ошибки до стрима), delete (идемпотентность 404, sidecar warning), list (фильтр, кэш, fallback без sidecar, папки нет), get, config flow (user/reauth/reconfigure/migration_hint, unique_id, ошибки), paths/storage (валидация, FolderIsFileError), diagnostics (redaction), strings (en/ru полнота).
- CI: Python 3.14, black --check, mypy, pylint (errors-only), pytest + coverage (порог как в референсе: --cov-fail-under=55, цель 80%+), HACS-validation workflow.
- venv обязателен (правило проекта).

## Live acceptance gates (release gates — проверить вживую, не предполагать)

**Исполнитель — автор (пользователь)**, по чеклисту из этого раздела. План билдера заканчивается на «реализация + моки-тесты + чеклист гейтов». Тексты UI/README, зависящие от гейтов (минимальный scope пароля, семантика DELETE), — provisional до прохождения. Отклонения от дизайна, меняющие видимое поведение, возвращаются автору; технические детали билдер решает сам.

1. Минимальный работающий scope пароля приложения для чистого WebDAV («Полный доступ к Облаку» против «Почта+Облако+Календарь»; есть ли отдельный WebDAV-scope).
2. `quota()` (RFC 4331) на webdav.cloud.mail.ru: отдаёт ли bytes_total/bytes_used; если нет — зафиксировать отказ preflight.
3. Семантика DELETE: корзина или безвозвратно; видимость удалённого в веб-интерфейсе.
4. Поведение при файле >2 GiB на бесплатном тарифе через WebDAV (413? 507? обрыв?).
5. Имена: кириллица в папке инстанса, case-insensitive коллизии, заменяемая пунктуация в `suggested_filename` (пробелы/точки/подчёркивания — ожидаемо ок, проверить).
6. Стабильность загрузки большого бэкапа (≥1 GiB) и докачки/стриминга скачивания; mtime-поведение.
7. Совместимость с core webdav: бэкап, загруженный нашим плагином, виден/скачивается core-интеграцией webdav в той же папке, и наоборот.
8. Мульти-инстанс: два entry с разными папками на одном аккаунте не конфликтуют.
9. Полнота листинга больших папок через PROPFIND Depth:1 (тысячи файлов): нет ли молчаливой обрезки/пагинации (баг rclone #10302 относится к нативному API, поведение WebDAV не проверено; обрезка опасна для retention).

**Не заявлять «production-tested», пока гейты не пройдены.** Статус гейтов обновляется в этом документе с датами.

## Migration и rollout

- Новая интеграция, миграции данных нет. Пользователи core webdav могут переключиться на плагин, указав ту же папку — формат совместим (гейт 7). Пользователи yandex-плагина: ручное копирование при желании, ничего автоматического.
- Порядок релиза: реализация + моки-тесты + чеклист гейтов (билдер) → локальный HA в Docker с установленным плагином (smoke: загрузка, форма config flow; при наличии тестовых credentials — полный цикл бэкапа, частично закрывает гейты 1–6, 8) → автор выполняет оставшиеся гейты → финализация UI/README → HACS-релиз v0.1.0.
- Откат: удалить entry в UI, затем файлы интеграции; папка в Облаке остаётся (как в core webdav — документировать).

## Решения, принятые мной (билдером), — проверить при чтении

- Домен `mailru_cloud_backup`, HACS-имя «Mail.ru Cloud Backup», версия 0.1.0.
- Минимум HA **2026.6.0** / CI Python 3.14; клиент `aiowebdav2>=0.6.2,<0.7` (совпадает с core-пином, не ломает core webdav); миграция на 1.x — отдельным релизом v0.2 при выходе HA 2026.12. *(Решение автора, 2026-11-30.)*
- Репозиторий `github.com/bulanovk/homeassistant-mailru-backup` (guess, подтверждён автором), лицензия MIT, нейтральная иконка облака без логотипа Mail.ru. *(Решение автора.)*
- Живые гейты выполняет автор по чеклисту; план билдера заканчивается реализацией + моками + чеклистом. *(Решение автора.)*
- Базовая папка `/Home Assistant Backups/<instance>` (дефолтное имя из location_name).
- Совместимость с core webdav (backup_id = внутренний ID HA в sidecar) вместо паттерна yandex (backup_id = имя файла).
- Кэш листинга 300 с, ≤4 параллельных sidecar-загрузки, chunk 4 MB, таймаут скачивания 12 h — значения из core webdav.
- Preflight квоты — опциональный (зависит от гейта 2); лимит 2 GiB — через маппинг ошибок и доку, не через детект тарифа.
- Тестовая обвязка портируется из референса, а не пишется заново.

## Что осталось билдеру

- Точные сигнатуры и конструктор aiowebdav2 **0.6.2**, имена исключений, наличие quota()/stat/прогресс-колбэка, переиспользование сессии HA — прочитать код библиотеки (и core webdav в HA 2026.11 как образец) при реализации.
- Конкретные таймауты (connect/total) и размер chunk — подобрать по живым гейтам.
- Детали валидации папки (набор запрещённых символов/сегментов) — порт из референса + гейт 5.
- Формат fallback-метаданных без sidecar (дата из имени файла) — как в референсе.

## References

- Референс-репо: `/wrk/homeassistant-yandex-backup` (CLAUDE.md, docs/superpowers/specs/2026-11-05-app-folder-multi-instance-design.md).
- https://help.mail.ru/cloud_web/webdav — официальный WebDAV, пароль приложения.
- https://help.mail.ru/mail/security/protection/external — scope паролей приложения.
- https://www.home-assistant.io/integrations/webdav/ — core-интеграция, Mail.ru явно поддержан.
- https://github.com/home-assistant/core/issues/140153 — 501 на PROPPATCH, исправлено в 2025.4.
- https://rclone.org/mailru/ и backend/mailru (api/m1, bin) — факты о нативном API, лимиты 2 GiB, имена.
- https://pypi.org/project/aiowebdav2/ — клиент, версии, Python ≥3.13.
- GitHub: rclone#10302 (листинг >8000), #9214 (biz 406); AeroFTP#923 (живой тест WebDAV, scope).