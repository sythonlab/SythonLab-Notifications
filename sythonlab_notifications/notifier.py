"""Notifying through one or several channels with one call: what is given is sent, what is not given is skipped."""
import logging
import re
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Union

from . import _background
from .channels import Channel
from .config import EmailConfig, TelegramConfig
from .errors import ConfigurationError, NotificationError
from .mail import EmailClient, SendResult
from .telegram import SentMessage, TelegramClient

logger = logging.getLogger('sythonlab_notifications')

_NAME = re.compile(r'^[a-z][a-z0-9_]*$')
# Keywords of Notifier.send() that a channel cannot take as its name
_RESERVED = {'wait', 'raise_on_error'}


class NotifierError(NotificationError):
    """One or more channels failed. `errors` has the exception of each, `result` what the others did."""

    def __init__(self, errors: Dict[str, Exception], result: 'NotificationResult'):
        super().__init__('; '.join(f'{channel}: {error}' for channel, error in errors.items()))
        self.errors = errors
        self.result = result


@dataclass
class NotificationResult:
    """
    What each channel did, by its name (`result['email']`, or `result.email` / `result.telegram`). A channel that was
    not asked for is None and is not in `errors`.
    """
    results: Dict[str, Any] = field(default_factory=dict)
    errors: Dict[str, Exception] = field(default_factory=dict)

    def __getitem__(self, channel: str) -> Any:
        return self.results.get(channel)

    @property
    def email(self) -> Optional[SendResult]:
        return self.results.get('email')

    @property
    def telegram(self) -> Optional[SentMessage]:
        return self.results.get('telegram')

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def sent(self) -> List[str]:
        """The channels that went out."""
        return list(self.results)

    def raise_for_errors(self) -> 'NotificationResult':
        if self.errors:
            raise NotifierError(self.errors, self)
        return self


class PendingNotification:
    """A notification sent in the background (wait=False): the Future of each channel asked for."""

    def __init__(self, futures: Dict[str, Future], errors: Dict[str, Exception]):
        self.futures = futures
        self._errors = errors

    def __getitem__(self, channel: str) -> Optional[Future]:
        return self.futures.get(channel)

    @property
    def email(self) -> Optional[Future]:
        return self.futures.get('email')

    @property
    def telegram(self) -> Optional[Future]:
        return self.futures.get('telegram')

    def done(self) -> bool:
        return all(future.done() for future in self.futures.values())

    def result(self, timeout: Optional[float] = None, raise_on_error: bool = True) -> NotificationResult:
        """Waits for every channel. Raises NotifierError if any failed, unless raise_on_error is False."""
        result = NotificationResult(errors=dict(self._errors))
        for channel, future in self.futures.items():
            try:
                result.results[channel] = future.result(timeout=timeout)
            except Exception as error:
                result.errors[channel] = error
        return result.raise_for_errors() if raise_on_error else result


class Notifier:
    """
    Sends one notification through one or several channels: give `<channel>=` for each one you want; the channels you
    do not give are not used. Email and Telegram come with the package:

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

    Another channel is a subclass of `Channel` (see channels.py), given with `channels=` or `register()`, and used
    with its name as the keyword: `Notifier(channels={"slack": Slack()}).send(slack="Deployed")`.

    The channels are independent: if one fails the others are sent anyway. Then NotifierError is raised (its
    `result` has what did go out), or pass raise_on_error=False to get the NotificationResult with the `errors`.
    """

    def __init__(self, email: Union[None, EmailClient, EmailConfig] = None,
                 telegram: Union[None, TelegramClient, TelegramConfig] = None, *,
                 channels: Optional[Mapping[str, Channel]] = None):
        self.channels: Dict[str, Channel] = {}
        self.register(email if isinstance(email, EmailClient) or hasattr(email, 'send') else EmailClient(email),
                      'email')
        self.register(telegram if isinstance(telegram, TelegramClient) or hasattr(telegram, 'send_message')
                      else TelegramClient(telegram), 'telegram')
        for name, channel in (channels or {}).items():
            self.register(channel, name)

    def register(self, channel: Channel, name: Optional[str] = None) -> Channel:
        """Adds a channel (or replaces the one with its name). Its name is `name`, or the `name` of the channel."""
        name = name or getattr(channel, 'name', '')
        if not name or not _NAME.match(name):
            raise ConfigurationError(f'A channel needs a name of lowercase letters, digits and underscores, got {name!r}')
        if name in _RESERVED:
            raise ConfigurationError(f'{name!r} cannot be the name of a channel: it is an argument of send()')
        if not callable(getattr(channel, 'deliver', None)):
            raise ConfigurationError(f'The channel {name!r} must be a Channel (it has no deliver(spec, wait))')
        self.channels[name] = channel
        return channel

    # The two that come with the package, as attributes (notifier.email.send(...))
    @property
    def email(self) -> EmailClient:
        return self.channels['email']  # type: ignore[return-value]

    @property
    def telegram(self) -> TelegramClient:
        return self.channels['telegram']  # type: ignore[return-value]

    def _chosen(self, specs: Mapping[str, Any]) -> Dict[str, Any]:
        unknown = [name for name in specs if name not in self.channels]
        if unknown:
            raise ConfigurationError(
                f'Unknown channel {", ".join(map(repr, unknown))}: this notifier has {", ".join(self.channels)}')
        chosen = {name: specs[name] for name in self.channels if specs.get(name) is not None}
        if not chosen:
            raise ConfigurationError(
                f'Give {" and/or ".join(f"{name}=" for name in self.channels)}: there is nowhere to notify')
        return chosen

    def send(self, *, wait: bool = True, raise_on_error: bool = True,
             **specs: Any) -> Union[NotificationResult, PendingNotification]:
        """
        Sends to the channels given (`email=...`, `telegram=...`, or any registered one). wait=True returns the
        NotificationResult; wait=False returns a PendingNotification at once (its .result() waits).
        """
        chosen = self._chosen(specs)
        started: Dict[str, Any] = {}
        errors: Dict[str, Exception] = {}
        for name, spec in chosen.items():
            try:
                started[name] = self.channels[name].deliver(spec, wait)
            except Exception as error:
                # A channel that cannot even start does not stop the other ones
                logger.warning('Notification by %s failed: %s', name, error)
                errors[name] = error
        if not wait:
            return PendingNotification(started, errors)
        result = NotificationResult(results=started, errors=errors)
        return result.raise_for_errors() if raise_on_error else result

    async def asend(self, *, raise_on_error: bool = True, **specs: Any) -> NotificationResult:
        """`send()` for asyncio code (FastAPI...): the channels go out in a worker thread, awaited without blocking."""
        return await _background.run_in_thread(self.send, wait=True, raise_on_error=raise_on_error, **specs)
