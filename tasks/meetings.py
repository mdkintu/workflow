"""Meeting links (F1.9, ADR-26): a Zoom, Google Meet or Teams link pasted into
a task's details gets a Join button, and is the place of its calendar event."""

from __future__ import annotations

import re
from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _

# The rest of a link. The last character is one that links really end with, so
# the full stop or bracket that follows it in a sentence is left behind.
_REST = r"[a-z0-9._~:/?#@!$&*+,;=%-]*[a-z0-9_~/#&=%-]"

# Only each service's own address, so that a look-alike never gets a button
# with the service's name on it. And only links for joining: Zoom's /s/ links
# start a meeting as its host.
_SERVICES = tuple(
    (label, re.compile(pattern, re.IGNORECASE | re.ASCII))
    for label, pattern in (
        (
            _("Join Zoom meeting"),
            rf"https://(?:[a-z0-9-]+\.)*zoom\.us/(?:j|w|my)/{_REST}",
        ),
        (
            _("Join Google Meet"),
            rf"https://meet\.google\.com/[a-z]{{3}}-[a-z]{{4}}-[a-z]{{3}}\b(?:\?{_REST})?",
        ),
        (
            _("Join Teams meeting"),
            rf"https://teams\.(?:microsoft|live)\.com/(?:l/meetup-join|meet)/{_REST}",
        ),
    )
)


@dataclass(frozen=True)
class Meeting:
    label: str
    url: str


def find_meeting(text: str) -> Meeting | None:
    """The first meeting link in `text`."""
    found = [
        (match.start(), Meeting(label, match.group()))
        for label, pattern in _SERVICES
        if (match := pattern.search(text))
    ]
    return min(found, key=lambda pair: pair[0])[1] if found else None
