"""
Django integration: the emails are Django templates, rendered in the language of each email, and the notifier is built
from `settings.NOTIFICATIONS` (pip install "sythonlab-notifications[django]").

    # settings.py
    NOTIFICATIONS = {
        "EMAIL": {"host": "smtp.example.com", "port": 587, "use_tls": True, "sender": "no-reply@example.com"},
        "TELEGRAM": {"bot_token": "123:abc", "chat_id": "-1001234"},
        # The templates are <folder>/<name>/<subject>, <html> and, if given, <text>; the defaults are these
        "TEMPLATES": {"folder": "emails", "subject": "subject.html", "html": "html_content.html", "text": None,
                      "context": "myproject.emails.extra_context"},
    }

    # anywhere
    from sythonlab_notifications.contrib.django import notifier

    notifier.send(email={"template": "welcome", "to": user.email, "context": {"user": user, "language": "es"}})

A section left out of NOTIFICATIONS is read from the environment (EMAIL_*, TELEGRAM_*) as everywhere else, and the
Notifier is built the first time it is used, so importing this module does not need the settings.
"""
import functools
from typing import Any, Callable, Mapping, Optional, Tuple

try:
    from django.conf import settings as django_settings
    from django.template import TemplateDoesNotExist, TemplateSyntaxError
    from django.template.loader import render_to_string
    from django.utils import translation
    from django.utils.module_loading import import_string
except ImportError as error:  # pragma: no cover - only without Django
    raise ImportError('The Django integration needs Django: pip install "sythonlab-notifications[django]"') from error

from ..config import EmailConfig, TelegramConfig
from ..errors import ConfigurationError, EmailError
from ..mail import EmailClient
from ..notifier import Notifier
from ..telegram import TelegramClient

ExtraContext = Callable[[dict], Optional[Mapping[str, Any]]]


class DjangoRenderer:
    """
    Renders the email `name` from Django templates: <folder>/<name>/<subject>, <html> and, when `text` is given, <text>
    (without it the plain text part is made from the HTML).

    `language_key` is the key of the context that carries the language of the email (it is not given to the
    templates); without it the active language is used. `context` is a function that receives the context (a copy) and
    returns the one to render, or changes it in place: for what every email needs (the site name, URLs, the design).
    """

    def __init__(self, folder: str = 'emails', subject: str = 'subject.html', html: str = 'html_content.html',
                 text: Optional[str] = None, context: Optional[ExtraContext] = None,
                 language_key: str = 'language'):
        self.folder = folder.strip('/')
        self.subject = subject
        self.html = html
        self.text = text
        self.context = context
        self.language_key = language_key

    def _path(self, name: str, file: str) -> str:
        return f'{self.folder}/{name}/{file}' if self.folder else f'{name}/{file}'

    def render(self, name: str, context: Optional[Mapping[str, Any]] = None) -> Tuple[str, str, Optional[str]]:
        """(subject, html, text) of the template `name`."""
        values = dict(context or {})
        if self.context is not None:
            result = self.context(values)
            values = dict(result) if result is not None else values
        language = values.pop(self.language_key, None) or translation.get_language()
        try:
            with translation.override(language):
                subject = render_to_string(self._path(name, self.subject), values)
                html = render_to_string(self._path(name, self.html), values)
                text = render_to_string(self._path(name, self.text), values) if self.text else None
        except TemplateDoesNotExist as error:
            raise EmailError(f'The email template {name!r} has no {error}') from error
        except TemplateSyntaxError as error:
            raise EmailError(f'The email template {name!r} could not be rendered: {error}') from error
        return ' '.join(subject.split()), html, text

    __call__ = render


def _renderer(templates: Optional[Mapping[str, Any]]) -> DjangoRenderer:
    options = dict(templates or {})
    extra = options.pop('context', None)
    if isinstance(extra, str):
        extra = import_string(extra)
    try:
        return DjangoRenderer(context=extra, **options)
    except TypeError as error:
        raise ConfigurationError(f'NOTIFICATIONS["TEMPLATES"] is not valid: {error}') from error


def _section(config: Mapping[str, Any], key: str, factory: Callable[..., Any]):
    value = config.get(key)
    if value is None:
        return None
    if isinstance(value, Mapping):
        try:
            return factory(**value)
        except TypeError as error:
            raise ConfigurationError(f'NOTIFICATIONS[{key!r}] is not valid: {error}') from error
    return value


def build_notifier(config: Optional[Mapping[str, Any]] = None) -> Notifier:
    """A Notifier from `config` (default: settings.NOTIFICATIONS): the email account, the bot and the templates."""
    if config is None:
        config = getattr(django_settings, 'NOTIFICATIONS', None) or {}
    email_config = _section(config, 'EMAIL', EmailConfig)
    telegram_config = _section(config, 'TELEGRAM', TelegramConfig)
    email = EmailClient(email_config, renderer=_renderer(config.get('TEMPLATES')))
    telegram = TelegramClient(telegram_config) if telegram_config is not None else None
    return Notifier(email=email, telegram=telegram)


@functools.lru_cache(maxsize=None)
def get_notifier() -> Notifier:
    """The Notifier of settings.NOTIFICATIONS, built once."""
    return build_notifier()


class _LazyNotifier:
    """`notifier.send(...)` without building anything at import time."""

    def __getattr__(self, name: str) -> Any:
        return getattr(get_notifier(), name)

    def __repr__(self) -> str:
        return '<notifier of settings.NOTIFICATIONS>'


notifier = _LazyNotifier()
