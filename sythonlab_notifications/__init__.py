"""Sython Lab Notifications: emails (SMTP) and Telegram messages, configured with environment variables."""
import logging
from importlib import metadata

from ._background import wait_for_pending
from ._env import load_env
from .channels import Channel
from .config import EmailConfig, TelegramConfig
from .errors import ConfigurationError, EmailError, NotificationError, TelegramError
from .mail import EmailClient, SendResult, send_email
from .message import Attachment, EmailMessage, InlineImage, html_to_text
from .notifier import NotificationResult, Notifier, NotifierError, PendingNotification
from .telegram import SentMessage, TelegramClient, escape_html, send_telegram

logging.getLogger('sythonlab_notifications').addHandler(logging.NullHandler())

try:
    __version__ = metadata.version('sythonlab-notifications')
except metadata.PackageNotFoundError:  # running from a checkout that is not installed
    __version__ = '0.0.0'

__all__ = [
    'Attachment', 'Channel', 'ConfigurationError', 'EmailClient', 'EmailConfig', 'EmailError', 'EmailMessage', 'InlineImage',
    'NotificationError', 'NotificationResult', 'Notifier', 'NotifierError', 'PendingNotification', 'SendResult',
    'SentMessage', 'TelegramClient', 'TelegramConfig', 'TelegramError', 'escape_html', 'html_to_text', 'load_env',
    'send_email', 'send_telegram', 'wait_for_pending',
]
