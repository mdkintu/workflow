"""The private calendar link (F1.8, ADR-26): a member's own shifts and open
tasks as an iCalendar file (RFC 5545), which Google Calendar, Apple Calendar
and Outlook read again by themselves. Nothing comes back."""

from __future__ import annotations

import re
import secrets
import zoneinfo
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.urls import reverse
from django.utils.translation import gettext as _

from organisations.models import Membership, ShiftAssignment
from organisations.tenancy import tenant_context
from tasks.models import OPEN_STATUSES, CalendarLink, Task, TaskStatus

PAST = timedelta(days=14)
AHEAD = timedelta(days=60)
MEETING_LENGTH = timedelta(hours=1)  # a task has no end time; calendars need one

Event = list[tuple[str, str]]


def turn_on(membership: Membership) -> CalendarLink:
    """Gives the member a new link. The one they had before stops working."""
    with tenant_context(membership.organisation):
        link, _created = CalendarLink.objects.update_or_create(
            membership=membership, defaults={"token": secrets.token_urlsafe(32)}
        )
    return link


def turn_off(membership: Membership) -> None:
    with tenant_context(membership.organisation):
        CalendarLink.objects.filter(membership=membership).delete()


def find(token: str) -> CalendarLink | None:
    # `.unscoped` is required here, not a shortcut: like TenantMiddleware, this
    # works out which organisation applies. The secret token is the login.
    return (
        CalendarLink.unscoped.select_related("membership__organisation")
        .filter(token=token, membership__is_active=True, membership__user__is_active=True)
        .first()
    )


def address(link: CalendarLink) -> str:
    return settings.SITE_URL + reverse("calendar-feed", args=[link.token])


def build(link: CalendarLink, *, now: datetime) -> str:
    membership = link.membership
    organisation = membership.organisation
    with tenant_context(organisation):
        events = [*_shifts(membership, now), *_tasks(membership, now)]
    lines = [
        ("BEGIN", "VCALENDAR"),
        ("VERSION", "2.0"),
        ("PRODID", "-//WorkFlow//Calendar link//EN"),
        ("X-WR-CALNAME", _text(f"{organisation.name} (WorkFlow)")),
        ("REFRESH-INTERVAL;VALUE=DURATION", "PT1H"),
        ("X-PUBLISHED-TTL", "PT1H"),
    ]
    for event in events:
        lines += [("BEGIN", "VEVENT"), *event, ("END", "VEVENT")]
    lines.append(("END", "VCALENDAR"))
    return "".join(_fold(f"{name}:{value}") + "\r\n" for name, value in lines)


def _shifts(membership: Membership, now: datetime) -> Iterator[Event]:
    tz = zoneinfo.ZoneInfo(membership.organisation.timezone)
    today = now.astimezone(tz).date()
    entries = (
        ShiftAssignment.objects.filter(
            membership=membership,
            shift__is_active=True,
            date__range=(today - PAST, today + AHEAD),
        )
        .select_related("shift__location")
        .order_by("date", "shift__start_time")
    )
    for entry in entries:
        start, end = entry.hours(tz)
        yield [
            ("UID", str(entry.id)),
            ("DTSTAMP", _utc(max(entry.updated_at, entry.shift.updated_at))),
            ("DTSTART", _utc(start)),
            ("DTEND", _utc(end)),
            ("SUMMARY", _text(_("Shift: %s") % entry.shift.name)),
            ("LOCATION", _text(entry.shift.location.name)),
        ]


def _tasks(membership: Membership, now: datetime) -> Iterator[Event]:
    tasks = (
        Task.objects.mine(membership)
        .filter(
            status__in=(*OPEN_STATUSES, TaskStatus.FLAGGED),
            due_at__range=(now - PAST, now + AHEAD),
        )
        .select_related("location")
        .order_by("due_at")
    )
    for task in tasks:
        page = settings.SITE_URL + reverse("tasks:detail", args=[task.id])
        open_it = _("Open in WorkFlow: %s") % page
        event = [
            ("UID", str(task.id)),
            ("DTSTAMP", _utc(task.updated_at)),
            ("DTSTART", _utc(task.due_at)),
            ("URL", page),
        ]
        if meeting := task.meeting:
            event += [
                ("DTEND", _utc(task.due_at + MEETING_LENGTH)),
                ("SUMMARY", _text(task.title)),
                ("LOCATION", _text(meeting.url)),  # calendar apps look for join links here
                ("DESCRIPTION", _text(f"{task.location.name}\n{open_it}")),
            ]
        else:
            event += [
                ("TRANSP", "TRANSPARENT"),  # being due doesn't make anyone busy
                ("SUMMARY", _text(_("Due: %s") % task.title)),
                ("LOCATION", _text(task.location.name)),
                ("DESCRIPTION", _text(open_it)),
            ]
        yield event


def _utc(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _text(value: str) -> str:
    """Escapes a text value, so nothing people type can add lines of its own."""
    value = re.sub(r"([\\;,])", r"\\\1", "\n".join(value.splitlines()))
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value).replace("\n", "\\n")


def _fold(line: str) -> str:
    """At most 75 bytes a line, without cutting a character in half."""
    out, size = [], 0
    for char in line:
        width = len(char.encode())
        if size + width > 75:
            out.append("\r\n ")
            size = 1
        out.append(char)
        size += width
    return "".join(out)
