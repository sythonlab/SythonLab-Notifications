import asyncio
import smtplib
import threading

import pytest

from sythonlab_notifications import EmailClient, NotifierError, TelegramClient
from test_mail import FakeSMTP
from test_notifier import BOT, EMAIL, backends, notifier  # noqa: F401  (backends patches smtplib and requests)


async def _both(*coroutines):
    await asyncio.gather(*(coroutine() for coroutine in coroutines))


def run(coroutine):
    return asyncio.run(coroutine)


def test_asend_sends_an_email():
    result = run(EmailClient(EMAIL).asend(to='a@example.com', subject='Hi', text='Hello'))
    assert result.recipients == ['a@example.com']
    assert FakeSMTP.instances[0].sent[0][0]['Subject'] == 'Hi'


def test_asend_template_renders_and_sends():
    client = EmailClient(EMAIL, renderer=lambda name, context: (f'Hi {context["name"]}', '<p>x</p>'))
    run(client.asend_template('welcome', {'name': 'Ana'}, to='a@example.com'))
    assert FakeSMTP.instances[0].sent[0][0]['Subject'] == 'Hi Ana'


def test_asend_message_sends_to_telegram(backends):
    sent = run(TelegramClient(BOT).asend_message('<b>Hi</b>'))
    assert sent.message_id == 1 and backends.calls[0]['data']['text'] == '<b>Hi</b>'


def test_the_notifier_asend_uses_both_channels(backends):
    result = run(notifier().asend(email={'to': 'a@example.com', 'subject': 'Hi', 'text': 'x'}, telegram='Hi'))
    assert result.sent == ['email', 'telegram']


def test_the_notifier_asend_raises_when_a_channel_fails_but_sends_the_other(backends):
    backends.responses = [RuntimeError('boom')]
    with pytest.raises(NotifierError) as failure:
        run(notifier().asend(email={'to': 'a@example.com', 'subject': 'Hi', 'text': 'x'}, telegram='Hi'))
    assert list(failure.value.errors) == ['telegram'] and failure.value.result.email is not None
    assert not run(notifier().asend(telegram='Hi', raise_on_error=False)).errors


def test_a_slow_server_does_not_block_the_event_loop(monkeypatch):
    class Slow(FakeSMTP):
        def send_message(self, *args, **kwargs):
            threading.Event().wait(0.4)  # time.sleep is patched by the fixture
            super().send_message(*args, **kwargs)

    monkeypatch.setattr(smtplib, 'SMTP', Slow)
    events = []

    async def ticker():
        for _ in range(8):
            await asyncio.sleep(0.05)
            events.append('tick')

    async def email():
        await EmailClient(EMAIL).asend(to='a@example.com', subject='Hi', text='x')
        events.append('email')

    run(_both(email, ticker))
    # The loop kept running (ticks) while the email was still being sent; blocked, the email would come first
    assert events.index('email') >= 4
