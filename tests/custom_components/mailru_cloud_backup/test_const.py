"""Tests for component constants."""


def test_domain_and_url():
    from custom_components.mailru_cloud_backup import const

    assert const.DOMAIN == "mailru_cloud_backup"
    assert const.WEBDAV_URL == "https://webdav.cloud.mail.ru"
    assert const.CHUNK_SIZE == 4194304
