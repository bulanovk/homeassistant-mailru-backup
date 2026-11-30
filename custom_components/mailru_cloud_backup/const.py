"""Constants for the Mail.ru Cloud backup integration."""

DOMAIN = "mailru_cloud_backup"

WEBDAV_URL = "https://webdav.cloud.mail.ru"

CONF_EMAIL = "email"
CONF_APP_PASSWORD = "app_password"
CONF_INSTANCE_FOLDER = "instance_folder"

DEFAULT_BACKUP_FOLDER = "/Home Assistant Backups"

CHUNK_SIZE = 4 * 1024 * 1024
CACHE_TTL = 300
METADATA_DOWNLOAD_CONCURRENCY = 4
BACKUP_TIMEOUT_SECONDS = 12 * 3600
SETUP_TIMEOUT_SECONDS = 30

TO_REDACT = {CONF_APP_PASSWORD}

DATA_BACKUP_AGENT_LISTENERS = "mailru_cloud_backup_agent_listeners"
