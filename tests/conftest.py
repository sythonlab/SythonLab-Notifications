import pytest

ENV_PREFIXES = ('EMAIL_', 'REPORTS_EMAIL_', 'TELEGRAM_', 'ALERTS_TELEGRAM_')


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    """Tests start without any of the package's variables, whatever the machine has set."""
    import os
    for name in list(os.environ):
        if name.startswith(ENV_PREFIXES):
            monkeypatch.delenv(name)
