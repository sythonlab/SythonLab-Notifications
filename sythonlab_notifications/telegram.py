"""Sending Telegram messages and files with a bot: default bot and chat, or another ones for one message."""
import html
import logging
import re
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import IO, Any, Dict, List, Mapping, Optional, Tuple, Union

import requests

from . import _background
from .channels import Channel
from .config import TelegramConfig, resolve
from .errors import ConfigurationError, TelegramError

logger = logging.getLogger('sythonlab_notifications')

ConfigOverride = Union[None, TelegramConfig, Mapping[str, Any]]
ChatId = Union[int, str]

MAX_MESSAGE_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024

# Telegram answers these when there is nothing left to delete (it is gone already, or too old / not ours to delete)
_NOT_DELETABLE = ('message to delete not found', "message can't be deleted", 'message identifier is not specified')


def escape_html(text: str) -> str:
    """Escapes what Telegram's HTML parse mode reads as markup (<, > and &): use it for the data you insert."""
    return html.escape(str(text), quote=False)


@dataclass
class SentMessage:
    """A message Telegram accepted. A long text is sent in several: the next ones are in `continuations`."""
    message_id: int
    chat_id: ChatId
    raw: Dict[str, Any] = field(repr=False, default_factory=dict)
    continuations: List['SentMessage'] = field(default_factory=list)

    @property
    def message_ids(self) -> List[int]:
        return [self.message_id] + [item.message_id for item in self.continuations]


_TAG = re.compile(r'<(/?)([a-zA-Z][a-zA-Z0-9-]*)\b[^>]*>')


def _scan(text: str, stack: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """The tags still open (name, the tag as written) after `text`, starting from those open before it."""
    stack = list(stack)
    for match in _TAG.finditer(text):
        name = match.group(2).lower()
        if not match.group(1):
            stack.append((name, match.group(0)))
        else:
            for index in range(len(stack) - 1, -1, -1):
                if stack[index][0] == name:
                    del stack[index:]
                    break
    return stack


def _closing(stack: List[Tuple[str, str]]) -> str:
    return ''.join(f'</{name}>' for name, _ in reversed(stack))


def _cut_point(text: str, limit: int) -> int:
    """Where to cut `text` so that the first part has at most `limit` characters: at a line break, else at a space."""
    cut = text.rfind('\n', 0, limit)
    if cut <= 0:
        cut = text.rfind(' ', 0, limit)
    return cut if cut > 0 else limit


def _split(text: str, limit: int = MAX_MESSAGE_LENGTH, html: bool = False) -> List[str]:
    """
    The text in pieces that fit a message, cut at a line break (or a space) when there is one. With `html`, every
    piece is valid HTML on its own: a tag open at the cut is closed at the end of the piece and opened again at the
    start of the next one, and a cut never falls inside a tag or an entity.
    """
    if not html:
        pieces: List[str] = []
        while len(text) > limit:
            cut = _cut_point(text, limit)
            pieces.append(text[:cut].rstrip('\n'))
            text = text[cut:].lstrip('\n')
        pieces.append(text)
        return [piece for piece in pieces if piece]

    pieces = []
    stack: List[Tuple[str, str]] = []
    while text:
        prefix = ''.join(raw for _, raw in stack)
        closing = _closing(_scan(text, stack))
        if len(prefix) + len(text) + len(closing) <= limit:
            pieces.append(prefix + text + closing)
            break
        room = limit - len(prefix)
        if room < 1:
            raise TelegramError('The open tags alone are longer than a Telegram message')
        cut = min(len(text), room)
        while True:
            cut = _cut_point(text, cut) if cut < len(text) else cut
            # Not in the middle of a tag or of an entity (&amp;)
            if text.rfind('<', 0, cut) > text.rfind('>', 0, cut):
                cut = text.rfind('<', 0, cut)
            amp = text.rfind('&', 0, cut)
            if amp > text.rfind(';', 0, cut) and cut - amp <= 10:
                cut = amp
            new_stack = _scan(text[:cut], stack)
            excess = len(prefix) + cut + len(_closing(new_stack)) - limit
            if cut <= 0:
                cut = room
                new_stack = _scan(text[:cut], stack)
                break
            if excess <= 0:
                break
            cut -= excess
        pieces.append(prefix + text[:cut].rstrip('\n') + _closing(new_stack))
        text = text[cut:].lstrip('\n')
        stack = new_stack
    return [piece for piece in pieces if piece]


class TelegramClient(Channel):
    """
    Writes through the bot of the environment (TELEGRAM_*), or through another one / to another chat for a given message.

        client = TelegramClient()
        client.send_message('<b>Paid</b> itinerary 1234')
        client.send_message('Alert', chat_id='-100123456')                     # another chat, same bot
        client.send_message('Alert', config={'bot_token': '123:abc'})          # another bot
        client.send_document('report.pdf', caption='Daily report')
        future = client.send_message('Hi', wait=False)                         # in the background

    `config` accepts a TelegramConfig (used as it is) or a dict (the default configuration with those values changed).
    """

    name = 'telegram'

    def __init__(self, config: Optional[TelegramConfig] = None):
        self._config = config

    @property
    def config(self) -> TelegramConfig:
        """The default bot: the given one, or the one of the environment the first time it is needed."""
        if self._config is None:
            self._config = TelegramConfig.from_env()
        return self._config

    # ---- public API ----------------------------------------------------------------------------------------------

    def send_message(self, text: str, *, chat_id: Optional[ChatId] = None, config: ConfigOverride = None,
                     parse_mode: Optional[str] = None, disable_web_page_preview: Optional[bool] = None,
                     disable_notification: Optional[bool] = None, reply_to_message_id: Optional[int] = None,
                     wait: bool = True) -> Union[SentMessage, 'Future[SentMessage]']:
        """
        Sends a text (a longer one than Telegram allows is split into several messages; in HTML mode each one is valid
        HTML on its own). Returns the SentMessage, or a
        Future of it when wait=False (a failure is then logged and kept in the Future).
        """
        bot = self._bot(config)
        options = {
            'chat_id': self._chat(bot, chat_id),
            'parse_mode': parse_mode if parse_mode is not None else bot.parse_mode,
            'disable_web_page_preview': (bot.disable_web_page_preview if disable_web_page_preview is None
                                         else disable_web_page_preview),
            'disable_notification': bot.disable_notification if disable_notification is None else disable_notification,
            'reply_to_message_id': reply_to_message_id,
        }

        def run() -> SentMessage:
            is_html = (options['parse_mode'] or '').upper() == 'HTML'
            sent = [self._send_text(bot, piece, options) for piece in _split(str(text), html=is_html)]
            if not sent:
                raise TelegramError('There is nothing to send: the text is empty')
            sent[0].continuations = sent[1:]
            return sent[0]

        return self._run(run, wait, f'telegram message to {options["chat_id"]}')

    def send_document(self, document: Union[str, bytes, IO[bytes]], *, filename: Optional[str] = None,
                      caption: Optional[str] = None, chat_id: Optional[ChatId] = None, config: ConfigOverride = None,
                      parse_mode: Optional[str] = None, disable_notification: Optional[bool] = None,
                      wait: bool = True) -> Union[SentMessage, 'Future[SentMessage]']:
        """Sends a file: a path, bytes (then give `filename`) or a file object."""
        return self._send_file('sendDocument', 'document', document, filename, caption, chat_id, config, parse_mode,
                               disable_notification, wait)

    def send_photo(self, photo: Union[str, bytes, IO[bytes]], *, filename: Optional[str] = None,
                   caption: Optional[str] = None, chat_id: Optional[ChatId] = None, config: ConfigOverride = None,
                   parse_mode: Optional[str] = None, disable_notification: Optional[bool] = None,
                   wait: bool = True) -> Union[SentMessage, 'Future[SentMessage]']:
        """Sends an image as a photo: a path, bytes (then give `filename`) or a file object."""
        return self._send_file('sendPhoto', 'photo', photo, filename, caption, chat_id, config, parse_mode,
                               disable_notification, wait)

    def deliver(self, spec: Any, wait: bool) -> Any:
        """The Notifier's way in: the text, or a dict of send_message() arguments ("text") or send_document / send_photo."""
        if isinstance(spec, str):
            return self.send_message(spec, wait=wait)
        fields = dict(spec)
        for kind, method in (('document', self.send_document), ('photo', self.send_photo)):
            if kind in fields:
                return method(fields.pop(kind), wait=wait, **fields)
        if 'text' not in fields:
            raise ConfigurationError('telegram= needs a text (or a document / photo)')
        return self.send_message(fields.pop('text'), wait=wait, **fields)

    async def asend_message(self, text: str, **options: Any) -> Union[SentMessage, List[SentMessage]]:
        """`send_message()` for asyncio code (FastAPI...): it waits for it without blocking the event loop."""
        return await _background.run_in_thread(self.send_message, text, wait=True, **options)

    async def asend_document(self, document: Union[str, bytes, IO[bytes]], **options: Any) -> SentMessage:
        """`send_document()` for asyncio code."""
        return await _background.run_in_thread(self.send_document, document, wait=True, **options)

    async def asend_photo(self, photo: Union[str, bytes, IO[bytes]], **options: Any) -> SentMessage:
        """`send_photo()` for asyncio code."""
        return await _background.run_in_thread(self.send_photo, photo, wait=True, **options)

    def delete_message(self, message_id: int, *, chat_id: Optional[ChatId] = None, config: ConfigOverride = None,
                       wait: bool = True) -> Union[bool, 'Future[bool]']:
        """
        Deletes a message. True when it was deleted; False when there was nothing to delete (it is gone already or
        Telegram does not let the bot delete it): trying again would not change that, so it is not an error.
        """
        bot = self._bot(config)
        data = {'chat_id': self._chat(bot, chat_id), 'message_id': message_id}

        def run() -> bool:
            try:
                self._call(bot, 'deleteMessage', data)
                return True
            except TelegramError as error:
                if error.status_code == 400 and any(text in str(error).lower() for text in _NOT_DELETABLE):
                    logger.warning('Telegram message %s of chat %s could not be deleted: %s',
                                   message_id, data['chat_id'], error)
                    return False
                raise

        return self._run(run, wait, f'telegram deletion of {message_id}')

    # ---- internals -----------------------------------------------------------------------------------------------

    def _bot(self, override: ConfigOverride) -> TelegramConfig:
        bot = resolve(self.config, override)
        if not bot.bot_token:
            raise ConfigurationError('There is no bot token: set TELEGRAM_BOT_TOKEN (or config={"bot_token": ...})')
        return bot

    @staticmethod
    def _chat(bot: TelegramConfig, chat_id: Optional[ChatId]) -> ChatId:
        chat = chat_id if chat_id is not None else bot.chat_id
        if chat in (None, ''):
            raise ConfigurationError('There is no chat: set TELEGRAM_CHAT_ID (or chat_id=...)')
        return chat

    @staticmethod
    def _run(function, wait: bool, label: str):
        return function() if wait else _background.submit(label, function)

    def _send_text(self, bot: TelegramConfig, text: str, options: Mapping[str, Any]) -> SentMessage:
        data = {key: value for key, value in options.items() if value not in (None, False, '')}
        data['text'] = text
        result = self._call(bot, 'sendMessage', data)
        return SentMessage(message_id=result['message_id'], chat_id=result['chat']['id'], raw=result)

    def _send_file(self, method: str, field_name: str, content, filename, caption, chat_id, config, parse_mode,
                   disable_notification, wait):
        bot = self._bot(config)
        data: Dict[str, Any] = {'chat_id': self._chat(bot, chat_id)}
        if caption:
            if len(caption) > MAX_CAPTION_LENGTH:
                raise TelegramError(f'The caption has {len(caption)} characters; Telegram allows {MAX_CAPTION_LENGTH}')
            data['caption'] = caption
            mode = parse_mode if parse_mode is not None else bot.parse_mode
            if mode:
                data['parse_mode'] = mode
        if (bot.disable_notification if disable_notification is None else disable_notification):
            data['disable_notification'] = True

        if isinstance(content, str):
            with open(content, 'rb') as file:
                payload = file.read()
            name = filename or content.replace('\\', '/').rsplit('/', 1)[-1]
        else:
            payload = content if isinstance(content, (bytes, bytearray)) else content.read()
            name = filename or getattr(content, 'name', None) or field_name
            name = str(name).replace('\\', '/').rsplit('/', 1)[-1]

        def run() -> SentMessage:
            result = self._call(bot, method, data, files={field_name: (name, payload)})
            return SentMessage(message_id=result['message_id'], chat_id=result['chat']['id'], raw=result)

        return self._run(run, wait, f'telegram {field_name} to {data["chat_id"]}')

    def _call(self, bot: TelegramConfig, method: str, data: Mapping[str, Any],
              files: Optional[Mapping[str, Tuple[str, bytes]]] = None) -> Dict[str, Any]:
        """
        One Bot API request. A connection that could not be made, a 429 (waiting what Telegram asks) and a 5xx are tried
        again; a timeout after sending is not, as the message may have arrived and would be sent twice.
        """
        url = f'{bot.api_url}/bot{bot.bot_token}/{method}'
        attempt = 0
        while True:
            attempt += 1
            try:
                response = requests.post(url, data=data, files=files, timeout=bot.timeout)
            except (requests.ConnectionError, requests.ConnectTimeout) as error:
                if attempt > bot.retries:
                    raise TelegramError(f'Telegram could not be reached: {self._mask(bot, error)}') from None
                self._pause(bot, attempt, None, f'could not connect ({self._mask(bot, error)})')
                continue
            except requests.RequestException as error:
                raise TelegramError(f'The {method} request failed: {self._mask(bot, error)}') from None

            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.status_code == 200 and body.get('ok'):
                return body['result']

            description = body.get('description') or response.text[:200] or 'no description'
            retry_after = (body.get('parameters') or {}).get('retry_after')
            retryable = response.status_code == 429 or response.status_code >= 500
            if retryable and attempt <= bot.retries:
                self._pause(bot, attempt, retry_after, f'answered {response.status_code}')
                continue
            raise TelegramError(f'Telegram refused {method}: {description}', response.status_code, retry_after)

    @staticmethod
    def _pause(bot: TelegramConfig, attempt: int, retry_after: Optional[float], reason: str) -> None:
        wait = float(retry_after) if retry_after else bot.retry_delay * 2 ** (attempt - 1)
        logger.warning('Telegram attempt %d %s; trying again in %.1fs', attempt, reason, wait)
        time.sleep(wait)

    @staticmethod
    def _mask(bot: TelegramConfig, error: Exception) -> str:
        """The error without the bot token, which the request URL (and so its message) carries."""
        return str(error).replace(str(bot.bot_token), '***')


_default: Optional[TelegramClient] = None


def send_telegram(*args: Any, **kwargs: Any):
    """TelegramClient().send_message(...) with a client shared by the process (its bot is read from the environment)."""
    global _default
    if _default is None:
        _default = TelegramClient()
    return _default.send_message(*args, **kwargs)
