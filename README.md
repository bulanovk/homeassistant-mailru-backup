# Mail.ru Cloud Backup для Home Assistant

[![HACS](https://img.shields.io/badge/HACS-Custom-orange.svg)](https://hacs.xyz)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Кастомная интеграция, которая добавляет [Облако Mail.ru](https://cloud.mail.ru) как
место хранения бэкапов Home Assistant (панель **Настройки → Система → Резервные копии**).
Работает через официальный WebDAV-эндпоинт `https://webdav.cloud.mail.ru`
(библиотека `aiowebdav2`), без нативного API.

- Автоматические и ручные бэкапы HA загружаются в вашу папку в Облаке.
- Отдельная папка на каждый инстанс HA: `/Home Assistant Backups/<имя инстанса>`.
- Полные метаданные бэкапа (sidecar `.metadata.json`) — формат совместим с
  core-интеграцией [WebDAV](https://www.home-assistant.io/integrations/webdav/).
- Reauth (смена пароля приложения) и reconfigure (смена папки/email) без потери
  существующих бэкапов.
- Интерфейс на русском и английском.

**Требования:** Home Assistant **2026.6.0+**, аккаунт Mail.ru с включённой
двухфакторной аутентификацией.

> ⚠️ **Статус:** интеграция покрыта юнит-тестами; живые приёмочные гейты
> (реальный аккаунт, большие файлы, семантика удаления) выполняет автор по
> чеклисту [`docs/live-gates.md`](docs/live-gates.md). Не считайте интеграцию
> «production-tested», пока гейты не пройдены.

## Установка через HACS / Marketplace

Начиная с HA **2026.11** HACS встроен в Home Assistant как **Marketplace** —
отдельно устанавливать его не нужно. На HA **2026.6–2026.10** сначала
установите [HACS](https://hacs.xyz). Формат репозитория (`hacs.json`) у
Marketplace тот же, что у HACS.

**В один клик:** [добавить этот репозиторий в HACS / Marketplace](https://my.home-assistant.io/redirect/hacs_repository/?owner=bulanovk&repository=homeassistant-mailru-backup&category=integration) —
ссылка откроет ваш инстанс Home Assistant. После установки и перезапуска:
[открыть форму добавления интеграции](https://my.home-assistant.io/redirect/config_flow_start/?domain=mailru_cloud_backup).

Вручную через интерфейс:

1. HACS / Marketplace → ⋮ (меню) → **Custom repositories**.
2. Repository: `https://github.com/bulanovk/homeassistant-mailru-backup`,
   Category: **Integration**. Нажмите **Add**.
3. Найдите **Mail.ru Cloud Backup** и установите.
4. Перезапустите Home Assistant.
5. **Настройки → Устройства и службы → Добавить интеграцию → Mail.ru Cloud Backup**.

Вручную: скопируйте `custom_components/mailru_cloud_backup` в каталог
`config/custom_components/` вашего HA и перезапустите HA.

## Пароль приложения

Обычный пароль от аккаунта **не работает** с WebDAV — нужен пароль приложения:

1. Откройте [account.mail.ru](https://account.mail.ru) → **Безопасность** →
   **Пароли для внешних приложений** (требуется включённая двухфакторная
   аутентификация).
2. Создайте пароль с доступом **«Полный доступ к Облаку»**.
   *(Provisional: минимальный работающий scope уточняется живым гейтом 1 —
   см. `docs/live-gates.md`.)*
3. В форме интеграции укажите email аккаунта и этот пароль.

## Граница доступа — честно

**Папка — организационная граница, а не граница доступа.** Пароль приложения с
облачным scope имеет доступ ко **всему Облаку** аккаунта (но не к Почте и
Календарю). Интеграция работает только внутри своей папки, но ничего не мешает
владельцу пароля читать остальные файлы Облака. Папка не изолирует бэкапы от
других данных аккаунта.

### Рецепт «отдельный аккаунт» (настоящая изоляция)

Если нужна настоящая изоляция бэкапов:

1. Зарегистрируйте **второй аккаунт Mail.ru** только для бэкапов
   (отдельный email, отдельный пароль).
2. Включите в нём двухфакторную аутентификацию.
3. Создайте пароль приложения с «Полный доступ к Облаку» **в этом аккаунте**.
4. Настройте интеграцию на email и пароль приложения второго аккаунта.
5. Бэкапы будут лежать в Облаке второго аккаунта; доступ к основному аккаунту
   плагин не получает.

Опционально: папку второго аккаунта можно расшарить на основной аккаунт через
веб-интерфейс Облака, чтобы видеть бэкапы в основном Облаке. *Поведение WebDAV
для shared folders не проверено live — используйте на свой страх и риск.*

## Лимиты и особенности Mail.ru

- **2 GiB на файл** на бесплатном тарифе. Бэкап больше лимита будет отклонён
  сервером; интеграция покажет понятную ошибку. *(Точное поведение — гейт 4.)*
- Имена файлов: кириллица допустима; сервер может нормализовать пунктуацию и
  не различает регистр. Интеграция использует имена из листинга, а не
  пересчитывает их.
- **Удаление бэкапа** интеграцией удаляет `.tar` и `.metadata.json` в Облаке.
  Попадают ли они в корзину или удаляются безвозвратно — *provisional до
  гейта 3*; проверьте в веб-интерфейсе Облака.
- Время изменения файла (mtime) сервером не сохраняется — дата бэкапа берётся
  из метаданных, а не из файловой системы.

## Совместимость с core WebDAV

Формат хранения совпадает с core-интеграцией
[WebDAV](https://www.home-assistant.io/integrations/webdav/): те же имена
`<name>.tar` + `<name>.metadata.json`, `backup_id` — внутренний ID HA из
sidecar. Если указать **ту же папку**, оба клиента видят и скачивают бэкапы
друг друга *(проверяется гейтом 7)*. Бэкапы без sidecar (загруженные вручную)
тоже отображаются — с минимальными метаданными из файла.

Миграция с yandex-плагина: автоматического переноса нет; при желании скопируйте
файлы вручную (`.tar` вместе с `.metadata.json`).

## Удаление интеграции

1. Сначала удалите entry интеграции в UI (**Настройки → Устройства и службы →
   Mail.ru Cloud Backup → Удалить**).
2. Затем удалите файлы интеграции (через HACS / Marketplace или вручную).
3. **Папка с бэкапами в Облаке остаётся** — интеграция ничего не удаляет в
   Облаке при своей деинсталляции. Удалите файлы вручную, если они не нужны.

## Разработка

```bash
python3.14 -m venv venv
venv/bin/pip install -r requirements_test.txt
venv/bin/pytest
```

Тесты используют моки `aiowebdav2` и `HomeAssistant` (без
pytest-homeassistant-custom-component). CI: Python 3.14, black, mypy, pylint,
pytest + coverage, HACS-validation.

## Лицензия

[MIT](LICENSE)

---

# Mail.ru Cloud Backup for Home Assistant (EN)

Custom integration adding [Mail.ru Cloud](https://cloud.mail.ru) as a Home
Assistant backup location (**Settings → System → Backups**), via the official
WebDAV endpoint `https://webdav.cloud.mail.ru` (`aiowebdav2`). Requires
Home Assistant **2026.6.0+**.

**Install:** on HA **2026.11+** HACS is built in as the **Marketplace** (no
separate install); on 2026.6–2026.10 install [HACS](https://hacs.xyz) first.
Then: Custom repositories →
`https://github.com/bulanovk/homeassistant-mailru-backup` (Integration) →
install **Mail.ru Cloud Backup** → restart HA → add the integration.

One-click: [add this repository to HACS / Marketplace](https://my.home-assistant.io/redirect/hacs_repository/?owner=bulanovk&repository=homeassistant-mailru-backup&category=integration) ·
[open the integration setup form](https://my.home-assistant.io/redirect/config_flow_start/?domain=mailru_cloud_backup)
(after install + restart).

**Auth:** an **app password** is required (account.mail.ru → Security →
Passwords for external apps, scope "Full access to Cloud"; two-factor auth must
be enabled). The regular account password does not work with WebDAV.

**Access boundary — honestly:** the folder is an organizational convention,
**not** an authorization boundary. A cloud-scoped app password can access the
**whole cloud** of the account (not Mail/Calendar). For true isolation, create
a **separate Mail.ru account** dedicated to backups and point the integration
at it (step-by-step recipe in the Russian section above).

**Notes:** 2 GiB per-file limit on the free plan; delete semantics
(trash vs permanent) are provisional until live gate 3; storage format is
compatible with the core [WebDAV](https://www.home-assistant.io/integrations/webdav/)
integration (same folder → both see each other's backups). Uninstalling the
integration leaves the cloud folder intact.

**Status:** mock-tested; live acceptance gates are tracked in
[`docs/live-gates.md`](docs/live-gates.md). MIT licensed.
