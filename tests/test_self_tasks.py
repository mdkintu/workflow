"""F1.7 self-tasks (ADR-23): anyone may create a task for themselves, once or
repeating. Kampala is UTC+3, so 09:00 local is 06:00 UTC."""

from datetime import UTC, date, datetime, timedelta

import pytest
from django.utils import timezone

from organisations.models import AuditEvent
from tasks.generator import generate_self_tasks
from tasks.models import Task, TaskRecurrenceRule
from tasks.tasks import generate_recurring_tasks
from tests.factories import (
    LocationFactory,
    MembershipFactory,
    MembershipLocationFactory,
    TaskRecurrenceRuleFactory,
)

pytestmark = pytest.mark.django_db

# Monday 13 October 2031, 06:00 in Kampala.
NOW = datetime(2031, 10, 13, 3, 0, tzinfo=UTC)
URL = "/tasks/new/self/"


@pytest.fixture
def location(org_a):
    return LocationFactory(organisation=org_a, name="Main building")


@pytest.fixture
def staff(org_a, location):
    return MembershipFactory(organisation=org_a, role="staff")


def _form(**overrides):
    tomorrow = timezone.localdate() + timedelta(days=1)
    return {
        "title": "Check generator fuel",
        "due_date": tomorrow.isoformat(),
        "due_time": "09:00",
        "reminder_lead_min": "",
        **overrides,
    }


def _tasks(org):
    return Task.unscoped.filter(organisation=org).order_by("due_at")


# --- the form ---


def test_f1_7_staff_create_a_task_for_themselves(org_a, staff, location, login_as):
    response = login_as(staff).post(URL, _form())

    task = _tasks(org_a).get()
    assert response.status_code == 302
    assert response.url == f"/tasks/{task.id}/"
    assert task.assignee_membership == staff
    assert task.created_by == staff
    assert task.location == location
    assert task.recurrence_rule is None
    assert AuditEvent.unscoped.filter(action="task.create", target_id=task.id).exists()


def test_f1_7_the_task_goes_to_the_persons_own_linked_location(org_a, staff, login_as):
    LocationFactory(organisation=org_a, name="Annex", sort_order=0)
    bar = LocationFactory(organisation=org_a, name="Bar", sort_order=9)
    MembershipLocationFactory(organisation=org_a, membership=staff, location=bar)
    login_as(staff).post(URL, _form())
    assert _tasks(org_a).get().location == bar


def test_f1_7_an_organisation_without_a_location_gets_an_explanation(org_a, login_as):
    person = MembershipFactory(organisation=org_a, role="staff")
    response = login_as(person).post(URL, _form())
    assert response.status_code == 200
    assert "Ask a manager to add a location first." in response.content.decode()
    assert not _tasks(org_a).exists()


def test_f1_7_a_repeating_task_starts_with_the_chosen_day(org_a, staff, login_as):
    login_as(staff).post(URL, _form(recurs="on", kind="daily"))

    rule = TaskRecurrenceRule.unscoped.get()
    first = _tasks(org_a).first()
    assert rule.title == "Check generator fuel"
    assert first.recurrence_rule == rule
    assert first.occurrence_start == first.due_at
    assert timezone.localtime(first.due_at).hour == 9


def test_f1_7_one_person_can_have_two_repeating_tasks_from_the_same_day(org_a, staff, login_as):
    client = login_as(staff)
    client.post(URL, _form(title="One", recurs="on", kind="daily"))
    client.post(URL, _form(title="Two", recurs="on", kind="daily"))
    assert TaskRecurrenceRule.unscoped.count() == 2


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"kind": "weekly"}, "Choose at least one day"),
        ({"kind": ""}, "Choose frequency"),
        ({"kind": "daily", "ends_on": "2020-01-01"}, "It can&#x27;t stop before it starts."),
    ],
)
def test_f1_7_repeat_mistakes_are_explained_on_the_page(org_a, staff, login_as, overrides, message):
    response = login_as(staff).post(URL, _form(recurs="on", **overrides))
    assert response.status_code == 200
    assert message in response.content.decode()
    assert not _tasks(org_a).exists()


def test_f1_7_a_weekly_task_must_start_on_one_of_its_days(org_a, staff, login_as):
    start = timezone.localdate() + timedelta(days=1)
    other_day = str((start.weekday() + 1) % 7)
    response = login_as(staff).post(URL, _form(recurs="on", kind="weekly", weekdays=[other_day]))
    assert "The due date must be one of the chosen days." in response.content.decode()


def test_f1_7_every_reminder_offered_on_the_page_is_accepted(org_a, staff, login_as):
    client = login_as(staff)
    page = client.get(URL)
    choices = [value for value, _label in page.context["form"].fields["reminder_lead_min"].choices]
    for value in choices:
        assert f'<option value="{value}"' in page.content.decode()
        assert client.post(URL, _form(reminder_lead_min=value)).status_code == 302
    assert "1440" not in page.content.decode()


# --- the generator ---


def _rule(org, person, **kwargs):
    return TaskRecurrenceRuleFactory(
        organisation=org,
        created_by=person,
        **{"title": "Fuel", "times": [[9, 0]], "starts_on": date(2031, 10, 1), **kwargs},
    )


def test_f1_7_daily_tasks_are_created_48_hours_ahead(org_a, staff):
    rule = _rule(org_a, staff, photo_required=True, reminder_lead_min=15)

    assert generate_self_tasks(org_a, now=NOW) == 2
    tasks = list(_tasks(org_a))
    assert [t.due_at for t in tasks] == [
        datetime(2031, 10, 13, 6, 0, tzinfo=UTC),
        datetime(2031, 10, 14, 6, 0, tzinfo=UTC),
    ]
    assert {t.recurrence_rule_id for t in tasks} == {rule.id}
    assert tasks[0].title == "Fuel"
    assert tasks[0].assignee_membership == staff
    assert tasks[0].photo_required is True
    assert tasks[0].reminder_lead_min == 15


def test_f1_7_generating_twice_creates_nothing_new(org_a, staff):
    _rule(org_a, staff)
    generate_self_tasks(org_a, now=NOW)
    assert generate_self_tasks(org_a, now=NOW) == 0


def test_f1_7_weekly_tasks_only_fall_on_the_chosen_days(org_a, staff):
    _rule(org_a, staff, kind="weekly", weekdays=[1])  # Tuesday
    generate_self_tasks(org_a, now=NOW)
    assert [timezone.localtime(t.due_at).date() for t in _tasks(org_a)] == [date(2031, 10, 14)]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"is_active": False},
        {"ends_on": date(2031, 10, 12)},
        {"starts_on": date(2031, 10, 20)},
    ],
    ids=["stopped", "ended", "not-started"],
)
def test_f1_7_rules_that_are_not_running_create_nothing(org_a, staff, kwargs):
    _rule(org_a, staff, **kwargs)
    assert generate_self_tasks(org_a, now=NOW) == 0


def test_f1_7_people_who_left_get_no_more_tasks(org_a, staff):
    _rule(org_a, staff)
    staff.is_active = False
    staff.save()
    assert generate_self_tasks(org_a, now=NOW) == 0


def test_f1_7_the_scheduled_job_covers_every_organisation(org_a, org_b, staff):
    LocationFactory(organisation=org_b)
    other = MembershipFactory(organisation=org_b, role="staff")
    today = timezone.localdate()
    _rule(org_a, staff, starts_on=today)
    _rule(org_b, other, starts_on=today)
    generate_recurring_tasks()
    assert _tasks(org_a).exists()
    assert _tasks(org_b).exists()


# --- stopping ---


def test_f1_7_the_owner_stops_a_repeating_task(org_a, staff, login_as):
    rule = _rule(org_a, staff)
    generate_self_tasks(org_a, now=NOW)
    task = _tasks(org_a).first()
    client = login_as(staff)
    assert "Stop repeating" in client.get(f"/tasks/{task.id}/").content.decode()

    response = client.post(f"/tasks/{task.id}/stop-repeating/")

    rule.refresh_from_db()
    assert response.status_code == 302
    assert rule.is_active is False
    assert "Stop repeating" not in client.get(f"/tasks/{task.id}/").content.decode()


def test_f1_7_colleagues_cannot_stop_someone_elses_repeat(org_a, staff, login_as):
    rule = _rule(org_a, staff)
    generate_self_tasks(org_a, now=NOW)
    colleague = MembershipFactory(organisation=org_a, role="staff")
    response = login_as(colleague).post(f"/tasks/{_tasks(org_a).first().id}/stop-repeating/")
    rule.refresh_from_db()
    assert response.status_code == 403
    assert rule.is_active is True
