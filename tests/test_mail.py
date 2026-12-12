import smtplib

import pytest

from sythonlab_notifications import ConfigurationError, EmailClient, EmailConfig, EmailError, EmailMessage, wait_for_pending

CONFIG = EmailConfig(host='smtp.main.test', port=587, username='user', password='pw', use_tls=True,
                     sender='main@example.com', retries=2, retry_delay=0)


class FakeSMTP:
    """Records what smtplib would do. `failures` are raised by the first connections, one each."""
    instances = []
    failures = []
    starttls_supported = True

    def __init__(self, host, port, timeout=None, context=None):
        if FakeSMTP.failures:
            raise FakeSMTP.failures.pop(0)
        self.host, self.port, self.timeout = host, port, timeout
        self.calls, self.sent = [], []
        FakeSMTP.instances.append(self)

    def ehlo(self):
        self.calls.append('ehlo')

    def starttls(self, context=None):
        if not FakeSMTP.starttls_supported:
            raise smtplib.SMTPNotSupportedError('STARTTLS extension not supported by server.')
        self.calls.append('starttls')

    def login(self, user, password):
        self.calls.append(('login', user, password))

    def send_message(self, mime, from_addr=None, to_addrs=None):
        self.sent.append((mime, from_addr, to_addrs))

    def quit(self):
        self.calls.append('quit')

    def close(self):
        self.calls.append('close')


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.instances, FakeSMTP.failures, FakeSMTP.starttls_supported = [], [], True
    monkeypatch.setattr(smtplib, 'SMTP', FakeSMTP)
    monkeypatch.setattr(smtplib, 'SMTP_SSL', FakeSMTP)
    monkeypatch.setattr('time.sleep', lambda seconds: None)
    return FakeSMTP


def test_sends_with_the_default_account_and_returns_the_result():
    result = EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello', cc='c@x.com', bcc='b@x.com')
    server = FakeSMTP.instances[0]
    assert (server.host, server.port) == ('smtp.main.test', 587)
    assert server.calls == ['ehlo', 'starttls', 'ehlo', ('login', 'user', 'pw'), 'quit']
    mime, from_addr, to_addrs = server.sent[0]
    assert from_addr == 'main@example.com' and to_addrs == ['a@x.com', 'c@x.com', 'b@x.com']
    assert result.recipients == to_addrs and result.message_id == mime['Message-ID'] and result.attempts == 1


def test_the_default_account_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv('EMAIL_HOST', 'env.test')
    monkeypatch.setenv('EMAIL_SENDER', 'env@example.com')
    EmailClient().send(to='a@x.com', subject='Hi', text='Hello')
    server = FakeSMTP.instances[0]
    assert server.host == 'env.test' and server.sent[0][1] == 'env@example.com'


def test_another_account_for_one_email_does_not_change_the_default():
    client = EmailClient(CONFIG)
    other = EmailConfig(host='smtp.other.test', sender='other@example.com')
    client.send(to='a@x.com', subject='Hi', text='Hello', config=other)
    client.send(to='a@x.com', subject='Hi', text='Hello', config={'host': 'smtp.partial.test'})
    client.send(to='a@x.com', subject='Hi', text='Hello')
    assert [server.host for server in FakeSMTP.instances] == ['smtp.other.test', 'smtp.partial.test', 'smtp.main.test']
    # The partial one keeps the rest of the default account
    assert FakeSMTP.instances[1].sent[0][1] == 'main@example.com'


def test_in_the_background_returns_a_future():
    future = EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello', wait=False)
    assert future.result(timeout=5).recipients == ['a@x.com']


def test_a_background_failure_is_kept_in_the_future_and_logged(caplog):
    FakeSMTP.failures = [smtplib.SMTPAuthenticationError(535, b'bad credentials')]
    future = EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello', wait=False)
    with pytest.raises(EmailError):
        future.result(timeout=5)
    assert 'Background email to a@x.com failed' in caplog.text


def test_a_wrong_email_fails_at_the_call_even_in_the_background():
    with pytest.raises(EmailError):
        EmailClient(CONFIG).send(to='', subject='Hi', text='Hello', wait=False)


def test_transient_failures_are_retried_and_final_ones_are_not():
    FakeSMTP.failures = [smtplib.SMTPServerDisconnected('gone'), ConnectionRefusedError('down')]
    result = EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello')
    assert result.attempts == 3

    FakeSMTP.failures = [smtplib.SMTPServerDisconnected('gone')] * 5
    with pytest.raises(EmailError, match='could not be sent'):
        EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello')

    FakeSMTP.failures = [smtplib.SMTPResponseException(550, b'no such user')]
    with pytest.raises(EmailError):
        EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello')
    assert len(FakeSMTP.failures) == 0  # tried once, not three times


def test_4xx_is_retried():
    FakeSMTP.failures = [smtplib.SMTPResponseException(451, b'try later')]
    assert EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello').attempts == 2


def test_no_starttls_means_no_email_unless_the_fallback_is_allowed():
    FakeSMTP.starttls_supported = False
    with pytest.raises(EmailError, match='STARTTLS'):
        EmailClient(CONFIG).send(to='a@x.com', subject='Hi', text='Hello')
    assert FakeSMTP.instances[0].sent == []

    result = EmailClient(CONFIG.replace(allow_insecure_fallback=True)).send(to='a@x.com', subject='Hi', text='Hello')
    assert result.attempts == 1 and FakeSMTP.instances[1].sent


def test_ssl_account_and_no_login_without_user():
    EmailClient(EmailConfig(host='h', use_ssl=True, sender='s@x.com')).send(to='a@x.com', subject='s', text='t')
    server = FakeSMTP.instances[0]
    assert server.port == 465 and not any(isinstance(call, tuple) for call in server.calls)


def test_message_object_and_keyword_fields_are_exclusive():
    client = EmailClient(CONFIG)
    client.send(EmailMessage(to='a@x.com', subject='s', text='t'))
    with pytest.raises(EmailError):
        client.send(EmailMessage(to='a@x.com', subject='s', text='t'), cc='c@x.com')


def test_wait_for_pending_drains_the_background_queue():
    futures = [EmailClient(CONFIG).send(to='a@x.com', subject='s', text='t', wait=False) for _ in range(3)]
    wait_for_pending()
    assert all(future.done() for future in futures)


def test_templates(tmp_path):
    folder = tmp_path / 'welcome'
    folder.mkdir()
    (folder / 'subject.txt').write_text('Welcome {{ name }}\n')
    (folder / 'body.html').write_text('<p>Hello {{ name }}</p>')
    client = EmailClient(CONFIG, template_dir=tmp_path)
    client.send_template('welcome', {'name': '<Ana>'}, to='a@x.com')
    mime = FakeSMTP.instances[0].sent[0][0]
    assert mime['Subject'] == 'Welcome <Ana>'
    assert '&lt;Ana&gt;' in mime.get_body(('html',)).get_content()
    assert 'Hello <Ana>' in mime.get_body(('plain',)).get_content()

    with pytest.raises(EmailError, match='no email template'):
        client.send_template('missing', to='a@x.com')
    with pytest.raises(EmailError):
        client.send_template('welcome', {}, to='a@x.com')  # a missing variable is not an empty space
    with pytest.raises(EmailError, match='template_dir'):
        EmailClient(CONFIG).send_template('welcome', {}, to='a@x.com')


def test_own_renderer_as_a_function_or_an_object():
    calls = []

    def render(name, context):
        calls.append((name, context))
        return f'Subject {context["n"]}', f'<p>{name} {context["n"]}</p>', 'plain'

    EmailClient(CONFIG, renderer=render).send_template('welcome', {'n': 1}, to='a@x.com')
    mime = FakeSMTP.instances[0].sent[0][0]
    assert calls == [('welcome', {'n': 1})] and mime['Subject'] == 'Subject 1'
    assert mime.get_body(('html',)).get_content().strip() == '<p>welcome 1</p>'
    assert mime.get_body(('plain',)).get_content().strip() == 'plain'

    class Engine:
        def render(self, name, context):
            return 'Only html', '<b>x</b>'      # the text is made from the HTML

    EmailClient(CONFIG, renderer=Engine()).send_template('any', to='a@x.com')
    assert FakeSMTP.instances[1].sent[0][0].get_body(('plain',)).get_content().strip() == 'x'


def test_the_renderer_runs_in_the_callers_thread():
    import threading
    seen = []

    def render(name, context):
        seen.append(threading.current_thread())
        return 's', None, 'text'

    EmailClient(CONFIG, renderer=render).send_template('x', to='a@x.com', wait=False).result(timeout=5)
    assert seen == [threading.current_thread()]


def test_a_bad_renderer_is_an_error(tmp_path):
    with pytest.raises(EmailError, match='return'):
        EmailClient(CONFIG, renderer=lambda name, context: 'just a string').send_template('x', to='a@x.com')
    with pytest.raises(EmailError, match='no subject'):
        EmailClient(CONFIG, renderer=lambda name, context: ('', '<p>x</p>')).send_template('x', to='a@x.com')
    with pytest.raises(EmailError, match='renderer must be'):
        EmailClient(CONFIG, renderer=42).send_template('x', to='a@x.com')
    with pytest.raises(ConfigurationError):
        EmailClient(CONFIG, template_dir=tmp_path, renderer=lambda name, context: ('s', 'h'))
