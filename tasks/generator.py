"""Creates the next occurrences of repeating self-tasks (F1.7, ADR-23), the
same way checklists.generator does for checklist runs (ADR-08): up to 48 h
ahead so an offline phone already holds them, in the organisation's timezone,
and idempotent through the (recurrence_rule, occurrence_start) constraint.
"""

from __future__ import annotations

import zoneinfo
from collections.abc import Iterator
from datetime import datetime, time, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from organisations.models import Organisation
from organisations.tenancy import tenant_context
from tasks import services
from tasks.models import Task, TaskRecurrenceRule

HORIZON = timedelta(hours=48)


def occurrences(
    rule: TaskRecurrenceRule,
    tz: zoneinfo.ZoneInfo,
    window_start: datetime,
    window_end: datetime,
) -> Iterator[datetime]:
    """Due times after `window_start`, up to and including `window_end`."""
    day = max(window_start.astimezone(tz).date(), rule.starts_on)
    last = window_end.astimezone(tz).date()
    if rule.ends_on is not None:
        last = min(last, rule.ends_on)
    while day <= last:
        if rule.kind != TaskRecurrenceRule.WEEKLY or day.weekday() in rule.weekdays:
            for hour, minute in rule.times:
                due = datetime.combine(day, time(hour, minute), tzinfo=tz)
                if window_start < due <= window_end:
                    yield due
        day += timedelta(days=1)


def generate_self_tasks(
    organisation: Organisation, *, now: datetime | None = None, horizon: timedelta = HORIZON
) -> int:
    """Creates any missing occurrences for `organisation`. Returns how many."""
    now = now or timezone.now()
    tz = zoneinfo.ZoneInfo(organisation.timezone)
    created = 0
    with tenant_context(organisation):
        rules = TaskRecurrenceRule.objects.active().filter(created_by__is_active=True)
        for rule in rules.select_related("created_by__organisation"):
            location = services.default_location(rule.created_by)
            if location is None:
                continue
            existing = set(
                Task.objects.filter(recurrence_rule=rule, occurrence_start__gt=now).values_list(
                    "occurrence_start", flat=True
                )
            )
            for due_at in occurrences(rule, tz, now, now + horizon):
                if due_at in existing:
                    continue
                try:
                    with transaction.atomic():
                        services.create_occurrence(rule=rule, location=location, due_at=due_at)
                except IntegrityError:
                    continue  # a concurrent pass created it first
                created += 1
    return created
