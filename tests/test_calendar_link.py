"""F1.8 calendar link (ADR-26): a member's own shifts and tasks as a private,
read-only feed for Google Calendar, Apple Calendar or Outlook. Kampala is
UTC+3 all year, so 06:00 local is 03:00 UTC."""

from datetime import UTC, date, datetime, time, timedelta

import pytest
from django.utils import timezone

from tasks import calendar_link
from tasks.models import CalendarLink, TaskStatus
from tests.factories import (
    CalendarLinkFactory,
    LocationFactory,
    MembershipFactory,
    ShiftAssignmentFactory,
    ShiftFactory,
    TaskFactory,
)

pytestmark = pytest.mark.django_db

# Monday 13 October 2031, 06:00 in Kampala.
NOW = datetime(2031, 10, 13, 3, 0, tzinfo=UTC)
ZOOM = "https://us05web.zoom.us/j/81234567890?pwd=abc.1"


@pytest.fixture
def location(org_a):
    return LocationFactory(organisation=org_a, name="Main building")


@pytest.fixture
def staff(org_a):
    return MembershipFactory(organisation=org_a, role="staff")


@pytest.fixture
def link(staff):
    return calendar_link.turn_on(staff)


@pytest.fixture
def make_task(org_a, location, staff):
    def make(title="Clean Room 12", *, person=staff, due_at=NOW + timedelta(hours=2), **kwargs):
        return TaskFactory(
            organisation=org_a,
            location=location,
            assignee_location=False,
            assignee_membership=person,
            title=title,
            due_at=due_at,
            **kwargs,
        )

    return make


def _events(text: str) -> list[dict[str, str]]:
    """Reads the feed back as a calendar app would: joins folded lines, then
    splits each into a name and a value."""
    events, current = [], None
    for line in text.replace("\r\n ", "").split("\r\n"):
        if line == "BEGIN:VEVENT":
            current = {}
        elif line == "END:VEVENT":
            events.append(current)
            current = None
        elif current is not None:
            name, value = line.split(":", 1)
            current[name] = value
    return events


def _titles(link, now=NOW) -> list[str]:
    return [event["SUMMARY"] for event in _events(calendar_link.build(link, now=now))]


# --- what is in it ---


def test_f1_8_a_shift_shows_with_its_hours_and_place(org_a, location, staff, link):
    shift = ShiftFactory(
        organisation=org_a, location=location, name="Morning", start_time=time(6), end_time=time(14)
    )
    ShiftAssignmentFactory(
        organisation=org_a, shift=shift, membership=staff, date=date(2031, 10, 14)
    )
    (event,) = _events(calendar_link.build(link, now=NOW))
    assert event["SUMMARY"] == "Shift: Morning"
    assert event["LOCATION"] == "Main building"
    assert event["DTSTART"] == "20311014T030000Z"
    assert event["DTEND"] == "20311014T110000Z"


def test_f1_8_hours_are_in_the_organisations_own_time(org_a, location, staff, link):
    org_a.timezone = "Africa/Lagos"  # UTC+1; the server and these tests use others
    org_a.save()
    shift = ShiftFactory(
        organisation=org_a, location=location, start_time=time(6), end_time=time(14)
    )
    ShiftAssignmentFactory(
        organisation=org_a, shift=shift, membership=staff, date=date(2031, 10, 14)
    )
    fresh = CalendarLink.unscoped.get(pk=link.pk)
    (event,) = _events(calendar_link.build(fresh, now=NOW))
    assert (event["DTSTART"], event["DTEND"]) == ("20311014T050000Z", "20311014T130000Z")


def test_f1_8_a_night_shift_ends_the_next_morning(org_a, location, staff, link):
    shift = ShiftFactory(
        organisation=org_a, location=location, name="Night", start_time=time(22), end_time=time(6)
    )
    ShiftAssignmentFactory(
        organisation=org_a, shift=shift, membership=staff, date=date(2031, 10, 14)
    )
    (event,) = _events(calendar_link.build(link, now=NOW))
    assert (event["DTSTART"], event["DTEND"]) == ("20311014T190000Z", "20311015T030000Z")


def test_f1_8_a_task_shows_when_it_is_due_and_links_back(link, make_task, settings):
    settings.SITE_URL = "https://work.example.ug"
    task = make_task()
    (event,) = _events(calendar_link.build(link, now=NOW))
    assert event["SUMMARY"] == "Due: Clean Room 12"
    assert event["DTSTART"] == "20311013T050000Z"
    assert event["LOCATION"] == "Main building"
    assert event["URL"] == f"https://work.example.ug/tasks/{task.id}/"
    assert event["TRANSP"] == "TRANSPARENT"  # a due time doesn't make anyone busy


def test_f1_9_a_meeting_has_its_join_link_where_calendars_look_for_it(link, make_task):
    make_task("Weekly briefing", description=f"Join here: {ZOOM}")
    (event,) = _events(calendar_link.build(link, now=NOW))
    assert event["SUMMARY"] == "Weekly briefing"
    assert event["LOCATION"] == ZOOM
    assert (event["DTSTART"], event["DTEND"]) == ("20311013T050000Z", "20311013T060000Z")
    assert "Main building" in event["DESCRIPTION"]


def test_f1_8_only_my_own_open_work_is_in_it(org_a, location, staff, link, make_task):
    colleague = MembershipFactory(organisation=org_a, role="staff")
    shift = ShiftFactory(organisation=org_a, location=location, name="Morning")
    ShiftAssignmentFactory(
        organisation=org_a, shift=shift, membership=colleague, date=date(2031, 10, 14)
    )
    closed = ShiftFactory(organisation=org_a, location=location, name="Closed", is_active=False)
    ShiftAssignmentFactory(
        organisation=org_a, shift=closed, membership=staff, date=date(2031, 10, 14)
    )
    make_task("Mine")
    make_task("Mine, with a problem", status=TaskStatus.FLAGGED, flag_kind="problem")
    make_task("Someone else's", person=colleague)
    make_task("Finished", status=TaskStatus.DONE)
    make_task("Called off", status=TaskStatus.CANCELLED)
    make_task("Long ago", due_at=NOW - timedelta(days=15))
    make_task("Far ahead", due_at=NOW + timedelta(days=61))
    assert sorted(_titles(link)) == ["Due: Mine", "Due: Mine\\, with a problem"]


def test_f1_8_work_for_my_shift_is_mine_too(org_a, location, staff, link):
    shift = ShiftFactory(organisation=org_a, location=location, name="Morning")
    ShiftAssignmentFactory(
        organisation=org_a, shift=shift, membership=staff, date=date(2031, 10, 14)
    )
    TaskFactory(
        organisation=org_a,
        location=location,
        assignee_location=False,
        assignee_shift=shift,
        shift_date=date(2031, 10, 14),
        title="Open the bar",
        due_at=datetime(2031, 10, 14, 4, 0, tzinfo=UTC),
    )
    assert _titles(link) == ["Shift: Morning", "Due: Open the bar"]


# --- the file itself ---


def test_f1_8_nothing_typed_into_a_title_can_change_the_file(link, make_task):
    make_task("x\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nSUMMARY:Fake", description="")
    make_task("a\u2028b; c, d \\ e\x07")  # and a control character, which is not allowed at all
    events = _events(calendar_link.build(link, now=NOW))
    assert len(events) == 2
    assert {event["SUMMARY"] for event in events} == {
        "Due: x\\nEND:VEVENT\\nBEGIN:VEVENT\\nSUMMARY:Fake",
        "Due: a\\nb\\; c\\, d \\\\ e",
    }


def test_f1_8_lines_are_short_and_end_the_way_the_format_requires(link, make_task):
    make_task("Ŋŋ é 🙂 " * 14)
    text = calendar_link.build(link, now=NOW)
    assert text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert text.endswith("END:VCALENDAR\r\n")
    assert "\n" not in text.replace("\r\n", "")
    assert max(len(line.encode()) for line in text.split("\r\n")) <= 75


# --- the link ---


def test_f1_8_calendar_apps_need_no_login(client, link, make_task):
    make_task(due_at=timezone.now() + timedelta(hours=1))
    response = client.get(f"/ical/{link.token}.ics")
    assert response.status_code == 200
    assert response["Content-Type"] == "text/calendar; charset=utf-8"
    assert response["Cache-Control"] == "private, no-store"
    assert "Due: Clean Room 12" in response.content.decode()


def test_f1_8_it_is_read_only(client, link):
    assert client.post(f"/ical/{link.token}.ics").status_code == 405


def test_f1_8_a_new_link_stops_the_old_one(client, staff, link):
    old = link.token
    new = calendar_link.turn_on(staff).token
    assert new != old
    assert len(new) >= 43  # 256 bits: nobody guesses it
    assert client.get(f"/ical/{old}.ics").status_code == 404
    assert client.get(f"/ical/{new}.ics").status_code == 200


@pytest.mark.parametrize("removed", ["from the organisation", "from WorkFlow"])
def test_f1_8_someone_who_left_has_no_calendar(client, staff, link, removed):
    record = staff if removed == "from the organisation" else staff.user
    record.is_active = False
    record.save()
    assert client.get(f"/ical/{link.token}.ics").status_code == 404


def test_f1_8_a_wrong_link_finds_nothing(client, link):
    assert client.get("/ical/guess.ics").status_code == 404


def test_f1_8_a_link_and_its_member_share_an_organisation(org_b, staff):
    with pytest.raises(ValueError, match="organisation"):
        CalendarLinkFactory(organisation=org_b, membership=staff)


# --- the page ---


def test_f1_8_the_page_needs_a_login(client):
    assert "/login/" in client.get("/calendar/").url


def test_f1_8_there_is_no_link_until_the_member_asks_for_one(staff, login_as):
    body = login_as(staff).get("/calendar/").content.decode()
    assert "Turn on my calendar link" in body
    assert not CalendarLink.unscoped.exists()


def test_f1_8_turning_it_on_shows_the_link(staff, login_as, settings):
    settings.SITE_URL = "https://work.example.ug"
    client = login_as(staff)
    assert client.post("/calendar/on/").status_code == 302
    token = CalendarLink.unscoped.get(membership=staff).token
    body = client.get("/calendar/").content.decode()
    assert f'value="https://work.example.ug/ical/{token}.ics"' in body


def test_f1_8_turning_it_off_stops_the_link(client, staff, link, login_as):
    login_as(staff).post("/calendar/off/")
    assert client.get(f"/ical/{link.token}.ics").status_code == 404
    assert "Turn on my calendar link" in client.get("/calendar/").content.decode()


@pytest.mark.parametrize("path", ["/calendar/on/", "/calendar/off/"])
def test_f1_8_changes_need_a_button_press(staff, login_as, path):
    assert login_as(staff).get(path).status_code == 405


@pytest.mark.parametrize("path", ["/app/", "/tasks/my/"])
def test_f1_8_staff_find_it_in_the_field_app_and_the_menu(staff, login_as, path):
    assert 'href="/calendar/"' in login_as(staff).get(path).content.decode()
