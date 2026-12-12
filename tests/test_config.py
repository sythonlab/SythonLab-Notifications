import pytest

from sythonlab_notifications import ConfigurationError, EmailConfig, TelegramConfig
from sythonlab_notifications.config import resolve


def test_email_defaults_and_port_by_security():
    config = EmailConfig()
    assert (config.host, config.resolved_port) == ('localhost', 25)
    assert EmailConfig(use_tls=True).resolved_port == 587
    assert EmailConfig(use_ssl=True).resolved_port == 465
    assert EmailConfig(port=1025).resolved_port == 1025


def test_email_from_env(monkeypatch):
    monkeypatch.setenv('EMAIL_HOST', 'smtp.example.com')
    monkeypatch.setenv('EMAIL_PORT', '2525')
    monkeypatch.setenv('EMAIL_USER', 'bot@example.com')
    monkeypatch.setenv('EMAIL_PASSWORD', 's3cret')
    monkeypatch.setenv('EMAIL_USE_TLS', 'true')
    monkeypatch.setenv('EMAIL_SENDER_NAME', 'Example')
    config = EmailConfig.from_env()
    assert (config.host, config.port, config.use_tls, config.sender_name) == ('smtp.example.com', 2525, True, 'Example')
    # With no EMAIL_SENDER the user is the sender, when it is an address
    assert config.from_address == 'bot@example.com'


def test_email_second_account_with_another_prefix(monkeypatch):
    monkeypatch.setenv('EMAIL_HOST', 'main.example.com')
    monkeypatch.setenv('REPORTS_EMAIL_HOST', 'reports.example.com')
    assert EmailConfig.from_env('REPORTS_EMAIL').host == 'reports.example.com'
    assert EmailConfig.from_env().host == 'main.example.com'


def test_email_rejects_tls_and_ssl_together_and_bad_values(monkeypatch):
    with pytest.raises(ConfigurationError):
        EmailConfig(use_tls=True, use_ssl=True)
    monkeypatch.setenv('EMAIL_PORT', 'abc')
    with pytest.raises(ConfigurationError):
        EmailConfig.from_env()


def test_email_without_sender_fails_when_asked_for_it():
    with pytest.raises(ConfigurationError):
        EmailConfig().from_address


def test_secrets_are_not_in_the_repr():
    assert 's3cret' not in repr(EmailConfig(password='s3cret'))
    assert '123:abc' not in repr(TelegramConfig(bot_token='123:abc'))


def test_telegram_from_env(monkeypatch):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '123:abc')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-100')
    monkeypatch.setenv('TELEGRAM_API_URL', 'http://bot-api.local/')
    config = TelegramConfig.from_env()
    assert (config.bot_token, config.chat_id, config.parse_mode, config.api_url) == \
        ('123:abc', '-100', 'HTML', 'http://bot-api.local')


def test_resolve_accepts_none_a_config_or_a_dict():
    default = EmailConfig(host='a')
    assert resolve(default, None) is default
    other = EmailConfig(host='b')
    assert resolve(default, other) is other
    assert resolve(default, {'host': 'c'}).host == 'c'
    assert default.host == 'a'


def test_tls_verification_is_on_unless_turned_off(monkeypatch):
    assert EmailConfig.from_env().tls_verify is True
    monkeypatch.setenv('EMAIL_TLS_VERIFY', '0')
    assert EmailConfig.from_env().tls_verify is False
