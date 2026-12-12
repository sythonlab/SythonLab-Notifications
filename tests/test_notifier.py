import smtplib
from concurrent.futures import Future

import pytest
import requests

from sythonlab_notifications import (ConfigurationError, EmailClient, EmailConfig, EmailError, EmailMessage,
                                     Notifier, NotifierError, TelegramClient, TelegramConfig, TelegramError)
from test_mail import FakeSMTP  # noqa: F401  (its fixture patches smtplib for this module too)
from test_telegram import FakeResponse, ok

EMAIL = EmailConfig(host='smtp.test', sender='main@example.com', retries=0)
BOT = TelegramConfig(bot_token='111:main', chat_id='-100', retries=0)


@pytest.fixture(autouse=True)
def backends(monkeypatch):
    """Real clients, with smtplib and requests replaced: what leaves each channel is what the tests look at."""
    FakeSMTP.instances, FakeSMTP.failures, FakeSMTP.starttls_supported = [], [], True
    monkeypatch.setattr(smtplib, 'SMTP', FakeSMTP)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', FakeSMTP)
    monkeypatch.setattr('time.sleep', lambda seconds: None)

    class Api:
        calls, responses = [], []

    def post(url, data=None, files=None, timeout=None):
        Api.calls.append({'url': url, 'data': dict(data), 'files': files})
        response = Api.responses.pop(0) if Api.responses else ok(len(Api.calls))
        if isinstance(response, Exception):
            raise response
        return response

    Api.calls, Api.responses = [], []
    monkeypatch.setattr(requests, 'post', post)
    return Api


def notifier():
    return Notifier(email=EMAIL, telegram=BOT)


def test_both_channels_when_both_are_given(backends):
    result = notifier().send(
        email={'to': 'a@x.com', 'subject': 'Paid', 'html': '<p>Paid</p>'},
        telegram='<b>Paid</b>',
    )
    assert result.ok and result.sent == ['email', 'telegram']
    assert result.email.recipients == ['a@x.com'] and result.telegram.message_id == 1
    assert len(FakeSMTP.instances) == 1 and len(backends.calls) == 1


def test_the_channel_not_given_is_not_used(backends):
    result = notifier().send(telegram='only telegram')
    assert result.sent == ['telegram'] and result.email is None and FakeSMTP.instances == []

    result = notifier().send(email={'to': 'a@x.com', 'subject': 's', 'text': 't'})
    assert result.sent == ['email'] and result.telegram is None and len(backends.calls) == 1


def test_a_notification_with_no_channel_is_a_mistake():
    with pytest.raises(ConfigurationError, match='nowhere'):
        notifier().send()


def test_an_unused_channel_does_not_need_its_configuration(monkeypatch, backends):
    # No TELEGRAM_* at all: an email-only notification does not care
    result = Notifier(email=EMAIL).send(email={'to': 'a@x.com', 'subject': 's', 'text': 't'})
    assert result.ok


def test_email_message_object_and_template_forms(tmp_path, backends):
    folder = tmp_path / 'welcome'
    folder.mkdir()
    (folder / 'subject.txt').write_text('Hi {{ name }}')
    (folder / 'body.html').write_text('<p>{{ name }}</p>')
    both = Notifier(email=EmailClient(EMAIL, template_dir=tmp_path), telegram=BOT)

    both.send(email=EmailMessage(to='a@x.com', subject='Object', text='t'))
    both.send(email={'template': 'welcome', 'context': {'name': 'Ana'}, 'to': 'b@x.com', 'cc': 'c@x.com'})
    assert [server.sent[0][0]['Subject'] for server in FakeSMTP.instances] == ['Object', 'Hi Ana']
    assert FakeSMTP.instances[1].sent[0][2] == ['b@x.com', 'c@x.com']


def test_telegram_dict_with_another_chat_bot_document_and_photo(backends, tmp_path):
    path = tmp_path / 'r.pdf'
    path.write_bytes(b'%PDF')
    n = notifier()
    n.send(telegram={'text': 'a', 'chat_id': '-200'})
    n.send(telegram={'text': 'b', 'config': {'bot_token': '222:other'}})
    n.send(telegram={'document': str(path), 'caption': 'Report'})
    n.send(telegram={'photo': b'img', 'filename': 'p.png', 'chat_id': '-3'})
    urls = [(call['url'].split('/bot')[1].split('/')[0], call['url'].rsplit('/', 1)[1], call['data']['chat_id'])
            for call in backends.calls]
    assert urls == [('111:main', 'sendMessage', '-200'), ('222:other', 'sendMessage', '-100'),
                    ('111:main', 'sendDocument', '-100'), ('111:main', 'sendPhoto', '-3')]
    with pytest.raises(NotifierError, match='needs a text'):
        n.send(telegram={'chat_id': '-1'})


def test_another_email_account_for_this_notification_only(backends):
    notifier().send(email={'to': 'a@x.com', 'subject': 's', 'text': 't', 'config': {'host': 'smtp.other'}})
    notifier().send(email={'to': 'a@x.com', 'subject': 's', 'text': 't'})
    assert [server.host for server in FakeSMTP.instances] == ['smtp.other', 'smtp.test']


def test_one_channel_failing_does_not_stop_the_other(backends):
    backends.responses = [FakeResponse(400, {'ok': False, 'description': 'Bad Request: chat not found'})]
    with pytest.raises(NotifierError, match='telegram') as raised:
        notifier().send(email={'to': 'a@x.com', 'subject': 's', 'text': 't'}, telegram='x')
    error = raised.value
    assert list(error.errors) == ['telegram'] and isinstance(error.errors['telegram'], TelegramError)
    assert error.result.sent == ['email'] and len(FakeSMTP.instances) == 1   # the email went out

    FakeSMTP.failures = [smtplib.SMTPResponseException(550, b'no such user')]
    result = notifier().send(email={'to': 'a@x.com', 'subject': 's', 'text': 't'}, telegram='x',
                             raise_on_error=False)
    assert not result.ok and result.sent == ['telegram'] and isinstance(result.errors['email'], EmailError)


def test_a_wrong_email_does_not_stop_telegram(backends):
    result = notifier().send(email={'to': '', 'subject': 's', 'text': 't'}, telegram='x', raise_on_error=False)
    assert isinstance(result.errors['email'], EmailError) and result.sent == ['telegram']


def test_missing_configuration_of_a_requested_channel_is_reported(backends):
    result = Notifier(email=EMAIL, telegram=TelegramConfig()).send(
        email={'to': 'a@x.com', 'subject': 's', 'text': 't'}, telegram='x', raise_on_error=False)
    assert isinstance(result.errors['telegram'], ConfigurationError) and result.sent == ['email']


def test_in_the_background(backends):
    pending = notifier().send(email={'to': 'a@x.com', 'subject': 's', 'text': 't'}, telegram='x', wait=False)
    assert isinstance(pending.email, Future) and isinstance(pending.telegram, Future)
    result = pending.result(timeout=5)
    assert result.ok and result.sent == ['email', 'telegram'] and pending.done()


def test_background_failures_come_out_of_result(backends):
    backends.responses = [FakeResponse(403, {'ok': False, 'description': 'Forbidden: bot was kicked'})]
    pending = notifier().send(email={'to': '', 'subject': 's', 'text': 't'}, telegram='x', wait=False)
    with pytest.raises(NotifierError) as raised:
        pending.result(timeout=5)
    assert sorted(raised.value.errors) == ['email', 'telegram']
    assert not pending.result(timeout=5, raise_on_error=False).ok


def test_only_telegram_in_the_background_has_no_email_future(backends):
    pending = notifier().send(telegram='x', wait=False)
    assert pending.email is None and pending.result(timeout=5).sent == ['telegram']
