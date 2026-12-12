import pytest

from sythonlab_notifications import Attachment, EmailConfig, EmailError, EmailMessage, InlineImage, html_to_text
from sythonlab_notifications.message import addresses, build, recipients

CONFIG = EmailConfig(sender='no-reply@example.com', sender_name='Example Ñandú')
PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 20


def test_html_and_text_become_alternatives_with_required_headers():
    mime = build(EmailMessage(to='a@x.com', subject='Hola ñ', html='<p>Hello <b>you</b></p>', text='Hello you'), CONFIG)
    assert mime.get_content_type() == 'multipart/alternative'
    assert [part.get_content_type() for part in mime.iter_parts()] == ['text/plain', 'text/html']
    assert mime['Date'] and mime['Message-ID'].endswith('@example.com>')
    assert 'no-reply@example.com' in mime['From']


def test_text_is_made_from_the_html_when_missing():
    mime = build(EmailMessage(to='a@x.com', subject='s', html='<h1>Title</h1><p>See <a href="https://x.com/p">this</a></p>'), CONFIG)
    text = mime.get_body(('plain',)).get_content()
    assert 'Title' in text and 'See this (https://x.com/p)' in text and '<' not in text


def test_text_only_is_a_single_part():
    mime = build(EmailMessage(to='a@x.com', subject='s', text='plain'), CONFIG)
    assert mime.get_content_type() == 'text/plain'


def test_cc_reply_to_and_bcc_go_to_the_envelope_but_bcc_not_to_the_headers():
    message = EmailMessage(to='a@x.com, b@x.com', subject='s', text='t', cc=['c@x.com'], bcc='d@x.com',
                           reply_to='r@x.com')
    mime = build(message, CONFIG)
    assert mime['Cc'] == 'c@x.com' and mime['Reply-To'] == 'r@x.com' and mime['Bcc'] is None
    assert recipients(message) == ['a@x.com', 'b@x.com', 'c@x.com', 'd@x.com']


def test_recipients_have_no_repeats():
    assert recipients(EmailMessage(to=['a@x.com', 'A@x.com'], cc='a@x.com', subject='s', text='t')) == ['a@x.com']


def test_attachments_from_every_accepted_form(tmp_path):
    path = tmp_path / 'report.csv'
    path.write_text('a,b')
    message = EmailMessage(
        to='a@x.com', subject='s', text='t',
        attachments=[str(path), (b'%PDF-1.4', 'invoice.pdf'), Attachment('data.bin', b'12')],
    )
    mime = build(message, CONFIG)
    attached = {part.get_filename(): part.get_content_type() for part in mime.iter_attachments()}
    assert attached == {'report.csv': 'text/csv', 'invoice.pdf': 'application/pdf',
                        'data.bin': 'application/octet-stream'}
    assert mime.get_content_type() == 'multipart/mixed'


def test_inline_image_is_related_to_the_html():
    message = EmailMessage(to='a@x.com', subject='s', html='<img src="cid:logo.png">',
                           inline_images=[InlineImage('logo.png', PNG, 'image/png')])
    mime = build(message, CONFIG)
    html_part = mime.get_body(('related', 'html'))
    assert html_part is not None
    related = next(part for part in mime.walk() if part.get_content_type() == 'multipart/related')
    image = list(related.iter_parts())[1]
    assert image['Content-ID'] == '<logo.png>' and image.get_content_type() == 'image/png'


def test_sender_of_one_email_replaces_the_configured_one():
    mime = build(EmailMessage(to='a@x.com', subject='s', text='t', sender='other@x.com', sender_name='Other'), CONFIG)
    assert 'other@x.com' in mime['From'] and 'Other' in mime['From']


def test_header_injection_is_refused():
    with pytest.raises(EmailError):
        addresses('a@x.com\nBcc: evil@x.com')
    mime = build(EmailMessage(to='a@x.com', subject='hi\r\nBcc: evil@x.com', text='t'), CONFIG)
    assert mime['Bcc'] is None and '\n' not in mime['Subject']


def test_errors_for_a_wrong_email():
    with pytest.raises(EmailError):
        build(EmailMessage(to='', subject='s', text='t'), CONFIG)
    with pytest.raises(EmailError):
        build(EmailMessage(to='a@x.com', subject='s'), CONFIG)
    with pytest.raises(EmailError):
        build(EmailMessage(to='not-an-address', subject='s', text='t'), CONFIG)
    with pytest.raises(EmailError):
        Attachment.coerce(42)


def test_html_to_text_skips_scripts_and_lists_items():
    text = html_to_text('<style>p{}</style><ul><li>One</li><li>Two</li></ul><script>x()</script>Bye')
    assert 'x()' not in text and '- One' in text and '- Two' in text and text.endswith('Bye')


def _header(message, name):
    """The decoded value of a header, as a mail client shows it."""
    from email.header import decode_header, make_header
    return str(make_header(decode_header(build(message, CONFIG)[name])))


def test_the_names_of_the_recipients_are_kept_in_the_headers():
    message = EmailMessage(to='"Ana Pérez" <ana@x.com>, bob@x.com', cc=['Carla <carla@x.com>'], subject='s', text='t',
                           reply_to='"José Álvarez" <jose@x.com>')
    assert _header(message, 'To') == 'Ana Pérez <ana@x.com>, bob@x.com'
    assert _header(message, 'Cc') == 'Carla <carla@x.com>'
    assert _header(message, 'Reply-To') == 'José Álvarez <jose@x.com>'
    # The envelope only has addresses
    assert recipients(message) == ['ana@x.com', 'bob@x.com', 'carla@x.com']


def test_a_name_that_comes_already_encoded_is_decoded_and_encoded_once():
    # What email.utils / Header give for a name with an accent: shago's build_from does this
    from email.header import Header
    name = Header('José Álvarez', 'iso-8859-1').encode()
    assert name.startswith('=?')
    message = EmailMessage(to='a@x.com', subject='s', text='t', reply_to=f'"{name}" <jose@x.com>')
    import re
    wire = build(message, CONFIG).as_string()  # what the server receives
    line = re.search(r'^Reply-To:.*?(?=^\S)', wire, re.DOTALL | re.MULTILINE).group(0)
    assert line.count('=?') == 1 and 'iso-8859-1' not in line.lower()  # one encoded word, in UTF-8
    assert _header(message, 'Reply-To') == 'José Álvarez <jose@x.com>'


def test_a_name_with_special_characters_is_quoted():
    message = EmailMessage(to='a@x.com', subject='s', text='t', reply_to='"Pérez, Ana (ventas)" <ana@x.com>')
    assert _header(message, 'Reply-To') == '"Pérez, Ana (ventas)" <ana@x.com>'
    assert addresses(message.reply_to) == ['ana@x.com']


def test_a_name_cannot_inject_a_header():
    with pytest.raises(EmailError):
        build(EmailMessage(to='a@x.com', subject='s', text='t', reply_to='"Ana\r\nBcc: evil@x.com" <ana@x.com>'), CONFIG)
    with pytest.raises(EmailError):
        build(EmailMessage(to='"A\nB" <a@x.com>', subject='s', text='t'), CONFIG)
