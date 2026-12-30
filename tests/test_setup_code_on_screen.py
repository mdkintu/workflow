"""X.2 while SMS isn't connected (ADR-27): a setup code shows on the screen of
whoever asked for it, to pass on. Whoever reads a code can log in as that
person, so most of these tests are about who must not see one."""

import re
from datetime import timedelta
from urllib.parse import quote, urlsplit

import pytest
from django.utils import timezone

from accounts.models import PinSetupToken
from notifications.backends import console
from organisations.models import AuditEvent, Membership
from organisations.permissions import can
from tests.factories import MembershipFactory

pytestmark = pytest.mark.django_db

INVITE = {"phone": "0772030000", "name": "Peter Okello", "role": "staff"}


@pytest.fixture
def owner(org_a):
    return MembershipFactory(organisation=org_a, role="owner")


@pytest.fixture
def staff(org_a):
    return MembershipFactory(organisation=org_a, role="staff")


def _message(response) -> str | None:
    """The setup message on the page, if there is one."""
    found = re.search(r"Your WorkFlow setup code is \d{6}\.[^<]*", response.content.decode())
    return found.group().strip() if found else None


# --- getting someone in ---


def test_x_2_someone_invited_can_join_with_the_code_on_screen(client, owner, login_as, settings):
    settings.SITE_URL = "https://work.example.ug"
    page = login_as(owner).post("/org/people/invite/", INVITE, follow=True)
    assert "Peter Okello" in page.content.decode()
    message = _message(page)
    code = re.search(r"\d{6}", message).group()
    link = re.search(r"https://\S+", message).group()
    assert link.startswith("https://work.example.ug/")

    client.logout()  # from here on it's Peter's phone
    path = urlsplit(link).path
    assert client.get(path).status_code == 200
    joined = client.post(
        path,
        {"identifier": INVITE["phone"], "code": code, "pin": "2580", "pin_confirm": "2580"},
        follow=True,
    )
    assert joined.redirect_chain[-1][0] == "/app/"


def test_x_2_the_message_can_go_straight_to_the_persons_whatsapp(owner, login_as):
    page = login_as(owner).post("/org/people/invite/", INVITE, follow=True)
    link = f'href="https://wa.me/256772030000?text={quote(_message(page))}"'
    assert link in page.content.decode()


def test_x_2_a_reset_shows_the_new_code_and_doesnt_say_it_was_sent(owner, staff, login_as):
    page = login_as(owner).post(f"/org/people/{staff.id}/reset-pin/", follow=True)
    assert _message(page)
    assert "Sent a new PIN setup code" not in page.content.decode()


def test_x_2_someone_with_a_code_can_find_where_to_type_it(client):
    assert 'href="/pin/setup/"' in client.get("/login/").content.decode()
    assert "SMS" not in client.get("/pin/setup/").content.decode()


# --- when there is nothing to show ---


@pytest.mark.parametrize("change", ["used", "expired"])
def test_x_2_a_code_that_no_longer_works_is_not_shown(owner, staff, login_as, change):
    client = login_as(owner)
    client.post(f"/org/people/{staff.id}/reset-pin/")
    now = timezone.now()
    tokens = PinSetupToken.objects.filter(user=staff.user)
    if change == "used":
        tokens.update(used_at=now)
    else:
        tokens.update(expires_at=now - timedelta(minutes=1))
    assert client.get(f"/org/people/{staff.id}/code/").url == "/org/people/"


def test_x_2_with_sms_connected_the_code_only_goes_by_sms(owner, staff, login_as, sms_connected):
    client = login_as(owner)
    page = client.post(f"/org/people/{staff.id}/reset-pin/", follow=True)
    assert _message(page) is None
    assert "Sent a new PIN setup code" in page.content.decode()
    assert client.get(f"/org/people/{staff.id}/code/").url == "/org/people/"


# --- who may see a code ---


@pytest.mark.parametrize(
    ("viewer", "person", "has_a_pin", "expected"),
    [
        ("owner", "manager", True, True),
        ("manager", "staff", True, True),
        ("supervisor", "staff", True, True),
        # Someone's equal or senior: the code would let you take over their account.
        ("owner", "owner", True, False),
        ("manager", "owner", True, False),
        ("manager", "manager", True, False),
        ("supervisor", "supervisor", True, False),
        ("staff", "staff", True, False),
        # Someone new has no account to take over yet, but might be senior.
        ("owner", "owner", False, True),
        ("manager", "manager", False, True),
        ("manager", "owner", False, False),
        ("supervisor", "manager", False, False),
        ("supervisor", "supervisor", False, False),
    ],
)
def test_who_may_see_a_code(org_a, viewer, person, has_a_pin, expected):
    viewer = MembershipFactory(organisation=org_a, role=viewer)
    person = MembershipFactory(organisation=org_a, role=person, user__must_set_pin=not has_a_pin)
    assert can(viewer, "pin.see_code", person) is expected


def test_nobody_is_shown_their_own_code(owner):
    """Otherwise a minute at an unlocked phone is enough to change its PIN."""
    assert can(owner, "pin.see_code", owner) is False


def test_the_bell_never_shows_a_code(owner, login_as):
    """Its list is my own messages, so it would show me my own code."""
    client = login_as(owner)
    client.post(f"/org/people/{owner.id}/reset-pin/")
    assert _message(client.get("/notifications/")) is None
    assert 'id="notif-dot"' not in client.get("/org/people/").content.decode()


@pytest.mark.parametrize("still_there", [True, False])
def test_no_code_for_someone_who_is_also_in_another_organisation(
    org_b, owner, staff, login_as, still_there
):
    """A phone number is one account everywhere, so this code would open the
    other organisation too."""
    MembershipFactory(organisation=org_b, role="owner", user=staff.user, is_active=still_there)
    client = login_as(owner)
    page = client.post(f"/org/people/{staff.id}/reset-pin/", follow=True)
    assert _message(page) is None
    assert "can only go by SMS" in page.content.decode()
    assert client.get(f"/org/people/{staff.id}/code/").status_code == 403


def test_no_code_for_someone_who_runs_the_whole_install(owner, staff):
    staff.user.is_staff = True
    staff.user.save()
    assert can(owner, "pin.see_code", staff) is False


def test_the_page_checks_who_is_asking(org_a, owner, login_as):
    manager = MembershipFactory(organisation=org_a, role="manager")
    client = login_as(manager)
    page = client.post(f"/org/people/{owner.id}/reset-pin/", follow=True)
    assert _message(page) is None
    assert client.get(f"/org/people/{owner.id}/code/").status_code == 403


# --- a second organisation ---
#
# Someone who joined with a code on screen may have a PIN that the person who
# read the code knows. That PIN must not open the next organisation they join.


def _invite(client, membership):
    return client.post(
        "/org/people/invite/", {**INVITE, "phone": membership.user.phone_e164}, follow=True
    )


def _set_pin(client, phone, message, pin="2580"):
    client.logout()
    code = re.search(r"\d{6}", message).group()
    client.post("/pin/setup/", {"identifier": phone, "code": code, "pin": pin, "pin_confirm": pin})
    client.logout()


def test_a_pin_set_with_a_code_on_screen_never_opens_a_second_organisation(
    client, org_a, org_b, owner, login_as, request
):
    """The whole trick: invite a stranger's number, set their PIN with the code
    on my own screen, then wait for another organisation to add them."""
    crook = MembershipFactory(organisation=org_b, role="owner")
    message = _message(login_as(crook).post("/org/people/invite/", INVITE, follow=True))
    _set_pin(client, INVITE["phone"], message)
    stranger = Membership.unscoped.get(organisation=org_b, user__name=INVITE["name"])
    assert stranger.user.check_password("2580")

    request.getfixturevalue("sms_connected")
    _invite(login_as(owner), stranger)
    assert Membership.unscoped.filter(organisation=org_a, user=stranger.user).exists()
    stranger.user.refresh_from_db()
    assert not stranger.user.check_password("2580")


def test_someone_from_another_organisation_cant_be_added_while_sms_is_off(
    org_a, org_b, owner, login_as
):
    there = MembershipFactory(organisation=org_b)
    page = _invite(login_as(owner), there)
    assert "can&#x27;t be added until SMS is connected" in page.content.decode()
    assert not Membership.unscoped.filter(organisation=org_a, user=there.user).exists()


def test_with_sms_they_first_choose_a_new_pin_with_a_code_only_their_phone_gets(
    org_a, org_b, owner, login_as, sms_connected
):
    there = MembershipFactory(organisation=org_b)
    assert there.user.check_password("1234")
    _invite(login_as(owner), there)
    there.user.refresh_from_db()
    assert there.user.must_set_pin
    assert not there.user.check_password("1234")
    assert Membership.unscoped.filter(organisation=org_a, user=there.user).exists()


def test_someone_who_joined_by_sms_keeps_their_pin(client, org_b, owner, login_as, sms_connected):
    there = MembershipFactory(organisation=org_b, user__must_set_pin=True)
    boss = login_as(MembershipFactory(organisation=org_b, role="owner"))
    boss.post(f"/org/people/{there.id}/reset-pin/")
    _set_pin(client, there.user.phone_e164, console.outbox[-1].body)

    _invite(login_as(owner), there)
    there.user.refresh_from_db()
    assert there.user.check_password("2580")


def test_inviting_a_colleague_again_doesnt_touch_their_pin(owner, staff, login_as, sms_connected):
    page = _invite(login_as(owner), staff)
    assert "already a member" in page.content.decode()
    staff.user.refresh_from_db()
    assert staff.user.check_password("1234")


def test_showing_a_code_is_logged_and_never_cached(owner, staff, login_as):
    client = login_as(owner)
    client.post(f"/org/people/{staff.id}/reset-pin/")
    assert "no-store" in client.get(f"/org/people/{staff.id}/code/")["Cache-Control"]
    event = AuditEvent.unscoped.get(action="pin.code_shown")
    assert (event.actor, event.target_id) == (owner, staff.id)
