# Sython Lab Notifications

Emails (SMTP) and Telegram messages for Python, configured with environment variables.

- **Email**: HTML and plain text, attachments, inline images, CC / BCC / Reply-To, HTML templates (Jinja2), retries,
  and sending either waiting for the result or in the background.
- **Telegram**: text (long ones are split), documents and photos, deleting messages, retries, and sending either
  waiting or in the background.
- **One default configuration for each, and another one for the occasions that need it**: another SMTP account, another
  bot or another chat for a single send, without touching the default.

```bash
pip install sythonlab-notifications
pip install "sythonlab-notifications[templates]"   # HTML templates (Jinja2)
pip install "sythonlab-notifications[dotenv]"      # load_env(): read a .env file
pip install "sythonlab-notifications[django]"      # Django templates and settings.NOTIFICATIONS
```

Python 3.9+. The only required dependency is `requests`.

## Configuration

Everything is read from environment variables the first time a client needs it (see [.env.example](.env.example)).
The package never reads a `.env` file by itself; if you keep one, call `load_env()` once at startup.

| Email (default account) | Meaning | Default |
|---|---|---|
| `EMAIL_HOST` / `EMAIL_PORT` | SMTP server | `localhost` / 25 (587 with TLS, 465 with SSL) |
| `EMAIL_USER` / `EMAIL_PASSWORD` | login (skipped without a user) | |
| `EMAIL_USE_TLS` | STARTTLS after connecting (port 587) | `0` |
| `EMAIL_USE_SSL` | TLS from the start (port 465) | `0` |
| `EMAIL_TLS_VERIFY` | check the server certificate | `1` |
| `EMAIL_SENDER` / `EMAIL_SENDER_NAME` | the From address and its display name | the user, when it is an address |
| `EMAIL_TIMEOUT` / `EMAIL_RETRIES` / `EMAIL_RETRY_DELAY` | seconds, extra attempts, first wait | `30` / `2` / `1` |
| `EMAIL_ALLOW_INSECURE_FALLBACK` | send unencrypted when the server has no STARTTLS | `0` |

| Telegram (default bot) | Meaning | Default |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | the bot | |
| `TELEGRAM_CHAT_ID` | the chat it writes to | |
| `TELEGRAM_PARSE_MODE` | `HTML`, `MarkdownV2` or empty | `HTML` |
| `TELEGRAM_TIMEOUT` / `TELEGRAM_RETRIES` / `TELEGRAM_RETRY_DELAY` | seconds, extra attempts, first wait | `15` / `3` / `1` |
| `TELEGRAM_API_URL` | a self-hosted Bot API server | `https://api.telegram.org` |
| `TELEGRAM_DISABLE_WEB_PAGE_PREVIEW` / `TELEGRAM_DISABLE_NOTIFICATION` | | `0` |

Another account or bot is read with another prefix: `EmailConfig.from_env("REPORTS_EMAIL")` reads
`REPORTS_EMAIL_HOST`, `REPORTS_EMAIL_USER`..., and `TelegramConfig.from_env("ALERTS_TELEGRAM")` reads
`ALERTS_TELEGRAM_BOT_TOKEN`, `ALERTS_TELEGRAM_CHAT_ID`...

## Email

```python
from sythonlab_notifications import EmailClient, EmailConfig, Attachment, InlineImage

client = EmailClient()          # the account of the environment

client.send(
    to="ana@example.com, luis@example.com",
    cc="boss@example.com",
    bcc=["audit@example.com"],
    reply_to="support@example.com",
    subject="Your invoice",
    html='<p>Hello <b>Ana</b></p><img src="cid:logo">',   # the text version is made from the HTML
    attachments=[
        "invoice.pdf",                                    # a path
        (pdf_bytes, "copy.pdf"),                          # (bytes or file object, name)
        Attachment("data.csv", b"a,b\n1,2\n", "text/csv"),
    ],
    inline_images=[("logo.png", "logo")],                 # shown inside the HTML as cid:logo
)
```

`send()` returns a `SendResult` (the Message-ID and everybody it went to) and raises `EmailError` when it fails.

### A different configuration for one email

```python
# Another account entirely (read from REPORTS_EMAIL_*)
client.send(to="a@x.com", subject="Report", text="...", config=EmailConfig.from_env("REPORTS_EMAIL"))

# The default account with some values changed
client.send(to="a@x.com", subject="Hi", text="...", config={"sender": "billing@example.com", "sender_name": "Billing"})

# Only the From of this email
client.send(to="a@x.com", subject="Hi", text="...", sender="billing@example.com")
```

The default account is never modified.

### Waiting or in the background

```python
result = client.send(...)               # waits, returns the SendResult
future = client.send(..., wait=False)   # returns a concurrent.futures.Future at once
future.result(timeout=30)
```

A wrong email (no recipient, bad address, unreadable attachment) fails at the call even with `wait=False`. A failure
of the sending itself is logged by the `sythonlab_notifications` logger and kept in the Future, so a background email
is never lost silently. Pending ones are waited for when the process exits, or earlier with `wait_for_pending()`.

### Templates

```
templates/welcome/subject.txt    Welcome {{ name }}
templates/welcome/body.html      <p>Hello {{ name }}</p>
templates/welcome/body.txt       (optional: made from the HTML when missing)
```

```python
client = EmailClient(template_dir="templates")
client.send_template("welcome", {"name": "Ana"}, to="ana@example.com", attachments=["guide.pdf"])
```

The HTML is autoescaped, and a variable the context lacks is an error (not an empty space in the email).

### Django

```bash
pip install "sythonlab-notifications[django]"
```

The emails are Django templates (`emails/<name>/subject.html` and `html_content.html` by default), rendered in the
language of each email, and the notifier is built from `settings.NOTIFICATIONS`:

```python
# settings.py: every section is optional (what is left out is read from the environment, EMAIL_* / TELEGRAM_*)
NOTIFICATIONS = {
    "EMAIL": {"host": "smtp.example.com", "port": 587, "use_tls": True, "sender": "no-reply@example.com"},
    "TELEGRAM": {"bot_token": "123:abc", "chat_id": "-1001234"},
    "TEMPLATES": {
        "folder": "emails",                    # <folder>/<name>/<file>
        "subject": "subject.html",
        "html": "html_content.html",
        "text": None,                          # a file name to have its own text part; else it is made from the HTML
        "context": "myproject.emails.extra_context",   # a function (context) -> context, for what every email needs
    },
}

# anywhere
from sythonlab_notifications.contrib.django import notifier

notifier.send(email={"template": "welcome", "to": user.email, "context": {"user": user, "language": "es"}})
notifier.send(telegram="<b>New user</b>")
```

`language` in the context is the language of the email (it is not given to the template); without it the active one
is used. The email is rendered in the caller's thread, even with `wait=False`, so a template error is raised there.
`DjangoRenderer` can also be used alone: `EmailClient(renderer=DjangoRenderer(folder="mails"))`.

### FastAPI and asyncio

Sending is blocking (SMTP, HTTP), so an `async def` endpoint must not call `send()` directly: it would stop the event
loop while the server answers. Two ways, both tested with FastAPI:

```python
from fastapi import BackgroundTasks, FastAPI
from sythonlab_notifications import EmailClient, Notifier

app = FastAPI()
notifier = Notifier(email=EmailClient(template_dir="templates"))      # pip install "sythonlab-notifications[templates]"


@app.post("/signup")
async def signup(name: str, email: str):
    # 1. Await it: the answer waits for the email, the event loop keeps serving other requests
    result = await notifier.asend(email={"template": "welcome", "to": email, "context": {"name": name}})
    return {"sent": result.sent}


@app.post("/signup-fast")
async def signup_fast(name: str, email: str, tasks: BackgroundTasks):
    # 2. Answer first, send afterwards (a plain function runs in FastAPI's thread pool)
    tasks.add_task(notifier.send, email={"template": "welcome", "to": email, "context": {"name": name}})
    return {"queued": True}
```

The awaitable versions run the blocking call in a worker thread: `Notifier.asend`, `EmailClient.asend` /
`asend_template` and `TelegramClient.asend_message` / `asend_document` / `asend_photo`. They wait for the result and
raise like the synchronous ones. In a plain `def` endpoint use `send()` as usual. The same applies to any asyncio
code (aiohttp, Starlette, scripts with `asyncio.run`).

### Your own template engine (Mako, Jinja2 elsewhere...)

`EmailClient(renderer=...)` takes any function `(name, context) -> (subject, html, text)` (the text may be left out, or
`None`, and then it is made from the HTML) or any object with that `render` method. Then Jinja2 is not needed.

```python
def my_renderer(name, context):
    return subject, html            # or (subject, html, text)

client = EmailClient(renderer=my_renderer)
client.send_template("new_user", {"name": "Ana"}, to="ana@example.com", wait=False)
```

The template is rendered at the call, in the caller's thread, even with `wait=False`: what the engine reads from it
(the active language, the request...) applies, and a template error is raised there. `template_dir` and `renderer`
are exclusive.

### Security notes

- With `EMAIL_USE_TLS=1`, a server without STARTTLS does **not** get the email, unless `EMAIL_ALLOW_INSECURE_FALLBACK=1`.
- The certificate is verified; turn `EMAIL_TLS_VERIFY` off only for a development server with a self-signed one.
- Addresses and subjects with line breaks are refused or cleaned (no header injection), and a `bcc` never appears in
  the headers.
- Transient failures (connection lost, 4xx) are retried with a growing wait; a 5xx answer is final.

## Telegram

```python
from sythonlab_notifications import TelegramClient, TelegramConfig, escape_html

bot = TelegramClient()          # the bot and chat of the environment

sent = bot.send_message(f"<b>Paid</b> itinerary {escape_html(code)}")
sent.message_id, sent.chat_id

bot.send_message("Alert", chat_id="-100123456")                        # another chat, the same bot
bot.send_message("Alert", config={"bot_token": "123:abc"})             # another bot
bot.send_message("Alert", config=TelegramConfig.from_env("ALERTS_TELEGRAM"))

bot.send_document("report.pdf", caption="Daily report")                # a path, bytes (with filename=) or a file
bot.send_photo(png_bytes, filename="chart.png")

bot.delete_message(sent.message_id)   # True; False when there was nothing to delete (gone already / not allowed)

future = bot.send_message("Hi", wait=False)                            # in the background
```

- A text longer than 4096 characters is split at line breaks (or spaces). With `parse_mode="HTML"` every piece is valid HTML on its own: tags open at the cut are closed and reopened in the next piece, and a cut never falls inside a tag or an entity; the pieces after the first are in `sent.continuations`
  (`sent.message_ids` lists all of them).
- A connection that could not be made, a `429` (waiting what Telegram asks) and a `5xx` are retried. A timeout
  *after* sending is not: the message may have arrived and would go out twice.
- The bot token is never written to a log or an error message.

## Notifier: several channels in one call

`Notifier.send()` sends by the channels you give and skips the ones you do not: `email=` and/or `telegram=`.

```python
from sythonlab_notifications import Notifier

notifier = Notifier()      # the email account and the bot of the environment

notifier.send(
    email={"to": "ana@example.com", "subject": "Paid", "html": "<p>Paid</p>"},
    telegram="<b>Paid</b> itinerary 1234",
)
notifier.send(telegram="Server is up")                       # only Telegram
notifier.send(email={"to": "ana@example.com", "subject": "Hi", "text": "Hello"})   # only email
```

- `email` is an `EmailMessage` or a dict with the arguments of `EmailClient.send()`; with a `"template"` key (and
  `"context"`) it is those of `send_template()`.
- `telegram` is the text, or a dict with the arguments of `TelegramClient.send_message()` (`"text"`), or with a
  `"document"` / `"photo"` key those of `send_document()` / `send_photo()`.
- Each channel can use another account, sender, bot or chat for this notification only, with the same `config=` /
  `chat_id=` / `sender=` arguments: `telegram={"text": "...", "chat_id": "-100999"}`.
- A channel you do not give is never touched, so its environment variables are not needed.

The channels are independent: if one fails, the other is sent anyway, and then `NotifierError` is raised
(`error.errors` has the exception of each channel and `error.result` what did go out). To handle it yourself:

```python
result = notifier.send(email=..., telegram=..., raise_on_error=False)
result.ok, result.sent        # True / ["email", "telegram"]
result.email, result.telegram # the SendResult / SentMessage, or None when not asked for
result.errors                 # {"telegram": TelegramError(...)} for the ones that failed
```

In the background (`wait=False`) it returns a `PendingNotification` at once; `pending.email` / `pending.telegram` are
the Futures and `pending.result(timeout=30)` waits for both and returns the same `NotificationResult` (raising
`NotifierError` if one failed, unless `raise_on_error=False`).

### Adding another channel (Slack, SMS...)

A channel is a class with a `name` and a `deliver(spec, wait)` method; the Notifier does the rest (skipping the channels
that were not asked for, one failure not stopping the others, results, `wait=False`, `asend`). Nothing of the package
has to change:

```python
import requests
from sythonlab_notifications import Channel, Notifier, _background


class Slack(Channel):
    name = "slack"                          # the keyword of send(slack=...)

    def __init__(self, webhook_url):
        self.webhook_url = webhook_url

    def deliver(self, spec, wait):
        text = spec if isinstance(spec, str) else spec["text"]

        def run():
            response = requests.post(self.webhook_url, json={"text": text}, timeout=15)
            response.raise_for_status()
            return response.status_code

        return run() if wait else _background.submit("slack message", run)   # wait=False: a Future of the result


notifier = Notifier(channels={"slack": Slack("https://hooks.slack.com/services/...")})
notifier.send(slack="Deployed", telegram="<b>Deployed</b>")
notifier.send(slack={"text": "Only here"}, email={"to": "ops@example.com", "subject": "Deployed", "text": "ok"})
```

`spec` is whatever the channel defines (a text, a dict...). `deliver` returns the result of the send when `wait` is
true and a `Future` of it when it is false, and raises if the channel cannot send. The result is read by name:
`result["slack"]` (and `result.email` / `result.telegram` for the two that come with the package). A channel can also
be added later with `notifier.register(Slack(...))`. A channel reads its own configuration (the way
`EmailConfig.from_env()` does), so it does not depend on the other ones.

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

Publishing: see `upload_pypi.txt`.
