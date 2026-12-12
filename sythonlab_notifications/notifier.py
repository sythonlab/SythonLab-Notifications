"""Notifying by email and/or Telegram with one call: what is given is sent, what is not given is skipped."""
import logging
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Union

from . import _background
from .config import EmailConfig, TelegramConfig
from .errors import ConfigurationError, NotificationError
from .mail import EmailClient, SendResult
from .message import EmailMessage
from .telegram import SentMessage, TelegramClient

logger = logging.getLogger('sythonlab_notifications')

EmailSpec = Union[EmailMessage, Mapping[str, Any]]
TelegramSpec = Union[str, Mapping[str, Any]]
CHANNELS = ('email', 'telegram')


class NotifierError(NotificationError):
    """One or more channels failed. `errors` has the exception of each, `result` what the others did."""

    def __init__(self, errors: Dict[str, Exception], result: 'NotificationResult'):
        super().__init__('; '.join(f'{channel}: {error}' for channel, error in errors.items()))
        self.errors = errors
        self.result = result


@dataclass
class NotificationResult:
    """What each channel did. A channel that was not asked for is None and is not in `errors`."""
    email: Optional[SendResult] = None
    telegram: Optional[SentMessage] = None
    errors: Dict[str, Exception] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def sent(self) -> List[str]:
        """The channels that went out."""
        return [channel for channel in CHANNELS if getattr(self, channel) is not None]

    def raise_for_errors(self) -> 'NotificationResult':
        if self.errors:
            raise NotifierError(self.errors, self)
        return self


class PendingNotification:
    """A notification sent in the background (wait=False): the Future of each channel asked for."""

    def __init__(self, futures: Dict[str, Future], errors: Dict[str, Exception]):
        self.email: Optional[Future] = futures.get('email')
        self.telegram: Optional[Future] = futures.get('telegram')
        self._errors = errors

    def done(self) -> bool:
        return all(future.done() for future in (self.email, self.telegram) if future is not None)

    def result(self, timeout: Optional[float] = None, raise_on_error: bool = True) -> NotificationResult:
        """Waits for both channels. Raises NotifierError if any failed, unless raise_on_error is False."""
        result = NotificationResult(errors=dict(self._errors))
        for channel in CHANNELS:
            future = getattr(self, channel)
            if future is None:
                continue
            try:
                setattr(result, channel, future.result(timeout=timeout))
            except Exception as error:
                result.errors[channel] = error
        return result.raise_for_errors() if raise_on_error else result


class Notifier:
    """
    Sends one notification by email and/or Telegram: give `email=` and/or `telegram=`; the channel you do not give is
    not used.

        notifier = Notifier()      # the email account and the bot of the environment

        notifier.send(
            email={"to": "ana@example.com", "subject": "Paid", "html": "<p>Paid</p>"},
            telegram="<b>Paid</b> itinerary 1234",
        )
        notifier.send(telegram="Server is up")                                    # only Telegram
        notifier.send(email={"template": "welcome", "context": {"name": "Ana"}, "to": "a@x.com"})

    `email` is an EmailMessage or a dict with the arguments of EmailClient.send() (or, with a "template" key, of
    EmailClient.send_template(), "context" included). `telegram` is the text, or a dict with the arguments of
    TelegramClient.send_message() ("text"), or with a "document" / "photo" key those of send_document() /
    send_photo(). So a channel can use another account, sender, bot or chat for this notification only
    (`config=`, `chat_id=`...).

    The channels are independent: if one fails the other is sent anyway. Then NotifierError is raised (its `result`
    has what did go out), or pass raise_on_error=False to get the NotificationResult with the `errors`.
    """

    def __init__(self, email: Union[None, EmailClient, EmailConfig] = None,
                 telegram: Union[None, TelegramClient, TelegramConfig] = None):
        self.email = email if isinstance(email, EmailClient) or hasattr(email, 'send') else EmailClient(email)
        self.telegram = telegram if isinstance(telegram, TelegramClient) or hasattr(telegram, 'send_message') \
            else TelegramClient(telegram)

    def send(self, *, email: Optional[EmailSpec] = None, telegram: Optional[TelegramSpec] = None, wait: bool = True,
             raise_on_error: bool = True) -> Union[NotificationResult, PendingNotification]:
        """
        Sends to the channels given. wait=True returns the NotificationResult; wait=False returns a
        PendingNotification at once (its .result() waits).
        """
        if email is None and telegram is None:
            raise ConfigurationError('Give email= and/or telegram=: there is nowhere to notify')

        started: Dict[str, Any] = {}
        errors: Dict[str, Exception] = {}
        for channel, spec in (('email', email), ('telegram', telegram)):
            if spec is None:
                continue
            try:
                started[channel] = getattr(self, f'_send_{channel}')(spec, wait)
            except Exception as error:
                # A channel that cannot even start does not stop the other one
                logger.warning('Notification by %s failed: %s', channel, error)
                errors[channel] = error

        if not wait:
            return PendingNotification(started, errors)
        result = NotificationResult(errors=errors, **started)
        return result.raise_for_errors() if raise_on_error else result

    async def asend(self, *, email: Optional[EmailSpec] = None, telegram: Optional[TelegramSpec] = None,
                    raise_on_error: bool = True) -> NotificationResult:
        """`send()` for asyncio code (FastAPI...): the channels go out in a worker thread, awaited without blocking."""
        return await _background.run_in_thread(self.send, email=email, telegram=telegram, wait=True,
                                               raise_on_error=raise_on_error)

    def _send_email(self, spec: EmailSpec, wait: bool):
        if isinstance(spec, EmailMessage):
            return self.email.send(spec, wait=wait)
        fields = dict(spec)
        template = fields.pop('template', None)
        if template is not None:
            return self.email.send_template(template, fields.pop('context', None), wait=wait, **fields)
        return self.email.send(wait=wait, **fields)

    def _send_telegram(self, spec: TelegramSpec, wait: bool):
        if isinstance(spec, str):
            return self.telegram.send_message(spec, wait=wait)
        fields = dict(spec)
        for kind, method in (('document', self.telegram.send_document), ('photo', self.telegram.send_photo)):
            if kind in fields:
                return method(fields.pop(kind), wait=wait, **fields)
        if 'text' not in fields:
            raise ConfigurationError('telegram= needs a text (or a document / photo)')
        return self.telegram.send_message(fields.pop('text'), wait=wait, **fields)
