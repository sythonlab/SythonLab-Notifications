"""An email as data (recipients, content, attachments) and its assembly into a MIME message."""
import mimetypes
import os
import re
from dataclasses import dataclass, field
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from email.message import EmailMessage as MimeMessage
from email.utils import formataddr, formatdate, getaddresses, make_msgid
from html.parser import HTMLParser
from typing import IO, Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .config import EmailConfig
from .errors import EmailError

PathLike = Union[str, 'os.PathLike[str]']
Addresses = Union[str, Sequence[str]]


def _split_mimetype(filename: str, mimetype: Optional[str]) -> Tuple[str, str]:
    guessed = mimetype or mimetypes.guess_type(filename)[0] or 'application/octet-stream'
    maintype, _, subtype = guessed.partition('/')
    return maintype, subtype or 'octet-stream'


def _read(content: Union[bytes, bytearray, IO[bytes]]) -> bytes:
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    return content.read()


@dataclass
class Attachment:
    """A file attached to the email."""
    filename: str
    content: bytes
    mimetype: Optional[str] = None

    @classmethod
    def from_path(cls, path: PathLike, filename: Optional[str] = None, mimetype: Optional[str] = None) -> 'Attachment':
        with open(path, 'rb') as file:
            return cls(filename or os.path.basename(os.fspath(path)), file.read(), mimetype)

    @classmethod
    def coerce(cls, value: Union['Attachment', PathLike, Tuple[Union[bytes, IO[bytes]], str]]) -> 'Attachment':
        """An Attachment from itself, a path, or a (content, filename) tuple (bytes or a file object)."""
        if isinstance(value, Attachment):
            return value
        if isinstance(value, tuple) and len(value) == 2:
            content, filename = value
            return cls(filename, _read(content))
        if isinstance(value, (str, os.PathLike)):
            return cls.from_path(value)
        raise EmailError(f'An attachment must be an Attachment, a path or a (content, filename) tuple, got {value!r}')


@dataclass
class InlineImage:
    """An image shown inside the HTML, referenced from it as <img src="cid:{cid}">."""
    cid: str
    content: bytes
    mimetype: Optional[str] = None

    @classmethod
    def from_path(cls, path: PathLike, cid: Optional[str] = None) -> 'InlineImage':
        with open(path, 'rb') as file:
            return cls(cid or os.path.basename(os.fspath(path)), file.read(), mimetypes.guess_type(os.fspath(path))[0])

    @classmethod
    def coerce(cls, value: Union['InlineImage', PathLike, Tuple[PathLike, str]]) -> 'InlineImage':
        """An InlineImage from itself, a path (its cid is the file name) or a (path, cid) tuple."""
        if isinstance(value, InlineImage):
            return value
        if isinstance(value, tuple) and len(value) == 2:
            return cls.from_path(value[0], value[1])
        if isinstance(value, (str, os.PathLike)):
            return cls.from_path(value)
        raise EmailError(f'An inline image must be an InlineImage, a path or a (path, cid) tuple, got {value!r}')


@dataclass
class EmailMessage:
    """
    What to send. `html` and `text` are the two versions of the body; with only one, the other is made from it (the
    text one from the HTML). `sender` replaces the configured address of this email only.
    """
    to: Addresses
    subject: str
    html: Optional[str] = None
    text: Optional[str] = None
    cc: Addresses = field(default_factory=list)
    bcc: Addresses = field(default_factory=list)
    reply_to: Addresses = field(default_factory=list)
    attachments: Iterable = field(default_factory=list)
    inline_images: Iterable = field(default_factory=list)
    headers: Dict[str, str] = field(default_factory=dict)
    sender: Optional[str] = None
    sender_name: Optional[str] = None


class _TextExtractor(HTMLParser):
    """HTML to a readable plain text: paragraphs, line breaks, lists and the address of the links."""
    _BLOCKS = {'p', 'div', 'tr', 'table', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'blockquote'}
    _SKIPPED = {'script', 'style', 'head', 'title'}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self._skip = 0
        self._href: Optional[str] = None
        self._link_text = ''

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIPPED:
            self._skip += 1
        elif tag == 'br':
            self.parts.append('\n')
        elif tag == 'li':
            self.parts.append('\n- ')
        elif tag in self._BLOCKS:
            self.parts.append('\n\n')
        elif tag == 'a':
            self._href = dict(attrs).get('href')
            self._link_text = ''

    def handle_endtag(self, tag):
        if tag in self._SKIPPED:
            self._skip = max(0, self._skip - 1)
        elif tag in self._BLOCKS:
            self.parts.append('\n\n')
        elif tag == 'a':
            if self._href and self._href != self._link_text.strip() and not self._href.startswith(('#', 'mailto:')):
                self.parts.append(f' ({self._href})')
            self._href = None

    def handle_data(self, data):
        if self._skip:
            return
        self.parts.append(data)
        if self._href is not None:
            self._link_text += data


def html_to_text(html: str) -> str:
    """The plain text of an HTML body, for the text/plain version of the email."""
    parser = _TextExtractor()
    parser.feed(html)
    text = ''.join(parser.parts)
    text = re.sub(r'[ \t\xa0]+', ' ', text)
    text = re.sub(r' *\n *', '\n', text)
    return re.sub(r'\n{3,}', '\n\n', text).strip()


def addresses(value: Addresses) -> List[str]:
    """A list of addresses from one address, a "a@x.com, b@x.com" string or a list of them."""
    if not value:
        return []
    values = [value] if isinstance(value, str) else list(value)
    if any(char in str(item) for item in values for char in '\r\n'):
        raise EmailError('An email address cannot contain line breaks')
    found = [address for _, address in getaddresses(values) if address]
    for address in found:
        if '@' not in address or any(char in address for char in '\r\n'):
            raise EmailError(f'{address!r} is not an email address')
    return found


def formatted(value: Addresses) -> List[str]:
    """
    The addresses as they go in a header, keeping the name of each one ("José Álvarez" <jose@x.com>). A name that comes
    already encoded (=?iso-8859-1?q?Jos=E9?=, as email.utils or a Header gives it) is decoded and encoded again, so the
    header has it once and well formed. It checks them like addresses() does.
    """
    addresses(value)  # the same checks: line breaks, something that is not an address
    values = [value] if isinstance(value, str) else list(value or [])
    found = []
    for name, address in getaddresses(values):
        if not address:
            continue
        if name:
            try:
                name = str(make_header(decode_header(name)))
            except (HeaderParseError, UnicodeError):
                pass
        found.append(formataddr((name, address)) if name else address)
    return found


def recipients(message: EmailMessage) -> List[str]:
    """Everybody the email goes to (to, cc and bcc, without repeats): the envelope of the SMTP conversation."""
    seen: List[str] = []
    for address in addresses(message.to) + addresses(message.cc) + addresses(message.bcc):
        if address.lower() not in (item.lower() for item in seen):
            seen.append(address)
    return seen


def build(message: EmailMessage, config: EmailConfig) -> MimeMessage:
    """
    The MIME message, with its Date and Message-ID: text and HTML as alternatives, the inline images related to the
    HTML and the attachments in the mixed container. A bcc never appears in the headers.
    """
    to = addresses(message.to)
    if not to:
        raise EmailError('The email has no recipient')
    if not message.html and not message.text:
        raise EmailError('The email has no body: give html and/or text')

    from_address = message.sender or config.from_address
    sender_name = message.sender_name if message.sender_name is not None else config.sender_name

    mime = MimeMessage()
    mime['Subject'] = ''.join(str(message.subject).splitlines())
    mime['From'] = formataddr((sender_name, from_address)) if sender_name else from_address
    mime['To'] = ', '.join(formatted(message.to))
    if addresses(message.cc):
        mime['Cc'] = ', '.join(formatted(message.cc))
    if addresses(message.reply_to):
        mime['Reply-To'] = ', '.join(formatted(message.reply_to))
    mime['Date'] = formatdate(localtime=True)
    mime['Message-ID'] = make_msgid(domain=from_address.rpartition('@')[2] or None)
    for name, value in message.headers.items():
        mime[name] = value

    mime.set_content(message.text if message.text else html_to_text(message.html))
    if message.html:
        mime.add_alternative(message.html, subtype='html')
        html_part = mime.get_payload()[-1]
        for item in message.inline_images:
            image = InlineImage.coerce(item)
            maintype, subtype = _split_mimetype(image.cid, image.mimetype)
            html_part.add_related(image.content, maintype, subtype, cid=f'<{image.cid}>',
                                  filename=image.cid, disposition='inline')

    for item in message.attachments:
        attachment = Attachment.coerce(item)
        maintype, subtype = _split_mimetype(attachment.filename, attachment.mimetype)
        mime.add_attachment(attachment.content, maintype=maintype, subtype=subtype, filename=attachment.filename)
    return mime
