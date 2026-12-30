"""The one-time code behind both first-time PIN setup and a manager/
supervisor-triggered reset (accounts.views.pin_setup_view, docs/04-design.md
§1.2 PinSetupToken). Kept in `accounts` because it only
touches accounts.User/PinSetupToken; organisations.services.invite_member and
.reset_pin (which also create/touch a Membership) call into this.
"""

from __future__ import annotations

import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.utils import timezone

from accounts.models import PinSetupToken, User
from notifications.backends import sms_is_connected
from notifications.models import Notification, NotificationKind, NotificationStatus
from notifications.services import send_now
from notifications.sms import render_sms
from organisations.models import Membership

CODE_LENGTH = 6
CODE_VALID_HOURS = 24


def issue_pin_setup_code(
    *, user: User, created_by: User | None, recipient: Membership
) -> PinSetupToken:
    """Creates a token, sends the SMS, and returns the token. The token holds
    only the code's hash; the code itself is in the message."""
    code = "".join(secrets.choice(string.digits) for _ in range(CODE_LENGTH))
    token = PinSetupToken.objects.create(
        user=user,
        code_hash=make_password(code),
        sent_by_sms=sms_is_connected(),
        expires_at=timezone.now() + timedelta(hours=CODE_VALID_HOURS),
        created_by=created_by,
    )

    body = render_sms("pin_setup", {"code": code, "site_url": settings.SITE_URL})
    notification = Notification.objects.create(
        recipient=recipient,
        to_e164=user.phone_e164,
        channel=user.preferred_channel,
        kind=NotificationKind.PIN_SETUP,
        body=body,
        dedupe_key=_message_key(token),
        status=NotificationStatus.QUEUED,
        send_after=timezone.now(),
    )
    send_now(notification)
    return token


def current_token(user: User) -> PinSetupToken | None:
    """The one token whose code works now: a new code replaces the last one."""
    return (
        PinSetupToken.objects.filter(user=user, used_at__isnull=True, expires_at__gt=timezone.now())
        .order_by("-expires_at")
        .first()
    )


@dataclass(frozen=True)
class SetupMessage:
    text: str
    expires_at: datetime


def current_setup_message(membership: Membership) -> SetupMessage | None:
    """The message with this person's code, while the code still works."""
    token = current_token(membership.user)
    if token is None:
        return None
    message = Notification.objects.filter(
        recipient=membership, dedupe_key=_message_key(token)
    ).first()
    return SetupMessage(message.body, token.expires_at) if message else None


def _message_key(token: PinSetupToken) -> str:
    return f"pin-setup:{token.id}"
