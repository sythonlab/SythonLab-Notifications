"""Reading the configuration from environment variables."""
import os
from typing import Optional

from .errors import ConfigurationError

_TRUE = {'1', 'true', 'yes', 'on', 'y', 't'}
_FALSE = {'0', 'false', 'no', 'off', 'n', 'f', ''}


def get(name: str, default: Optional[str] = None) -> Optional[str]:
    """The variable when it is set and not empty, otherwise `default`."""
    value = os.environ.get(name)
    return value if value not in (None, '') else default


def get_bool(name: str, default: bool = False) -> bool:
    value = get(name)
    if value is None:
        return default
    value = value.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ConfigurationError(f'{name} must be a boolean (1/0, true/false, yes/no), got {value!r}')


def get_int(name: str, default: int) -> int:
    value = get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        raise ConfigurationError(f'{name} must be an integer, got {value!r}') from None


def get_float(name: str, default: float) -> float:
    value = get(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        raise ConfigurationError(f'{name} must be a number, got {value!r}') from None


def load_env(path: Optional[str] = None, override: bool = False) -> bool:
    """
    Loads a .env file into the environment (needs python-dotenv: pip install sythonlab-notifications[dotenv]).
    The package never does it by itself: call it once at startup if you keep your settings in a .env file.
    """
    try:
        from dotenv import find_dotenv, load_dotenv
    except ImportError:
        raise ConfigurationError(
            'python-dotenv is not installed: pip install "sythonlab-notifications[dotenv]"') from None
    return load_dotenv(path or find_dotenv(usecwd=True), override=override)
