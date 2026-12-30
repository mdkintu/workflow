"""Celery tasks for repeating self-tasks (F1.7, ADR-23). Same shape as
checklists/tasks.py: one idempotent job per organisation, passed by id."""

from __future__ import annotations

import logging

from celery import shared_task

from organisations.models import Organisation
from tasks.generator import generate_self_tasks

logger = logging.getLogger(__name__)


@shared_task(time_limit=60, soft_time_limit=50, acks_late=True)
def generate_recurring_tasks() -> int:
    org_ids = list(Organisation.objects.filter(is_active=True).values_list("id", flat=True))
    for org_id in org_ids:
        generate_recurring_tasks_for_org.delay(str(org_id))
    return len(org_ids)


@shared_task(time_limit=300, soft_time_limit=270, acks_late=True)
def generate_recurring_tasks_for_org(org_id: str) -> int:
    organisation = Organisation.objects.get(pk=org_id, is_active=True)
    created = generate_self_tasks(organisation)
    if created:
        logger.info("tasks: generated %d repeating tasks for organisation %s", created, org_id)
    return created
