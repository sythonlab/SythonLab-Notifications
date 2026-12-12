import asyncio

import pytest

from sythonlab_notifications import (Channel, ConfigurationError, EmailClient, Notifier, NotifierError,
                                     TelegramClient, _background)
from test_mail import FakeSMTP
from test_notifier import BOT, EMAIL, backends  # noqa: F401  (backends patches smtplib and requests)


class Echo(Channel):
    """A channel that is neither email nor Telegram: it only remembers what it was asked to send."""
    name = 'echo'

    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def deliver(self, spec, wait):
        def run():
            if self.fail:
                raise RuntimeError('echo is down')
            self.sent.append(spec)
            return f'echoed {spec}'

        return run() if wait else _background.submit('echo', run)


def notifier(*channels):
    return Notifier(email=EMAIL, telegram=BOT, channels={channel.name: channel for channel in channels})


def test_a_new_channel_is_used_with_its_name_as_the_keyword():
    echo = Echo()
    result = notifier(echo).send(echo='Deployed')
    assert result['echo'] == 'echoed Deployed' and echo.sent == ['Deployed']
    assert result.sent == ['echo'] and result.email is None and FakeSMTP.instances == []


def test_the_channels_are_independent_and_come_in_the_order_they_were_registered(backends):
    result = notifier(Echo()).send(echo='x', telegram='Hi', email={'to': 'a@x.com', 'subject': 'S', 'text': 't'})
    assert result.sent == ['email', 'telegram', 'echo']


def test_a_failing_new_channel_does_not_stop_the_others():
    with pytest.raises(NotifierError, match='echo') as raised:
        notifier(Echo(fail=True)).send(echo='x', email={'to': 'a@x.com', 'subject': 'S', 'text': 't'})
    assert list(raised.value.errors) == ['echo'] and raised.value.result.email is not None


def test_a_new_channel_can_go_out_in_the_background():
    echo = Echo()
    pending = notifier(echo).send(echo='later', wait=False)
    assert pending['echo'] is not None and pending.email is None
    assert pending.result(timeout=5)['echo'] == 'echoed later'


def test_a_new_channel_can_be_awaited():
    echo = Echo()
    result = asyncio.run(notifier(echo).asend(echo='now'))
    assert result.sent == ['echo']


def test_register_adds_or_replaces_a_channel_after_the_notifier_exists():
    first, second = Echo(), Echo()
    instance = notifier()
    instance.register(first)
    instance.register(second)  # the same name: replaced
    instance.send(echo='x')
    assert first.sent == [] and second.sent == ['x']
    instance.register(Echo(), name='audit')
    assert 'audit' in instance.channels


def test_an_unknown_channel_is_a_configuration_error_that_names_the_ones_there_are():
    with pytest.raises(ConfigurationError, match="Unknown channel 'slack'.*email, telegram"):
        notifier().send(slack='Hi')


def test_nothing_to_notify_names_every_channel_there_is():
    with pytest.raises(ConfigurationError, match='email= and/or telegram= and/or echo=.*nowhere'):
        notifier(Echo()).send()
    with pytest.raises(ConfigurationError, match='nowhere'):
        notifier(Echo()).send(echo=None, email=None)


@pytest.mark.parametrize('name', ['Slack', '1slack', 'my-channel', 'wait', 'raise_on_error'])
def test_a_channel_needs_a_valid_name(name):
    with pytest.raises(ConfigurationError):
        notifier().register(Echo(), name=name)


def test_a_channel_without_any_name_is_refused():
    class Nameless(Echo):
        name = ''

    with pytest.raises(ConfigurationError, match='needs a name'):
        notifier().register(Nameless())
    notifier().register(Nameless(), name='given')  # the name can come from register() instead


def test_a_channel_must_have_deliver():
    with pytest.raises(ConfigurationError, match='deliver'):
        notifier().register(object(), name='broken')


def test_a_channel_class_without_deliver_cannot_be_created():
    class Broken(Channel):
        name = 'broken'

    with pytest.raises(TypeError):
        Broken()


def test_the_two_channels_of_the_package_are_channels_and_stay_available_as_attributes():
    instance = Notifier(email=EMAIL, telegram=BOT)
    assert isinstance(instance.email, EmailClient) and isinstance(instance.telegram, TelegramClient)
    assert isinstance(instance.email, Channel) and instance.channels['telegram'] is instance.telegram
