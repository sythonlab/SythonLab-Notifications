"""Errors raised by the package. Every one derives from NotificationError."""
from typing import Optional


class NotificationError(Exception):
    """Base class of every error of this package."""


class ConfigurationError(NotificationError):
    """The configuration (environment variables or arguments) is incomplete or invalid."""


class EmailError(NotificationError):
    """An email could not be built or sent."""


class TelegramError(NotificationError):
    """Telegram refused or could not receive a request."""

    def __init__(self, message: str, status_code: Optional[int] = None, retry_after: Optional[float] = None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after
