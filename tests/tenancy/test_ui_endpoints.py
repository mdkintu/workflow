"""Cross-tenant leak tests for the ADR-21 endpoints (CLAUDE.md: every new
endpoint gets one here): the bell's list and "seen", and the task board."""

from datetime import timedelta

import pytest
from django.utils import timezone

from organisations.models import MemberActivity
from tasks.models import CalendarLink, Task
from tests.factories import (
    CalendarLinkFactory,
    LocationFactory,
    MembershipFactory,
    NotificationFactory,
    TaskFactory,
    TaskRecurrenceRuleFactory,
)

pytestmark = pytest.mark.django_db


def test_notification_list_never_shows_another_organisations_rows(org_a, org_b, login_as):
    person = MembershipFactory(organisation=org_a, role="manager")
    # The same person, in another organisation, with a notification there.
    other = MembershipFactory(organisation=org_b, role="manager", user=person.user)
    NotificationFactory(organisation=org_b, recipient=other, body="Org B secret")

    body = login_as(person).get("/notifications/").content.decode()

    assert "Org B secret" not in body


def test_marking_seen_only_touches_my_own_organisation(org_a, org_b, login_as):
    person = MembershipFactory(organisation=org_a, role="manager")
    other = MembershipFactory(organisation=org_b, role="manager", user=person.user)

    login_as(person).post("/notifications/seen/")

    assert (
        MemberActivity.unscoped.filter(membership=person)
        .exclude(notifications_seen_at=None)
        .exists()
    )
    assert not MemberActivity.unscoped.filter(membership=other).exists()


def test_the_task_board_never_shows_another_organisations_tasks(org_a, org_b, login_as):
    manager = MembershipFactory(organisation=org_a, role="manager")
    TaskFactory(
        organisation=org_b,
        location=LocationFactory(organisation=org_b),
        created_by=MembershipFactory(organisation=org_b, role="manager"),
        title="Org B task",
        due_at=timezone.now(),
    )
    body = login_as(manager).get("/tasks/?view=board").content.decode()
    assert "Org B task" not in body


def test_another_organisations_task_cannot_be_moved_from_the_board(org_a, org_b, login_as):
    manager = MembershipFactory(organisation=org_a, role="manager")
    task = TaskFactory(
        organisation=org_b,
        location=LocationFactory(organisation=org_b),
        created_by=MembershipFactory(organisation=org_b, role="manager"),
    )
    response = login_as(manager).post(f"/tasks/{task.id}/start/", {"next": "/tasks/?view=board"})
    assert response.status_code == 404


def test_another_organisations_repeating_task_cannot_be_stopped(org_a, org_b, login_as):
    manager = MembershipFactory(organisation=org_a, role="manager")
    LocationFactory(organisation=org_b)
    rule = TaskRecurrenceRuleFactory(organisation=org_b)
    task = TaskFactory(organisation=org_b, recurrence_rule=rule)
    response = login_as(manager).post(f"/tasks/{task.id}/stop-repeating/")
    rule.refresh_from_db()
    assert response.status_code == 404
    assert rule.is_active is True


def test_a_self_task_never_lands_in_another_organisation(org_a, org_b, login_as):
    person = MembershipFactory(organisation=org_a, role="staff")
    LocationFactory(organisation=org_b, name="Org B only")
    due = timezone.localdate() + timedelta(days=1)
    login_as(person).post(
        "/tasks/new/self/", {"title": "x", "due_date": due.isoformat(), "due_time": "09:00"}
    )
    assert not Task.unscoped.exists()


def test_a_calendar_link_only_shows_its_own_organisation(org_a, org_b, login_as, client):
    """The same person in two organisations has a link for each. Who is logged
    in where makes no difference: calendar apps never are."""
    here = MembershipFactory(organisation=org_a, role="staff")
    there = MembershipFactory(organisation=org_b, role="staff", user=here.user)
    for person, title in ((here, "Org A task"), (there, "Org B task")):
        TaskFactory(
            organisation=person.organisation,
            assignee_location=False,
            assignee_membership=person,
            title=title,
        )
    link = CalendarLinkFactory(organisation=org_a, membership=here)
    CalendarLinkFactory(organisation=org_b, membership=there)

    def check():
        body = client.get(f"/ical/{link.token}.ics").content.decode()
        assert "Org A task" in body
        assert "Org B task" not in body

    check()
    client.force_login(here.user)  # logged in, but hasn't picked an organisation
    check()
    login_as(there)
    check()


def test_changing_my_calendar_link_leaves_every_other_link_alone(org_a, org_b, login_as):
    here = MembershipFactory(organisation=org_a, role="staff")
    there = MembershipFactory(organisation=org_b, role="staff", user=here.user)
    other = CalendarLinkFactory(organisation=org_b, membership=there)
    colleague = CalendarLinkFactory(organisation=org_a)
    client = login_as(here)

    client.post("/calendar/on/")
    assert CalendarLink.unscoped.filter(membership=here).exists()
    assert other.token not in client.get("/calendar/").content.decode()
    client.post("/calendar/off/")

    left = set(CalendarLink.unscoped.values_list("token", flat=True))
    assert left == {other.token, colleague.token}


def test_a_setup_code_is_not_shown_to_another_organisation(org_a, org_b, login_as):
    person = MembershipFactory(organisation=org_a, role="staff", user__must_set_pin=True)
    login_as(MembershipFactory(organisation=org_a, role="owner")).post(
        f"/org/people/{person.id}/reset-pin/"
    )
    stranger = login_as(MembershipFactory(organisation=org_b, role="owner"))
    assert stranger.get(f"/org/people/{person.id}/code/").status_code == 404
