"""The configuration of the email account and of the Telegram bot, read from environment variables."""
from dataclasses import dataclass, replace
from typing import Any, Mapping, Optional, Union

from . import _env
from .errors import ConfigurationError


@dataclass(frozen=True)
class EmailConfig:
    """
    One SMTP account and how to send through it.

    EmailConfig.from_env() reads the default one (EMAIL_HOST, EMAIL_PORT, EMAIL_USER, EMAIL_PASSWORD, EMAIL_USE_TLS,
    EMAIL_USE_SSL, EMAIL_TLS_VERIFY, EMAIL_SENDER, EMAIL_SENDER_NAME, EMAIL_TIMEOUT, EMAIL_RETRIES); EmailConfig.from_env('REPORTS_EMAIL')
    reads the same names with another prefix (REPORTS_EMAIL_HOST...). `replace` gives a copy with some values changed.
    """
    host: str = 'localhost'
    port: Optional[int] = None
    username: Optional[str] = None
    password: Optional[str] = None
    # STARTTLS after connecting (port 587)
    use_tls: bool = False
    # TLS from the start (port 465)
    use_ssl: bool = False
    sender: Optional[str] = None
    sender_name: Optional[str] = None
    timeout: float = 30.0
    # Extra attempts after a transient failure (connection lost, 4xx answer), with a growing wait
    retries: int = 2
    retry_delay: float = 1.0
    # Check the certificate of the server. Off only for a development server with a self-signed one
    tls_verify: bool = True
    # Send in the clear when the server does not offer STARTTLS. Off: the email is not sent (nobody reads it twice)
    allow_insecure_fallback: bool = False

    def __post_init__(self) -> None:
        if self.use_tls and self.use_ssl:
            raise ConfigurationError('use_tls (STARTTLS) and use_ssl (TLS from the start) are exclusive')
        if self.retries < 0:
            raise ConfigurationError('retries cannot be negative')

    @property
    def resolved_port(self) -> int:
        if self.port:
            return self.port
        return 465 if self.use_ssl else 587 if self.use_tls else 25

    @property
    def from_address(self) -> str:
        sender = self.sender or (self.username if self.username and '@' in self.username else None)
        if not sender:
            raise ConfigurationError('There is no sender: set EMAIL_SENDER (or sender=...)')
        return sender

    @classmethod
    def from_env(cls, prefix: str = 'EMAIL') -> 'EmailConfig':
        def name(suffix: str) -> str:
            return f'{prefix}_{suffix}'

        port = _env.get(name('PORT'))
        return cls(
            host=_env.get(name('HOST'), 'localhost'),
            port=_env.get_int(name('PORT'), 0) if port else None,
            username=_env.get(name('USER')),
            password=_env.get(name('PASSWORD')),
            use_tls=_env.get_bool(name('USE_TLS')),
            use_ssl=_env.get_bool(name('USE_SSL')),
            sender=_env.get(name('SENDER')),
            sender_name=_env.get(name('SENDER_NAME')),
            timeout=_env.get_float(name('TIMEOUT'), 30.0),
            retries=_env.get_int(name('RETRIES'), 2),
            retry_delay=_env.get_float(name('RETRY_DELAY'), 1.0),
            tls_verify=_env.get_bool(name('TLS_VERIFY'), True),
            allow_insecure_fallback=_env.get_bool(name('ALLOW_INSECURE_FALLBACK')),
        )

    def replace(self, **changes: Any) -> 'EmailConfig':
        return replace(self, **changes)

    def __repr__(self) -> str:
        # The password never reaches a log
        return (f'EmailConfig(host={self.host!r}, port={self.resolved_port}, username={self.username!r}, '
                f'password={"***" if self.password else None}, use_tls={self.use_tls}, use_ssl={self.use_ssl}, '
                f'sender={self.sender!r})')


@dataclass(frozen=True)
class TelegramConfig:
    """
    One bot and the chat it writes to by default.

    TelegramConfig.from_env() reads TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TELEGRAM_PARSE_MODE, TELEGRAM_TIMEOUT,
    TELEGRAM_RETRIES and TELEGRAM_API_URL; TelegramConfig.from_env('ALERTS_TELEGRAM') reads the same names with another
    prefix (ALERTS_TELEGRAM_BOT_TOKEN...).
    """
    bot_token: Optional[str] = None
    chat_id: Optional[Union[int, str]] = None
    parse_mode: Optional[str] = 'HTML'
    timeout: float = 15.0
    # Extra attempts after a connection that could not be made, a 429 (rate limit) or a 5xx answer
    retries: int = 3
    retry_delay: float = 1.0
    api_url: str = 'https://api.telegram.org'
    disable_web_page_preview: bool = False
    disable_notification: bool = False

    @classmethod
    def from_env(cls, prefix: str = 'TELEGRAM') -> 'TelegramConfig':
        def name(suffix: str) -> str:
            return f'{prefix}_{suffix}'

        return cls(
            bot_token=_env.get(name('BOT_TOKEN')),
            chat_id=_env.get(name('CHAT_ID')),
            parse_mode=_env.get(name('PARSE_MODE'), 'HTML'),
            timeout=_env.get_float(name('TIMEOUT'), 15.0),
            retries=_env.get_int(name('RETRIES'), 3),
            retry_delay=_env.get_float(name('RETRY_DELAY'), 1.0),
            api_url=_env.get(name('API_URL'), 'https://api.telegram.org').rstrip('/'),
            disable_web_page_preview=_env.get_bool(name('DISABLE_WEB_PAGE_PREVIEW')),
            disable_notification=_env.get_bool(name('DISABLE_NOTIFICATION')),
        )

    def replace(self, **changes: Any) -> 'TelegramConfig':
        return replace(self, **changes)

    def __repr__(self) -> str:
        # The token never reaches a log
        return (f'TelegramConfig(bot_token={"***" if self.bot_token else None}, chat_id={self.chat_id!r}, '
                f'parse_mode={self.parse_mode!r}, api_url={self.api_url!r})')


def resolve(default, override: Union[None, Any, Mapping[str, Any]]):
    """
    The configuration of one send: `override` when it is a configuration, the default one with those values changed
    when it is a dict, or the default one when it is None.
    """
    if override is None:
        return default
    if isinstance(override, Mapping):
        return default.replace(**override)
    return override
