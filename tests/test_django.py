import pytest

pytest.importorskip('django')

import django
from django.conf import settings

from sythonlab_notifications import ConfigurationError, EmailError, Notifier
from sythonlab_notifications.contrib import django as integration
from sythonlab_notifications.contrib.django import DjangoRenderer, build_notifier

from test_mail import FakeSMTP, fake_smtp  # noqa: F401  (fake_smtp is an autouse fixture)


@pytest.fixture(scope='module')
def templates(tmp_path_factory):
    root = tmp_path_factory.mktemp('templates')

    def write(path, content):
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding='utf-8')

    write('emails/welcome/subject.html', '{% load i18n %}\n  Welcome {{ name }}\n')
    write('emails/welcome/html_content.html', '<p>{% load i18n %}{% trans "Hello" %} {{ name }} from {{ SITE }}</p>')
    write('emails/welcome/textplain.html', 'Hello {{ name }}')
    write('emails/broken/subject.html', '{% if %}')
    write('emails/broken/html_content.html', '<p>x</p>')
    write('emails/welcome/lang.html', '{% load i18n %}{% get_current_language as L %}{{ L }}|{{ name }}')
    write('other/welcome/title.txt', 'Other {{ name }}')
    write('other/welcome/body.html', '<b>{{ name }}</b>')

    if not settings.configured:
        settings.configure(
            TEMPLATES=[{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': [str(root)]}],
            USE_I18N=True, LANGUAGE_CODE='en', INSTALLED_APPS=[],
        )
        django.setup()
    return root


@pytest.fixture(autouse=True)
def fresh_notifier():
    integration.get_notifier.cache_clear()
    yield
    integration.get_notifier.cache_clear()


def test_renders_the_default_files(templates):
    subject, html, text = DjangoRenderer().render('welcome', {'name': 'Ana'})
    assert subject == 'Welcome Ana'
    assert html.startswith('<p>Hello Ana') and text is None


def test_the_text_template_is_used_only_when_asked(templates):
    assert DjangoRenderer(text='textplain.html').render('welcome', {'name': 'Ana'})[2] == 'Hello Ana'


def test_the_names_of_the_files_and_the_folder_are_configurable(templates):
    renderer = DjangoRenderer(folder='other', subject='title.txt', html='body.html')
    assert renderer.render('welcome', {'name': 'Ana'}) == ('Other Ana', '<b>Ana</b>', None)


def test_the_language_key_sets_the_language_of_the_email_only(templates):
    from django.utils import translation

    renderer = DjangoRenderer(html='lang.html')
    assert renderer.render('welcome', {'name': 'Ana', 'language': 'es'})[1] == 'es|Ana'
    assert renderer.render('welcome', {'name': 'Ana'})[1] == 'en|Ana'
    assert translation.get_language() == 'en'  # what was active stays active


def test_the_context_function_adds_what_every_email_needs(templates):
    renderer = DjangoRenderer(context=lambda values: {**values, 'SITE': 'Example'})
    assert 'from Example' in renderer.render('welcome', {'name': 'Ana'})[1]
    # Changing it in place works too
    renderer = DjangoRenderer(context=lambda values: values.update(SITE='Inplace'))
    assert 'from Inplace' in renderer.render('welcome', {'name': 'Ana'})[1]


def test_a_missing_or_broken_template_is_an_email_error(templates):
    with pytest.raises(EmailError, match='nope'):
        DjangoRenderer().render('nope', {})
    with pytest.raises(EmailError, match='could not be rendered'):
        DjangoRenderer().render('broken', {})


def test_the_notifier_is_built_from_settings(templates):
    config = {
        'EMAIL': {'host': 'smtp.django.test', 'port': 587, 'use_tls': True, 'sender': 'no-reply@example.com',
                  'username': 'u', 'password': 'p'},
        'TELEGRAM': {'bot_token': '1:abc', 'chat_id': '10'},
        'TEMPLATES': {'context': lambda values: {**values, 'SITE': 'Example'}},
    }
    notifier = build_notifier(config)
    assert isinstance(notifier, Notifier)
    result = notifier.send(email={'template': 'welcome', 'to': 'ana@example.com', 'context': {'name': 'Ana'}})
    assert result.sent == ['email']
    server = FakeSMTP.instances[0]
    assert server.host == 'smtp.django.test' and server.sent[0][1] == 'no-reply@example.com'
    assert 'from Example' in server.sent[0][0].get_body(('html',)).get_content()


def test_the_context_function_can_be_a_dotted_path(templates):
    notifier = build_notifier({'EMAIL': {'host': 'h'}, 'TEMPLATES': {'context': 'test_django.add_site'}})
    assert 'from Dotted' in notifier.email._renderer.render('welcome', {'name': 'Ana'})[1]


def add_site(values):
    return {**values, 'SITE': 'Dotted'}


def test_a_wrong_section_is_a_configuration_error(templates):
    with pytest.raises(ConfigurationError, match="NOTIFICATIONS\\['EMAIL'\\]"):
        build_notifier({'EMAIL': {'hots': 'typo'}})
    with pytest.raises(ConfigurationError, match='TEMPLATES'):
        build_notifier({'TEMPLATES': {'fodler': 'typo'}})


def test_the_lazy_notifier_reads_settings_when_first_used(templates):
    settings.NOTIFICATIONS = {'EMAIL': {'host': 'smtp.lazy.test', 'sender': 'a@example.com'}}
    try:
        assert integration.notifier.email.config.host == 'smtp.lazy.test'
        assert integration.get_notifier() is integration.get_notifier()
    finally:
        del settings.NOTIFICATIONS
