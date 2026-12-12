"""Sending email through SMTP: default account, another account for one email, waiting or in the background."""
import logging
import smtplib
import socket
import ssl
import time
from concurrent.futures import Future
from dataclasses import dataclass
from email.utils import parseaddr
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union

from . import _background
from .channels import Channel
from .config import EmailConfig, resolve
from .errors import EmailError
from .message import EmailMessage, build, recipients
from .errors import ConfigurationError
from .templates import TemplateRenderer, render_with

logger = logging.getLogger('sythonlab_notifications')

ConfigOverride = Union[None, EmailConfig, Mapping[str, Any]]

# Failures worth another attempt: the connection, not the email, was the problem
_TRANSIENT = (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, smtplib.SMTPHeloError, ConnectionError,
              socket.timeout, TimeoutError)


@dataclass
class SendResult:
    """What was sent: the Message-ID of the email and everybody it went to."""
    message_id: str
    recipients: List[str]
    attempts: int = 1


def _open(config: EmailConfig) -> smtplib.SMTP:
    context = ssl.create_default_context()
    if not config.tls_verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    if config.use_ssl:
        server: smtplib.SMTP = smtplib.SMTP_SSL(config.host, config.resolved_port, timeout=config.timeout,
                                                context=context)
        server.ehlo()
    else:
        server = smtplib.SMTP(config.host, config.resolved_port, timeout=config.timeout)
        server.ehlo()
        if config.use_tls:
            try:
                server.starttls(context=context)
                server.ehlo()
            except smtplib.SMTPNotSupportedError as error:
                if not config.allow_insecure_fallback:
                    server.close()
                    raise EmailError(
                        f'{config.host} does not offer STARTTLS; the email was not sent. '
                        'Set allow_insecure_fallback only if sending without encryption is acceptable.') from error
                logger.warning('%s does not offer STARTTLS: the email goes out unencrypted', config.host)
    if config.username:
        server.login(config.username, config.password or '')
    return server


def _deliver(config: EmailConfig, mime, recipient_list: List[str]) -> int:
    """Sends the message, trying again after a transient failure. Returns the number of attempts."""
    attempt = 0
    while True:
        attempt += 1
        try:
            server = _open(config)
            try:
                server.send_message(mime, from_addr=parseaddr(str(mime['From']))[1], to_addrs=recipient_list)
            finally:
                try:
                    server.quit()
                except (smtplib.SMTPException, OSError):
                    server.close()
            return attempt
        except smtplib.SMTPResponseException as error:
            # 4xx: the server asked to try later; 5xx is final
            transient = 400 <= error.smtp_code < 500 or isinstance(error, _TRANSIENT)
            failure: Exception = error
        except _TRANSIENT as error:
            transient, failure = True, error
        except (smtplib.SMTPException, OSError) as error:
            transient, failure = False, error

        if not transient or attempt > config.retries:
            raise EmailError(f'The email could not be sent through {config.host}: {failure}') from failure
        wait = config.retry_delay * 2 ** (attempt - 1)
        logger.warning('Email attempt %d through %s failed (%s); trying again in %.1fs',
                       attempt, config.host, failure, wait)
        time.sleep(wait)


class EmailClient(Channel):
    """
    Sends emails through the account of the environment (EMAIL_*), or through another one for a given email.

        client = EmailClient()
        client.send(to='a@x.com', subject='Hi', html='<p>Hello</p>', attachments=['report.pdf'])
        client.send(to='b@x.com', subject='Hi', text='Hello', config={'host': 'smtp.other.com', 'sender': 'o@x.com'})
        future = client.send(to='c@x.com', subject='Hi', text='Hello', wait=False)   # in the background

    `config` accepts an EmailConfig (used as it is) or a dict (the default configuration with those values changed).
    """

    name = 'email'

    def __init__(self, config: Optional[EmailConfig] = None, template_dir: Union[None, str, Path] = None,
                 renderer: Any = None):
        if template_dir is not None and renderer is not None:
            raise ConfigurationError('Give template_dir (Jinja2 templates) or renderer (your own engine), not both')
        self._config = config
        self.template_dir = template_dir
        self._renderer: Any = renderer

    @property
    def config(self) -> EmailConfig:
        """The default account: the given one, or the one of the environment the first time it is needed."""
        if self._config is None:
            self._config = EmailConfig.from_env()
        return self._config

    def send(self, message: Optional[EmailMessage] = None, *, wait: bool = True, config: ConfigOverride = None,
             **fields: Any) -> Union[SendResult, 'Future[SendResult]']:
        """
        Sends an EmailMessage, or the one made from the keyword arguments (to, subject, html, text, cc, bcc, reply_to,
        attachments, inline_images, headers, sender, sender_name).

        wait=True (default) sends it and returns its SendResult, raising EmailError if it fails. wait=False queues it
        and returns a Future at once; a failure is logged and kept in the Future.
        """
        if message is None:
            message = EmailMessage(**fields)
        elif fields:
            raise EmailError('Give an EmailMessage or its fields as keyword arguments, not both')

        account = resolve(self.config, config)
        # Built here so that a wrong email fails at the call even when it is sent in the background
        mime = build(message, account)
        recipient_list = recipients(message)
        return self._dispatch(account, mime, recipient_list, wait)

    def send_template(self, template: str, context: Optional[Mapping[str, Any]] = None, *, wait: bool = True,
                      config: ConfigOverride = None, **fields: Any) -> Union[SendResult, 'Future[SendResult]']:
        """
        Sends the email rendered by the client's templates (a folder of Jinja2 ones, see TemplateRenderer, or its own
        `renderer`). `fields` are those of send().
        """
        if self._renderer is None:
            if self.template_dir is None:
                raise EmailError('EmailClient(template_dir=...) or EmailClient(renderer=...) is needed to send templates')
            self._renderer = TemplateRenderer(self.template_dir)
        # Rendered here, in the caller's thread, so what the engine reads from it (e.g. the active language) applies
        subject, html, text = render_with(self._renderer, template, context)
        return self.send(EmailMessage(subject=subject, html=html, text=text, **fields), wait=wait, config=config)

    def deliver(self, spec: Any, wait: bool) -> Any:
        """The Notifier's way in: an EmailMessage, or a dict of send() arguments (or of send_template() with `template`)."""
        if isinstance(spec, EmailMessage):
            return self.send(spec, wait=wait)
        fields = dict(spec)
        template = fields.pop('template', None)
        if template is not None:
            return self.send_template(template, fields.pop('context', None), wait=wait, **fields)
        return self.send(wait=wait, **fields)

    async def asend(self, message: Optional[EmailMessage] = None, *, config: ConfigOverride = None,
                    **fields: Any) -> SendResult:
        """`send()` for asyncio code (FastAPI...): it waits for the email without blocking the event loop."""
        return await _background.run_in_thread(self.send, message, wait=True, config=config, **fields)

    async def asend_template(self, template: str, context: Optional[Mapping[str, Any]] = None, *,
                             config: ConfigOverride = None, **fields: Any) -> SendResult:
        """`send_template()` for asyncio code: the template is rendered and sent in a worker thread."""
        return await _background.run_in_thread(self.send_template, template, context, wait=True, config=config,
                                               **fields)

    def _dispatch(self, account: EmailConfig, mime, recipient_list: List[str], wait: bool):
        def run() -> SendResult:
            attempts = _deliver(account, mime, recipient_list)
            logger.info('Email %s sent to %s', mime['Message-ID'], ', '.join(recipient_list))
            return SendResult(message_id=mime['Message-ID'], recipients=recipient_list, attempts=attempts)

        if wait:
            return run()
        return _background.submit(f'email to {", ".join(recipient_list)}', run)


_default: Optional[EmailClient] = None


def send_email(*args: Any, **kwargs: Any):
    """EmailClient().send(...) with a client shared by the process (its account is read from the environment)."""
    global _default
    if _default is None:
        _default = EmailClient()
    return _default.send(*args, **kwargs)
