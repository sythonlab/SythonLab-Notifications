"""What a notification channel is: the contract that lets the Notifier send through it."""
from abc import ABC, abstractmethod
from typing import Any


class Channel(ABC):
    """
    A way to notify (email, Telegram, Slack...). The Notifier sends through every channel it was given:

        class Slack(Channel):
            name = "slack"                      # the keyword of Notifier.send(slack=...)

            def deliver(self, spec, wait):
                ...                             # send what `spec` describes; return its result

        notifier = Notifier(channels={"slack": Slack()})
        notifier.send(slack={"text": "Deployed"})

    `spec` is whatever the channel defines (a text, a dict...). `deliver` returns the result of the send when `wait`
    is true, or a concurrent.futures.Future of it when it is false (use `_background.submit` for that); it raises if
    the channel cannot send. The Notifier takes care of the rest: skipping the channels that were not asked for,
    keeping one failure from stopping the others, and collecting results and errors.
    """

    #: The keyword the channel is used with: Notifier.send(<name>=spec). Lowercase letters, digits and underscores.
    name: str = ''

    @abstractmethod
    def deliver(self, spec: Any, wait: bool) -> Any:
        """Sends what `spec` describes. Returns the result (wait=True) or a Future of it (wait=False)."""
