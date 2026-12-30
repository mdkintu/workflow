"""Where a person lands after logging in: staff in the offline field app (so
their work gets onto the phone), everyone else on the task list."""

import pytest

from tests.factories import MembershipFactory, UserFactory

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    ("role", "lands_on"),
    [("staff", "/app/"), ("supervisor", "/tasks/"), ("manager", "/tasks/"), ("owner", "/tasks/")],
)
@pytest.mark.parametrize("identifier", ["0772030099", "peter@example.com"])
def test_login_lands_on_the_right_page(client, org_a, role, lands_on, identifier):
    user = UserFactory(phone_e164="+256772030099", email="peter@example.com", pin="4321")
    MembershipFactory(organisation=org_a, user=user, role=role)
    response = client.post("/login/", {"identifier": identifier, "pin": "4321"}, follow=True)
    assert response.status_code == 200
    assert response.redirect_chain[-1][0] == lands_on
