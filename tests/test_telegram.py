import pytest
import requests

from sythonlab_notifications import ConfigurationError, TelegramClient, TelegramConfig, TelegramError, escape_html
from sythonlab_notifications.telegram import MAX_MESSAGE_LENGTH, _split

BOT = TelegramConfig(bot_token='111:main', chat_id='-100', retries=2, retry_delay=0)


class FakeResponse:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.text = str(self._body)

    def json(self):
        return self._body


def ok(message_id=1, chat=-100):
    return FakeResponse(200, {'ok': True, 'result': {'message_id': message_id, 'chat': {'id': chat}}})


@pytest.fixture
def api(monkeypatch):
    class Api:
        calls = []
        responses = []

    def post(url, data=None, files=None, timeout=None):
        Api.calls.append({'url': url, 'data': dict(data), 'files': files, 'timeout': timeout})
        response = Api.responses.pop(0) if Api.responses else ok(len(Api.calls))
        if isinstance(response, Exception):
            raise response
        return response

    Api.calls, Api.responses = [], []
    monkeypatch.setattr(requests, 'post', post)
    monkeypatch.setattr('time.sleep', lambda seconds: None)
    return Api


def test_sends_with_the_default_bot_and_chat(api):
    sent = TelegramClient(BOT).send_message('<b>Hi</b>')
    call = api.calls[0]
    assert call['url'] == 'https://api.telegram.org/bot111:main/sendMessage'
    assert call['data'] == {'chat_id': '-100', 'parse_mode': 'HTML', 'text': '<b>Hi</b>'}
    assert (sent.message_id, sent.chat_id) == (1, -100)


def test_another_chat_and_another_bot_for_one_message(api):
    client = TelegramClient(BOT)
    client.send_message('a', chat_id='-200')
    client.send_message('b', config={'bot_token': '222:other', 'chat_id': '-300'})
    client.send_message('c')
    assert [(call['url'].split('/bot')[1].split('/')[0], call['data']['chat_id']) for call in api.calls] == \
        [('111:main', '-200'), ('222:other', '-300'), ('111:main', '-100')]


def test_the_default_comes_from_the_environment(api, monkeypatch):
    monkeypatch.setenv('TELEGRAM_BOT_TOKEN', '999:env')
    monkeypatch.setenv('TELEGRAM_CHAT_ID', '-9')
    TelegramClient().send_message('x', parse_mode='')
    assert api.calls[0]['url'].endswith('/bot999:env/sendMessage')
    assert api.calls[0]['data'] == {'chat_id': '-9', 'text': 'x'}


def test_missing_token_or_chat_is_a_configuration_error(api):
    with pytest.raises(ConfigurationError, match='token'):
        TelegramClient(TelegramConfig(chat_id='1')).send_message('x')
    with pytest.raises(ConfigurationError, match='chat'):
        TelegramClient(TelegramConfig(bot_token='1:a')).send_message('x')
    assert api.calls == []


def test_a_long_text_is_split_at_line_breaks(api):
    text = '\n'.join(['line ' + 'x' * 100] * 60)
    assert len(text) > MAX_MESSAGE_LENGTH
    sent = TelegramClient(BOT).send_message(text)
    assert len(api.calls) == 2 and len(sent.continuations) == 1 and sent.message_ids == [1, 2]
    assert all(len(call['data']['text']) <= MAX_MESSAGE_LENGTH for call in api.calls)
    assert '\n'.join(call['data']['text'] for call in api.calls) == text


def test_split_without_any_break():
    assert [len(piece) for piece in _split('x' * 9000)] == [4096, 4096, 808]


def test_connection_errors_and_429_are_retried(api):
    api.responses = [requests.ConnectionError('no route to api.telegram.org/bot111:main'),
                     FakeResponse(429, {'ok': False, 'description': 'Too Many Requests', 'parameters': {'retry_after': 3}}),
                     ok(7)]
    assert TelegramClient(BOT).send_message('x').message_id == 7 and len(api.calls) == 3


def test_a_read_timeout_is_not_retried_as_the_message_may_have_arrived(api):
    api.responses = [requests.ReadTimeout('slow')]
    with pytest.raises(TelegramError):
        TelegramClient(BOT).send_message('x')
    assert len(api.calls) == 1


def test_gives_up_after_the_retries_and_never_leaks_the_token(api):
    api.responses = [requests.ConnectionError('failed https://api.telegram.org/bot111:main/sendMessage')] * 5
    with pytest.raises(TelegramError) as error:
        TelegramClient(BOT).send_message('x')
    assert len(api.calls) == 3 and '111:main' not in str(error.value) and error.value.__cause__ is None


def test_a_refusal_is_an_error_with_its_status(api):
    api.responses = [FakeResponse(400, {'ok': False, 'description': 'Bad Request: chat not found'})]
    with pytest.raises(TelegramError, match='chat not found') as error:
        TelegramClient(BOT).send_message('x')
    assert error.value.status_code == 400 and len(api.calls) == 1


def test_delete_message(api):
    client = TelegramClient(BOT)
    api.responses = [FakeResponse(200, {'ok': True, 'result': True})]
    assert client.delete_message(5) is True
    assert api.calls[0]['data'] == {'chat_id': '-100', 'message_id': 5}

    api.responses = [FakeResponse(400, {'ok': False, 'description': 'Bad Request: message to delete not found'})]
    assert client.delete_message(6) is False

    api.responses = [FakeResponse(403, {'ok': False, 'description': 'Forbidden: bot was kicked'})]
    with pytest.raises(TelegramError):
        client.delete_message(7)


def test_documents_and_photos(api, tmp_path):
    path = tmp_path / 'report.pdf'
    path.write_bytes(b'%PDF')
    client = TelegramClient(BOT)
    client.send_document(str(path), caption='Daily')
    client.send_document(b'data', filename='raw.bin')
    client.send_photo(b'img', filename='a.png', chat_id='-5')
    assert api.calls[0]['url'].endswith('/sendDocument') and api.calls[0]['files'] == {'document': ('report.pdf', b'%PDF')}
    assert api.calls[0]['data']['caption'] == 'Daily' and api.calls[0]['data']['parse_mode'] == 'HTML'
    assert api.calls[1]['files'] == {'document': ('raw.bin', b'data')}
    assert api.calls[2]['url'].endswith('/sendPhoto') and api.calls[2]['data']['chat_id'] == '-5'
    with pytest.raises(TelegramError, match='caption'):
        client.send_document(b'x', filename='x', caption='c' * 2000)


def test_in_the_background(api):
    future = TelegramClient(BOT).send_message('x', wait=False)
    assert future.result(timeout=5).message_id == 1


def test_escape_html():
    assert escape_html('a < b & "c"') == 'a &lt; b &amp; "c"'


def _plain(text):
    import re
    return re.sub(r'<[^>]+>|\s+', '', text)


def test_html_pieces_are_valid_on_their_own():
    text = '<b>' + '\n'.join(['line ' + 'x' * 100] * 60) + '</b>'
    pieces = _split(text, html=True)
    assert len(pieces) == 2 and all(len(piece) <= MAX_MESSAGE_LENGTH for piece in pieces)
    assert pieces[0].startswith('<b>') and pieces[0].endswith('</b>')
    assert pieces[1].startswith('<b>') and pieces[1].endswith('</b>')
    assert _plain(''.join(pieces)) == _plain(text)


def test_nested_tags_are_closed_and_reopened_in_order():
    text = '<b>start <i>' + ' '.join(['word'] * 1500) + '</i> end</b>'
    pieces = _split(text, html=True)
    assert len(pieces) >= 2
    for index, piece in enumerate(pieces):
        assert len(piece) <= MAX_MESSAGE_LENGTH
        assert piece.count('<b>') == piece.count('</b>') and piece.count('<i>') == piece.count('</i>')
    assert pieces[0].endswith('</i></b>') and pieces[1].startswith('<b><i>')
    assert _plain(''.join(pieces)) == _plain(text)


def test_a_cut_never_falls_inside_a_tag_or_an_entity():
    link = '<a href="https://example.com/' + 'p' * 50 + '">link</a>'
    text = ('x' * 4070 + link + ' ' + '&amp;' + 'y' * 100)
    for piece in _split(text, html=True):
        assert len(piece) <= MAX_MESSAGE_LENGTH
        assert piece.count('<') == piece.count('>') and piece.count('<a ') == piece.count('</a>')
        assert '&' not in piece.replace('&amp;', '')
    # With no break at all and a tag crossing the limit
    pieces = _split('z' * 4090 + '<b>bold</b>' + 'z' * 100, html=True)
    assert all(piece.count('<b>') == piece.count('</b>') for piece in pieces)


def test_short_and_balanced_html_is_left_alone():
    assert _split('<b>hi</b> <i>there</i>', html=True) == ['<b>hi</b> <i>there</i>']


def test_send_message_splits_html_only_in_html_mode(api):
    text = '<b>' + '\n'.join(['line ' + 'x' * 100] * 60) + '</b>'
    TelegramClient(BOT).send_message(text)
    assert all(call['data']['text'].count('<b>') == call['data']['text'].count('</b>') for call in api.calls)
    api.calls.clear()
    TelegramClient(BOT).send_message('a' * 5000, parse_mode='MarkdownV2')
    assert len(api.calls) == 2
