# Mail.ru Cloud Backup — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Исполнитель отмечает `- [x]` сразу после выполнения каждого шага.

**Goal:** Кастомная HACS-интеграция `mailru_cloud_backup` — провайдер бэкапов Home Assistant в Облако Mail.ru через чистый WebDAV.

**Architecture:** BackupAgent поверх `aiowebdav2` 0.6.x (тот же клиент и формат имён/sidecar, что у core-интеграции `webdav` в HA 2026.6–2026.11). Структура портируется из референса `/wrk/homeassistant-yandex-backup`: paths/storage, регистрация агентов без платформ, reauth/reconfigure/migration_hint, диагностика, RU/EN.

**Tech Stack:** Python 3.14, Home Assistant 2026.11.x, aiowebdav2>=0.6.2,<0.7, aiohttp, pytest/pytest-asyncio (ручные моки, БЕЗ pytest-homeassistant-custom-component), black/mypy/pylint, HACS.

**Spec:** `docs/superpowers/specs/2026-11-30-mailru-cloud-backup-design.md` (читать вместе с планом; живые гейты — раздел спеки, выполняет автор).

## Global Constraints

- Минимум HA **2026.6.0**; тестовый пин `homeassistant==2026.11.0`; CI Python **3.14**; все Python-операции только в venv.
- Зависимость `aiowebdav2>=0.6.2,<0.7`. Только API 0.6.x: `check`, `is_dir`, `list_files`, `info`, `mkdir`, `upload_iter`, `download_iter`, `clean`, `quota`. **Запрещён API 1.x** (`list/write/iter_read/delete`, `ClientOptions` 1.x) — ломает core webdav.
- `WEBDAV_URL = "https://webdav.cloud.mail.ru"` (фиксирован, не вводится пользователем).
- `DOMAIN = "mailru_cloud_backup"`.
- Имена (совместимость с core webdav 1:1): `base_name = suggested_filename(backup).rsplit(".", 1)[0]`; tar = `f"{base_name}.tar"`; sidecar = `f"{base_name}.metadata.json"`; содержимое sidecar = `json_dumps(backup.as_dict())`; `backup_id` в sidecar = внутренний ID HA.
- `CHUNK_SIZE = 4*1024*1024`; `CACHE_TTL = 300`; `METADATA_DOWNLOAD_CONCURRENCY = 4`; `BACKUP_TIMEOUT_SECONDS = 12*3600`; таймаут клиента `ClientTimeout(total=30)`.
- `DEFAULT_BACKUP_FOLDER = "/Home Assistant Backups"`; папка инстанса предлагается из `hass.config.location_name` с дедупликацией.
- `unique_id = f"{email.lower()}:{slugify(folder)}"`.
- Никогда не вызывать PROPPATCH (`set_property`) и LOCK; не использовать нативный API cloud.mail.ru.
- Секреты не логировать; `TO_REDACT = {CONF_APP_PASSWORD}`; в логах ошибок только `type(err).__name__` где возможно.
- UI/README: папка — организационная граница, НЕ граница авторизации; пароль приложения имеет доступ ко всему Облаку.
- Коммиты — **только после явного разрешения пользователя** (правило проекта). До разрешения шаги коммитов отмечать «пропущено (нет разрешения)».
- Качество: black, mypy, pylint --errors-only; pytest `--cov-fail-under=55`, цель 80%+.
- Строки UI: en + ru, полные.

## Review Focus

1. **Обрезка листинга большой папки** (PROPFIND Depth:1 / пагинация): все записи сервера должны попадать в листинг, ничего не отбрасывается локально → тест на 5000 sidecar (Task 6) + живой гейт 9.
2. **401 в середине операции** (узкий scope пароля приложения): reauth должен запускаться из upload/download/delete, не только из setup → тесты `async_start_reauth` вызван (Tasks 7–8).
3. **Обрыв посреди загрузки**: tar без sidecar не должен выглядеть как валидный полный бэкап; битый sidecar JSON пропускается с warning → тесты fallback и invalid-metadata (Task 6).
4. **Кириллица/пробелы** в папке инстанса и именах файлов: unique_id slugify-ится, пути передаются как есть (кодирование — забота библиотеки), локальной замены символов нет → тесты (Tasks 2, 9).
5. **Case-insensitive коллизии имён** на стороне Mail.ru: листинг не дедуплицирует записи локально; overwrite-семантика upload задокументирована → тест (Task 6).

---

### Task 1: Каркас проекта и тестовая обвязка

**Files:**
- Create: `.gitignore`, `LICENSE` (MIT), `requirements.txt`, `requirements_test.txt`, `pytest.ini`, `mypy.ini`, `hacs.json`, `custom_components/mailru_cloud_backup/__init__.py` (пустой docstring), `custom_components/mailru_cloud_backup/const.py`, `custom_components/mailru_cloud_backup/manifest.json`, `tests/conftest.py`, `tests/custom_components/__init__.py`, `tests/custom_components/mailru_cloud_backup/__init__.py`, `tests/custom_components/mailru_cloud_backup/conftest.py`, `tests/custom_components/mailru_cloud_backup/test_const.py`, `.github/workflows/ci.yaml`
- Reference: `/wrk/homeassistant-yandex-backup/{requirements*.txt,pytest.ini,mypy.ini,tests/conftest.py,conftest.py}`

**Interfaces:**
- Produces: все константы ниже; фикстуры `hass`, `mock_config_entry`, `mock_client`, `load_module(name)` — используются всеми последующими задачами.

- [x] **Step 1: Репозиторий и окружение.** `git init` в `/wrk/homeassistant-mailru-backup`; `python -m venv venv`; `venv/bin/pip install -r requirements_test.txt`. `requirements.txt`: `aiowebdav2>=0.6.2,<0.7`, `homeassistant==2026.11.0`. `requirements_test.txt`: `-r requirements.txt` + `pytest>=7.4.0`, `pytest-cov>=4.1.0`, `pytest-asyncio>=0.21.0`, `securetar>=2024.1.0`, `black>=24.1.0`, `mypy>=1.8.0`, `pylint>=3.0.3`.
- [x] **Step 2: Конфиги.** `pytest.ini`: `testpaths = tests/custom_components/mailru_cloud_backup`, `pythonpath = .`, `asyncio_default_fixture_loop_scope = function`, маркер `enable_socket`. `mypy.ini`: `python_version = 3.14`, `ignore_missing_imports = True`. `.gitignore`: venv, __pycache__, .pytest_cache, .mypy_cache, .coverage. `hacs.json`: `{"name": "Mail.ru Cloud Backup", "homeassistant": "2026.6.0"}`. `manifest.json`: domain `mailru_cloud_backup`, name "Mail.ru Cloud Backup", `codeowners: ["@bulanovk"]`, `config_flow: true`, `dependencies: ["backup"]`, `documentation`/`issue_tracker`: `https://github.com/bulanovk/homeassistant-mailru-backup`, `integration_type: "service"`, `iot_class: "cloud_polling"`, `requirements: ["aiowebdav2>=0.6.2,<0.7"]`, `version: "0.1.0"`. LICENSE — MIT.
- [x] **Step 3: Тестовая обвязка.** `tests/conftest.py` — порт Windows-моков `fcntl`/`resource` из референса. `tests/custom_components/mailru_cloud_backup/conftest.py`: helper `load_module(name: str) -> ModuleType` грузит модули интеграции через `importlib.util.spec_from_file_location` в порядке зависимостей (const → paths → storage → webdav_client → backup → config_flow → __init__ → diagnostics), пропуская ещё не созданные; фикстуры: `hass` (`Mock(spec=HomeAssistant)`, `config_entries.flow.async_init/async_configure` — AsyncMock, `async_add_executor_job` — прямой вызов, `config.location_name = "Home"`), `mock_config_entry` (data: email/пароль/папка), `mock_client` (`AsyncMock(spec=Client)` из aiowebdav2 0.6.2: `check=True`, `is_dir=True`, `list_files=[]`, `info={}`, `mkdir=True`, `quota=QuotaInfo(available_bytes=10*2**30, used_bytes=2**30)`, `upload_iter`/`clean` — AsyncMock, `download_iter` — async-generator fixture). Патч `async_get_clientsession` добавляется в Task 4 (модуля ещё нет).
- [x] **Step 4: Failing test.** `test_const.py::test_domain_and_url`: `assert const.DOMAIN == "mailru_cloud_backup"`, `assert const.WEBDAV_URL == "https://webdav.cloud.mail.ru"`, `assert const.CHUNK_SIZE == 4194304`. Запуск: `venv/bin/pytest tests/custom_components/mailru_cloud_backup/test_const.py -v` → FAIL (const.py ещё нет).
- [x] **Step 5: Реализация const.py.** Значения verbatim из Global Constraints: `DOMAIN`, `WEBDAV_URL`, `CONF_EMAIL = "email"`, `CONF_APP_PASSWORD = "app_password"`, `CONF_INSTANCE_FOLDER = "instance_folder"`, `DEFAULT_BACKUP_FOLDER`, `CHUNK_SIZE`, `CACHE_TTL`, `METADATA_DOWNLOAD_CONCURRENCY`, `BACKUP_TIMEOUT_SECONDS`, `SETUP_TIMEOUT_SECONDS = 30`, `TO_REDACT = {CONF_APP_PASSWORD}`, `DATA_BACKUP_AGENT_LISTENERS = "mailru_cloud_backup_agent_listeners"`. Запуск теста → PASS.
- [x] **Step 6: CI.** `.github/workflows/ci.yaml`: Python 3.14, `black --check`, mypy, pylint `--errors-only` (continue-on-error как в референсе), `pytest --cov=custom_components/mailru_cloud_backup --cov-fail-under=55`.
- [x] **Step 7: Commit** — пропущено (нет разрешения пользователя).

### Task 2: paths.py

**Files:**
- Create: `custom_components/mailru_cloud_backup/paths.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_paths.py`
- Reference: `/wrk/homeassistant-yandex-backup/custom_components/yandex_disk_backup/paths.py` и его `test_paths.py`

**Interfaces:**
- Consumes: `const.CONF_INSTANCE_FOLDER`, `const.DEFAULT_BACKUP_FOLDER`.
- Produces: `InvalidPathError(ValueError)`; `validate_instance_folder(value: str) -> str`; `make_unique_id(email: str, folder: str) -> str` = `f"{email.lower()}:{slugify(folder)}"`; `resolve_base_path(config: Mapping[str, Any]) -> str` = `DEFAULT_BACKUP_FOLDER + "/" + validate_instance_folder(config[CONF_INSTANCE_FOLDER])`; `join_filename(base: str, filename: str) -> str`; `folder_chain(base: str) -> list[str]` (только абсолютные пути, ветку `app:/` из референса НЕ переносить).

- [x] **Step 1: Failing tests** (порт из референса, адаптировать): пустая папка / пробелы по краям / ведущий-завершающий `/` / запрещённые символы `\:%?#` / control chars / сегменты `.` и `..` → `InvalidPathError`; кириллица «Дом» валидна; `join_filename("/a", "b.tar") == "/a/b.tar"`, `join_filename("/a/", "b.tar") == "/a/b.tar"`, filename с `/` или `..` → ошибка; `folder_chain("/Home Assistant Backups/Home") == ["/Home Assistant Backups", "/Home Assistant Backups/Home"]`; `make_unique_id("User@Mail.ru", "Дом 2") == "user@mail.ru:dom-2"` (проверить фактический slugify кириллицы в HA — если slugify даёт иную транслитерацию, зафиксировать фактическое значение в тесте); `resolve_base_path` собирает путь. Запуск → FAIL.
- [x] **Step 2: Реализация paths.py** — порт референса без storage_mode/app-веток. Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 3: storage.py

**Files:**
- Create: `custom_components/mailru_cloud_backup/storage.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_storage.py`
- Reference: `storage.py` референса (адаптировать под aiowebdav2: `mkdir`/`check`/`is_dir`/`ConflictError` вместо yadisk `mkdir`/`get_meta`/`PathExistsError`).

**Interfaces:**
- Consumes: `paths.folder_chain`, `aiowebdav2.client.Client`, `aiowebdav2.exceptions.ConflictError`.
- Produces: `FolderIsFileError(Exception)` с атрибутом `.path`; `async_ensure_folder(client: Client, base_path: str) -> None`.

- [x] **Step 1: Failing tests:** все папки существуют (`check=True`, `is_dir=True`) → mkdir не вызывается; папок нет → `mkdir` вызван для каждого уровня chain; на уровне файл (`check=True`, `is_dir=False`) → `FolderIsFileError` с `.path`; `mkdir` бросает `ConflictError` и `is_dir=False` → `FolderIsFileError`; `ConflictError` + `is_dir=True` → ok. Запуск → FAIL.
- [x] **Step 2: Реализация.** Логика: для каждого пути из `folder_chain`: если `await client.check(path)` — проверить `is_dir`, иначе `FolderIsFileError`; иначе `await client.mkdir(path)`; при `ConflictError` — та же проверка `is_dir`. Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 4: webdav_client.py

**Files:**
- Create: `custom_components/mailru_cloud_backup/webdav_client.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_webdav_client.py`

**Interfaces:**
- Consumes: `const.WEBDAV_URL`, `const.CHUNK_SIZE`, `const.SETUP_TIMEOUT_SECONDS`; `aiowebdav2.client.Client`, `ClientOptions`; `homeassistant.helpers.aiohttp_client.async_get_clientsession`.
- Produces: `async_create_client(hass: HomeAssistant, username: str, password: str) -> Client`.

- [x] **Step 1: Failing test** (патч `webdav_client.Client`): вызов `async_create_client(hass, "u@mail.ru", "pw")` → `Client` вызван с `url=WEBDAV_URL`, `username`, `password`; `options.session` — сессия HA; `options.timeout == ClientTimeout(total=30)`; `options.chunk_size == CHUNK_SIZE`; `options.verify_ssl is True`. Запуск → FAIL.
- [x] **Step 2: Реализация** (образец — core `webdav/helpers.py::async_create_client`, плюс `chunk_size`). Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 5: __init__.py — setup/unload/listeners

**Files:**
- Create (overwrite): `custom_components/mailru_cloud_backup/__init__.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_init.py`
- Reference: `__init__.py` референса (регистрация listeners) и core `webdav/__init__.py` (2026.11).

**Interfaces:**
- Consumes: `webdav_client.async_create_client`, `storage.async_ensure_folder`, `paths.resolve_base_path`, `const.DATA_BACKUP_AGENT_LISTENERS`.
- Produces: `type MailruConfigEntry = ConfigEntry[Client]`; `async_setup_entry(hass, entry) -> bool`; `async_unload_entry(hass, entry) -> bool`; `async_notify_backup_listeners(hass) -> None`.

- [x] **Step 1: Failing tests:** setup создаёт клиент, вызывает `async_ensure_folder(base)`, кладёт клиент в `entry.runtime_data`, регистрирует `entry.async_on_state_change`; `UnauthorizedError`/`AccessDeniedError` → `ConfigEntryAuthFailed`; `ConnectionExceptionError`/`NoConnectionError`/`TimeoutError` → `ConfigEntryNotReady`; `FolderIsFileError` → `ConfigEntryNotReady`; unload закрывает/освобождает клиент и уведомляет listeners; `async_notify_backup_listeners` вызывает всех зарегистрированных и не падает при пустом списке. Запуск → FAIL.
- [x] **Step 2: Реализация.** Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 6: backup.py — агент, листинг, get, кэш, fallback

**Files:**
- Create: `custom_components/mailru_cloud_backup/backup.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_backup.py`
- Reference: core `webdav/backup.py` (2026.11) — naming/кэш/конкурентность; `backup.py` референса — регистрация агентов, fallback, `suggested_filename` import с fallback.

**Interfaces:**
- Consumes: `MailruConfigEntry`, `const.*`, `paths.join_filename/resolve_base_path`, `storage.async_ensure_folder`.
- Produces: `MailruCloudBackupAgent(hass: HomeAssistant, entry: MailruConfigEntry)` (`domain = DOMAIN`, `name = "Mail.ru Cloud"`); `async_get_backup_agents(hass) -> list[BackupAgent]`; `async_register_backup_agents_listener(hass, *, listener, **kwargs) -> Callable[[], None]`; `suggested_filenames(backup: AgentBackup) -> tuple[str, str]`; внутренние `_list_cached_metadata_files() -> dict[str, AgentBackup]`, `_find_backup_by_id(backup_id: str) -> AgentBackup` (бросает `BackupNotFound`).

- [x] **Step 1: Failing tests (регистрация):** `async_get_backup_agents` возвращает по агенту на loaded entry; listener регистрируется/отписывается; `async_notify_backup_listeners` из Task 5 дергает listener. Запуск → FAIL.
- [x] **Step 2: Реализация каркаса** (регистрация — порт референса `backup.py:66–110`). Запуск → PASS.
- [x] **Step 3: Failing tests (листинг):** `list_files` вернул 2 sidecar → `async_list_backups` возвращает 2 `AgentBackup` из `from_dict`, индексация по внутреннему `backup_id`; кэш: повторный вызов в пределах TTL не дергает `list_files`; инвалидация после upload/delete (проверяется в Tasks 7–8); битый JSON sidecar → warning + пропуск; **5000 sidecar → все 5000 в результате** (Review Focus 1); записи differing-only-case не дедуплицируются (Review Focus 5); папки нет (`RemoteResourceNotFoundError`) → создать, вернуть `[]`. Запуск → FAIL.
- [x] **Step 4: Реализация листинга** (`list_files` → фильтр `.metadata.json` → `download_iter`+чтение ≤4 параллельно через semaphore → `AgentBackup.from_dict`; кэш `CACHE_TTL`). Запуск → PASS.
- [x] **Step 5: Failing tests (fallback, Review Focus 3):** `.tar` без sidecar → fallback `AgentBackup` из `info(path)`: `backup_id` = имя файла без `.tar`, `size` из `getcontentlength`, `protected=False`, дата из `getlastmodified` (ключи DAV-namespace уточнить по коду aiowebdav2 `info`); `.tar` с битым sidecar → fallback, не падение; `async_get_backup` известного id → объект; неизвестного → `BackupNotFound`. Запуск → FAIL.
- [x] **Step 6: Реализация fallback + get.** Запуск → PASS.
- [x] **Step 7: Commit** — пропущено (нет разрешения пользователя).

### Task 7: backup.py — upload

**Files:**
- Modify: `custom_components/mailru_cloud_backup/backup.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_backup.py`

**Interfaces:**
- Consumes: всё Task 6; `client.upload_iter(buff, path, timeout=ClientTimeout(total=BACKUP_TIMEOUT_SECONDS), content_length=backup.size, progress=...)`, `client.quota()`, `client.info(path)`.
- Produces: `async_upload_backup(self, *, open_stream, backup: AgentBackup, on_progress=None, **kwargs) -> None` (точную сигнатуру `on_progress` сверить с установленным HA 2026.11 и core webdav); декоратор `handle_backup_errors` (используется также в download/delete Task 8).

- [x] **Step 1: Failing tests:** имена = `suggested_filenames` (проверить точные строки на фикстуре backup); `upload_iter` вызван с `content_length=backup.size` и таймаутом 12 h; sidecar загружен вторым вызовом с `json_dumps(backup.as_dict())`; кэш инвалидирован; квота `available_bytes < backup.size` → `BackupAgentError` (сообщение содержит GB), upload не вызван; квота `None`/исключение → preflight пропущен, upload идёт; `NotEnoughSpaceError` → `BackupAgentError`; `UnauthorizedError` → `entry.async_start_reauth` вызван + `BackupAgentError` (Review Focus 2); `ConnectionExceptionError`/`NoConnectionError`/`TimeoutError` → `BackupAgentUnreachableError`; прочий `WebDavError` → `BackupAgentUnreachableError`; размер после upload (`info`) != `backup.size` → только warning; `set_property`/lock НЕ вызываются (assert not called). Запуск → FAIL.
- [x] **Step 2: Реализация upload + декоратор `handle_backup_errors`** (маппинг: `UnauthorizedError` → reauth + `BackupAgentError("Authentication error")`; `NotEnoughSpaceError` → `BackupAgentError`; `ConnectionExceptionError`/`NoConnectionError`/`TimeoutError` → `BackupAgentUnreachableError`; прочий `WebDavError` → `BackupAgentUnreachableError(str(err))`). Прогресс: `progress=lambda current, total: on_progress(bytes_uploaded=current)` если колбэк передан. Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 8: backup.py — download и delete

**Files:**
- Modify: `custom_components/mailru_cloud_backup/backup.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_backup.py`

**Interfaces:**
- Consumes: Task 6–7; `client.download_iter(path, timeout=...)`, `client.clean(path)`.
- Produces: `async_download_backup(self, backup_id: str, **kwargs) -> AsyncIterator[bytes]` (async def, возвращает генератор — ошибки resolve до стрима); `async_delete_backup(self, backup_id: str, **kwargs) -> None`.

- [x] **Step 1: Failing tests (download):** resolve по внутреннему id → `download_iter` с путём tar и таймаутом 12 h; неизвестный id → `BackupNotFound` до начала стрима; `UnauthorizedError` при resolve → reauth + `BackupAgentError`; сетевые → `BackupAgentUnreachableError`; чанки стрима проходят как есть. Запуск → FAIL.
- [x] **Step 2: Реализация download.** Запуск → PASS.
- [x] **Step 3: Failing tests (delete):** `clean` вызван для tar и sidecar; кэш инвалидирован; `RemoteResourceNotFoundError` на tar → не ошибка (идемпотентность); ошибка на sidecar → warning, не падение; неизвестный id → `BackupNotFound`; `UnauthorizedError` → reauth (Review Focus 2); сетевые → `BackupAgentUnreachableError`. Запуск → FAIL.
- [x] **Step 4: Реализация delete.** Запуск → PASS.
- [x] **Step 5: Commit** — пропущено (нет разрешения пользователя).

### Task 9: config_flow.py — user и reauth + strings

**Files:**
- Create: `custom_components/mailru_cloud_backup/config_flow.py`, `custom_components/mailru_cloud_backup/strings.json`
- Test: `tests/custom_components/mailru_cloud_backup/test_config_flow.py`
- Reference: core `webdav/config_flow.py` (валидация/ошибки), `config_flow.py` референса (folder suggestion/dedup, reauth-паттерн).

**Interfaces:**
- Consumes: `webdav_client.async_create_client`, `storage.async_ensure_folder`, `paths.*`, `const.*`.
- Produces: `MailruCloudConfigFlow(ConfigFlow, domain=DOMAIN)`, `VERSION = 1`; `async_step_user(user_input=None)`; `async_step_reauth(entry_data)`; `async_step_reauth_confirm(user_input=None)`; helper `_validate_input(hass, username, password, folder) -> dict[str, str]` (ошибки); `_suggest_folder(hass) -> str`.

- [x] **Step 1: Failing tests (user):** схема = email (str), app_password (password selector), instance_folder (str, default из `location_name`); успешная валидация (`check()=True`, папка создана) → entry с `unique_id = "user@mail.ru:<slug>"`, title `email`; дубликат unique_id → abort `already_configured`; `UnauthorizedError` → `invalid_auth`; `AccessDeniedError` → `access_denied`; `check()=False`/сетевые → `cannot_connect`; `FolderIsFileError` → `folder_is_file`; `InvalidPathError` → `invalid_folder`; кириллическая папка «Дом» валидна, unique_id slugify (Review Focus 4); дедупликация предложения: второй entry получает «Home 2». Запуск → FAIL.
- [x] **Step 2: Реализация user step + strings.json** (ключи: `config.step.user.data.{email,app_password,instance_folder}`, описания с ссылкой на создание пароля приложения и оговоркой про границу доступа; `error.{invalid_auth,access_denied,cannot_connect,folder_is_file,invalid_folder,unknown}`, `abort.already_configured`). Запуск → PASS.
- [x] **Step 3: Failing tests (reauth):** `async_step_reauth` → форма `reauth_confirm` только с паролем; успех → `data_updates={CONF_APP_PASSWORD: ...}`, reload, abort; email не меняется; неверный пароль → `invalid_auth`. Запуск → FAIL.
- [x] **Step 4: Реализация reauth + строки.** Запуск → PASS.
- [x] **Step 5: Commit** — пропущено (нет разрешения пользователя).

### Task 10: config_flow.py — reconfigure и migration_hint

**Files:**
- Modify: `custom_components/mailru_cloud_backup/config_flow.py`, `strings.json`
- Test: `tests/custom_components/mailru_cloud_backup/test_config_flow.py`
- Reference: `config_flow.py` референса (`async_step_reconfigure`, `_async_finish_reconfigure`, `migration_hint`).

**Interfaces:**
- Consumes: Task 9.
- Produces: `async_step_reconfigure(user_input=None)`; `async_step_migration_hint(user_input=None)`; плейсхолдеры `old_path`/`new_path`.

- [x] **Step 1: Failing tests:** reconfigure с той же папкой → сразу update+reload+abort (без hint); с новой папкой → шаг `migration_hint` с плейсхолдерами старого/нового пути; подтверждение → entry обновлён, **ничего не перемещается** (нет вызовов move/copy); отмена → abort; смена email → unique_id пересчитывается, коллизия → abort. Запуск → FAIL.
- [x] **Step 2: Реализация + строки reconfigure/migration_hint.** Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 11: Переводы en/ru

**Files:**
- Create: `custom_components/mailru_cloud_backup/translations/en.json`, `translations/ru.json`
- Test: `tests/custom_components/mailru_cloud_backup/test_strings.py`
- Reference: `test_strings.py` референса.

**Interfaces:**
- Consumes: `strings.json` (Tasks 9–10).
- Produces: полные en/ru файлы.

- [x] **Step 1: Failing test:** структура en/ru совпадает со `strings.json` ключ-в-ключ (рекурсивное сравнение); нет пустых значений; ru содержит оговорку «папка не является границей доступа» (проверка подстроки). Запуск → FAIL.
- [x] **Step 2: Реализация переводов.** Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 12: diagnostics.py

**Files:**
- Create: `custom_components/mailru_cloud_backup/diagnostics.py`
- Test: `tests/custom_components/mailru_cloud_backup/test_diagnostics.py`
- Reference: `diagnostics.py` референса.

**Interfaces:**
- Consumes: `const.TO_REDACT`, `MailruConfigEntry`.
- Produces: `async_get_config_entry_diagnostics(hass, entry) -> dict[str, Any]`.

- [x] **Step 1: Failing tests:** пароль приложения = `REDACTED` в выводе; email и папка видны; данные entry не мутируются. Запуск → FAIL.
- [x] **Step 2: Реализация** (`async_redact_data(entry.data, TO_REDACT)`). Запуск → PASS.
- [x] **Step 3: Commit** — пропущено (нет разрешения пользователя).

### Task 13: README, иконки, HACS-validation, чеклист живых гейтов

**Files:**
- Create: `README.md`, `custom_components/mailru_cloud_backup/brand/icon.png`, `brand/icon@2x.png`, `.github/workflows/hacs.yaml`, `docs/live-gates.md`

**Interfaces:**
- Consumes: спека (разделы «Локализация доступа», «Live acceptance gates», «Migration и rollout»).
- Produces: документация и ассеты для релиза.

- [x] **Step 1: README.md** (RU основной + EN секция): установка через HACS custom repository `bulanovk/homeassistant-mailru-backup`; настройка пароля приложения (account.mail.ru → Безопасность → Пароли для внешних приложений, scope «Полный доступ к Облаку» — provisional до гейта 1); честная граница доступа (папка ≠ изоляция); рецепт «отдельный аккаунт» пошагово; лимит 2 GiB на бесплатном тарифе; семантика удаления — provisional до гейта 3; совместимость с core webdav (одна папка — оба клиента видят бэкапы); удаление интеграции (сначала entries, потом файлы; папка в Облаке остаётся).
- [x] **Step 2: Иконки.** Нейтральное облако (без логотипа Mail.ru): сгенерировать PNG 256×256 и 512×512 скриптом на Pillow в venv (скрипт — в `scripts/`, не в компоненте).
- [x] **Step 3: HACS workflow.** `.github/workflows/hacs.yaml`: `hacs/action@main`, `category: integration`.
- [x] **Step 4: docs/live-gates.md.** Чеклист 9 гейтов из спеки с пошаговыми инструкциями для автора (что создать, что нажать, какой результат записать, куда вписать дату/итог в спеку). Каждый гейт — checkbox.
- [x] **Step 5: Commit** — пропущено (нет разрешения пользователя).

### Task 14: Финальный quality gate и самопроверка

**Files:**
- Modify: `pr.md` (отметки), при необходимости — фиксы по результатам проверок.

- [x] **Step 1:** black → без диффов (12 файлов переформатированы, затем `--check` чист); mypy → `Success: no issues found in 8 source files`; pylint --errors-only → без ошибок. Фиксы: (a) `async_unload_entry` больше не присваивает `entry.runtime_data = None` (тип `ConfigEntry[Client]` запрещает None; core-конвенция — не очищать, setup перезаписывает при reload) — тест `test_unload_entry` обновлён RED→GREEN; (b) два `data_schema=vol.Schema(...)` помечены `# type: ignore[arg-type]` — HA ≥2026.11 алиасит voluptuous→probatio в рантайме (`install_as_voluptuous`, проверено: `vol.Schema is probatio.Schema`), расхождение только в стабах.
- [x] **Step 2:** pytest --cov-fail-under=55 → **140 passed**, покрытие **97.5%** (цель 80%+ достигнута). Uncovered — только защитные ветки: backup.py 47-49 (ImportError-fallback suggested_filename для старых HA), 121-122 (catch-all WebDavError), 211-212 (warning верификации upload), 240 (warning удаления sidecar), 303-304 (ValueError fallback размера); config_flow.py 179 (повторный показ формы migration_hint при user_input=None). Добивать не требуется (порог пройден с запасом).
- [x] **Step 3: Самопроверка по спеке — итог:** все разделы покрыты.
  - **Goals 1–7:** ✓ агент upload/download/list/get/delete (backup.py); ✓ UI-only config flow email+app_password+папка, без YAML/основных паролей; ✓ папка на инстанс + предложение из location_name с дедупликацией «Home 2»; ✓ sidecar `.metadata.json` + naming `suggested_filename` 1:1 с core webdav, backup_id = внутренний ID HA; ✓ reauth/reconfigure без авто-перемещения/удаления; ✓ diagnostics redaction + en/ru + 140 моков-тестов (97.5%); ✓ README честная граница + рецепт «отдельный аккаунт».
  - **Non-goals:** ✓ нет нативного API / PROPPATCH / LOCK (grep `set_property|lock|api/m1|api/v2|dispatcher` → none); ✓ нет own retention/encryption; ✓ папка не выдаётся за изоляцию (ru/en строки + README); ✓ нет авто-миграции; ✓ секреты не логируются, TO_REDACT в diagnostics.
  - **Constraints:** ✓ `aiowebdav2>=0.6.2,<0.7`, HA min 2026.6.0 (manifest+hacs.json); ✓ Basic auth email+app password; ✓ метаданные только sidecar; ✓ quota preflight опционален; ✓ 413/507 маппинг; ✓ core naming.
  - **Маппинг ошибок:** ✓ точное соответствие таблице спеки (401/403→reauth+BackupAgentError «Authentication failed. Please reconfigure.»; 404→BackupNotFound; 413→«…2 GiB»; 507→«Insufficient storage…»; сеть/таймаут→Unreachable «Cannot connect…»; прочее→Unreachable(str)).
  - **Локализация:** ✓ en/ru полны (test_strings), честная граница в обоих («папка не является границей доступа»).
  - **Гейты:** ✓ docs/live-gates.md (9 гейтов, исполнитель — автор), provisional-тексты (scope пароля, семантика DELETE) помечены.
  - **Репозиторий/брендинг:** ✓ manifest documentation/issue_tracker → bulanovk/…; MIT LICENSE; нейтральное облако brand/icon.png+icon@2x.png; hacs.json name+homeassistant 2026.6.0; HACS-validation workflow.
- [x] **Step 4: Commit** — пропущено (нет разрешения пользователя).

### Task 15: Локальный HA в Docker — установка плагина и smoke-проверка

**Files:**
- Create: `ha-config/` (конфиг HA для контейнера, добавить в `.gitignore`), `scripts/ha-docker.sh` (запуск/остановка/копирование компонента)
- Modify: `.gitignore` (`ha-config/`), `pr.md` (отметки)

**Interfaces:**
- Consumes: собранный `custom_components/mailru_cloud_backup/` (Tasks 1–14), образ `homeassistant/home-assistant` (тег `2026.11.0`, при отсутствии — `stable`).
- Produces: работающий локальный HA с установленным плагином; зафиксированный результат smoke-проверки.

- [x] **Step 1: Проверка Docker.** Docker 29.6.2, демон доступен (`docker info` Server: Containers 6, `docker ps` работает). Порт 8123 свободен. Образ HA локально отсутствовал → pull при старте.
- [x] **Step 2: Скрипт запуска.** `scripts/ha-docker.sh` создан (start|stop|restart|logs|status|clean; копирует компонент в `ha-config/custom_components/`, `docker run -d --name ha-mailru-test -p 8123:8123 -v ha-config:/config homeassistant/home-assistant:2026.11.0`, образ переопределяется `HA_IMAGE`). `ha-config/` уже в `.gitignore`. `bash -n` — синтаксис ok.
- [x] **Step 3: Старт и ожидание.** Контейнер `ha-mailru-test` запущен (образ `homeassistant/home-assistant:2026.11.0`, pull ~1.5 GB). Готовность: HTTP **302** (редирект на onboarding) через ~39 с. `docker ps` → Up.
- [x] **Step 4: Smoke — загрузка интеграции.** Лог: стандартное предупреждение `homeassistant.loader` «custom integration mailru_cloud_backup … not been tested» (manifest обнаружен). **Нет** `ModuleNotFoundError`/`ImportError`/`Traceback` по компоненту. Зависимость установлена в контейнере: `pip show aiowebdav2` → **0.6.2** (совпадает с core-пином). Единственный ERROR в логах — от первой попытки onboarding без ключа `language` (ошибка тестового запроса, не интеграции; исправлено повтором).
- [x] **Step 5: Smoke — config flow (программно, эквивалент UI-проверки).** Onboarding пройден через API (owner `smoke`), получен токен. `POST /api/config/config_entries/flow {handler: mailru_cloud_backup}` → форма `step_id=user`: поля **email** (string, required), **app_password** (selector text/password, required), **instance_folder** (string, required, **default «Home»** — предложение из location_name). Отправка заведомо неверных credentials (`smoke@mail.ru` / wrong password) → форма с `errors: {base: "access_denied"}`, без краха. **Живое наблюдение:** Mail.ru WebDAV на неверный пароль приложения вернул **403 → AccessDeniedError → access_denied** (спека §Config flow ожидала `invalid_auth` для 401/403; реализация разделяет 401→invalid_auth и 403→access_denied с сообщением про scope). Это контролируемая ошибка, не дефект; отметить для автора (гейт 1 / формулировка). Pending flow отменён (DELETE → 200). Визуальный walkthrough UI автором доступен на `http://localhost:8123` (контейнер запущен).
- [ ] **Step 6: Полный цикл — ОЖИДАЕТ АВТОРА.** Тестовый аккаунт Mail.ru не предоставлен. Полный цикл (реальный entry → агент в Бэкапах → ручной бэкап → файл+sidecar в Облаке → download/delete) и живые гейты 1–6, 8 выполняет автор по `docs/live-gates.md`.
- [x] **Step 7: Финал (подготовка передачи).** Контейнер **оставлен запущенным** для автора (`http://localhost:8123`, owner `smoke`/`smoke-pass-123`). Управление: `scripts/ha-docker.sh stop|restart|logs|status|clean`. Артефакты передачи: `pr.md`, `docs/live-gates.md`, `README.md`. **Релиз v0.1.0 блокирован** до прохождения живых гейтов автором.
- [x] **Step 8: Commit** — пропущено (нет разрешения пользователя).

---

## Финальный ревью ветки и fix-проход

Свежий ревьюер (opus) по всему рабочему дереву (коммиты пропущены → без diff). Вердикт «With fixes»: **1 Critical + 8 Important + 2 Minor**. Re-grade по эффекту: все Critical/Important подтверждены (ревьюер воспроизвёл), исправлены в один TDD-проход; 2 Minor отложены.

**Исправлено (RED→GREEN, suite 155/155):**
- **Critical — консистентность перезаписи:** upload удаляет старый sidecar ДО замены tar; при провале нового sidecar не остаётся stale-метаданных (`test_upload_overwrite_invalidates_old_sidecar`).
- **Даты fallback:** RFC1123/пусто → ISO 8601 (`_normalize_date`), невалидное → epoch UTC; `suggested_filename`/retention больше не падают.
- **agent_id:** `entry.entry_id` (паттерн core webdav) — reconfigure не strand-ит настройки автобэкапа.
- **Осиротевший sidecar:** листинг требует наличия tar в listing — удалённый бэкап не «воскресает».
- **Malformed-метаданные:** валидация `backup_id` внутри per-file recovery — битый sidecar не валит листинг.
- **Исчезающий файл:** per-file 404 → skip, а не обрыв всего листинга.
- **.tar.gz:** убран (только `.tar`, как core webdav) — устранены неверные stem-пары/дубли.
- **Стрим download:** ошибки потребления маппятся (`_raise_backup_error` + `_wrap_stream`), не уходят сырыми.
- **Setup transient:** 429/5xx → `ConfigEntryNotReady` (retry), не permanent failure.

**Отложено (Minor):** диапазон версий в README («2026.6.0+» vs потолок 2026.11.x) + дока overwrite-семантики; текст сообщения 429/5xx (`str(err)` вместо «Cannot connect…», класс верный).

**Качество после fix-прохода:** black --check чист, mypy Success (8 files), pylint --errors-only чист, **155/155** тестов. Код развёрнут в контейнер (`scripts/ha-docker.sh restart`).

**Живые гейты 1–9 — за автором** (`docs/live-gates.md`); релиз v0.1.0 блокирован до их прохождения.