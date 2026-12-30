"""F1.9 meeting links (ADR-26): a Zoom, Google Meet or Teams link pasted into a
task's details becomes a Join button, on the task page and in the field app."""

from datetime import timedelta

import pytest
from django.utils import timezone

from sync import pull
from tasks.meetings import find_meeting
from tests.factories import LocationFactory, MembershipFactory, TaskFactory

ZOOM = "https://us05web.zoom.us/j/81234567890?pwd=aBcD_efG-h.1"
INVITATION = f"""Mark is inviting you to a scheduled Zoom meeting.

Topic: Weekly briefing
Join Zoom Meeting
{ZOOM}

Meeting ID: 812 3456 7890
Passcode: 123456
Find your local number: https://us05web.zoom.us/u/kdXyz"""

# (what was typed, the link people should get or None)
CASES = [
    (ZOOM, ZOOM),
    (INVITATION, ZOOM),
    ("Join at https://zoom.us/j/123.", "https://zoom.us/j/123"),
    ("Join (https://zoom.us/j/123)", "https://zoom.us/j/123"),
    ("https://zoom.us/my/tergym", "https://zoom.us/my/tergym"),
    ("HTTPS://ZOOM.US/j/123", "HTTPS://ZOOM.US/j/123"),
    (
        "At 10: https://meet.google.com/abc-defg-hij, be early",
        "https://meet.google.com/abc-defg-hij",
    ),
    ("https://teams.live.com/meet/9312?p=x", "https://teams.live.com/meet/9312?p=x"),
    (
        "https://teams.microsoft.com/l/meetup-join/19%3ameeting_x/0?context=%7b%7d",
        "https://teams.microsoft.com/l/meetup-join/19%3ameeting_x/0?context=%7b%7d",
    ),
    (
        "First https://meet.google.com/abc-defg-hij then https://zoom.us/j/1",
        "https://meet.google.com/abc-defg-hij",
    ),
    # Only the real meeting service gets a button that says it is one.
    ("https://zoom.us.evil.example/j/123", None),
    ("https://evilzoom.us/j/123", None),
    ("https://zoom.us@evil.example/j/123", None),
    ("https://evil.example\\@zoom.us/j/123", None),
    ("http://zoom.us/j/123", None),
    ("https://zoom.us/s/123?zak=secret", None),  # the host's own start link
    ("https://zoom.us/download", None),
    ("https://zoom.us/j/", None),
    ("https://example.com/menu", None),
    ("Mop the floor", None),
    ("", None),
]


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_f1_9_only_real_meeting_links_are_recognised(text, expected):
    meeting = find_meeting(text)
    assert (meeting.url if meeting else None) == expected


@pytest.mark.parametrize(
    ("url", "label"),
    [
        (ZOOM, "Join Zoom meeting"),
        ("https://meet.google.com/abc-defg-hij", "Join Google Meet"),
        ("https://teams.live.com/meet/9312", "Join Teams meeting"),
    ],
)
def test_f1_9_the_button_names_the_service(url, label):
    assert str(find_meeting(url).label) == label


@pytest.fixture
def task(org_a):
    person = MembershipFactory(organisation=org_a, role="staff")
    return TaskFactory(
        organisation=org_a,
        location=LocationFactory(organisation=org_a),
        assignee_location=False,
        assignee_membership=person,
        title="Weekly briefing",
        description=INVITATION,
        due_at=timezone.now() + timedelta(hours=1),
    )


@pytest.mark.django_db
def test_f1_9_the_task_page_has_a_join_button(task, login_as):
    body = login_as(task.assignee_membership).get(f"/tasks/{task.id}/").content.decode()
    assert f'href="{ZOOM}" target="_blank" rel="noopener noreferrer"' in body
    assert "Join Zoom meeting" in body


@pytest.mark.django_db
def test_f1_9_an_ordinary_task_has_no_join_button(task, login_as):
    task.description = "See https://zoom.us.evil.example/j/123"
    task.save()
    body = login_as(task.assignee_membership).get(f"/tasks/{task.id}/").content.decode()
    assert 'data-testid="join"' not in body


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/tasks/new/", "/tasks/new/self/"])
def test_f1_9_the_forms_say_how_to_add_a_meeting(org_a, login_as, path):
    supervisor = MembershipFactory(organisation=org_a, role="supervisor")
    assert "Join button" in login_as(supervisor).get(path).content.decode()


@pytest.mark.django_db
def test_f1_9_the_phone_gets_the_link_with_the_task(task, login_as, monkeypatch):
    monkeypatch.setattr(pull, "LAG", timedelta(0))  # the task is only just saved
    client = login_as(task.assignee_membership)

    def row():
        return client.get("/api/sync/pull").json()["changes"]["tasks"][0]

    assert row()["meeting"] == {"label": "Join Zoom meeting", "url": ZOOM}
    task.description = "Bring the keys"
    task.save()
    assert row()["meeting"] is None
