"""First organisation, location and Owner on a new server. Asks for everything,
and never shows or stores the PIN in plain text. From the project folder:

    docker compose exec web python manage.py shell -c "$(cat deploy/create_owner.py)"
"""

from getpass import getpass

from django.db import transaction
from django.utils.text import slugify

from accounts.models import User
from accounts.phone import normalise
from organisations.models import Location, Membership, MembershipRole, Organisation
from organisations.tenancy import tenant_context

org_name = input("Business name: ").strip()
location_name = input("First location (e.g. Main building): ").strip()
name = input("Your name: ").strip()
phone = normalise(input("Your phone number: "))
pin = getpass("Choose a 6-digit PIN (hidden): ")
if not (org_name and slugify(org_name) and location_name and name):
    raise SystemExit("Nothing saved: every answer is needed.")
if User.objects.filter(phone_e164=phone).exists():
    raise SystemExit("Nothing saved: that phone number already has an account.")
if not (pin.isdigit() and len(pin) == 6) or len(set(pin)) == 1 or pin in "0123456789876543210":
    raise SystemExit("Nothing saved: use 6 digits that aren't all the same or in a row.")
if getpass("Type the PIN again: ") != pin:
    raise SystemExit("Nothing saved: the PINs didn't match.")

with transaction.atomic():
    org = Organisation.objects.create(name=org_name, slug=slugify(org_name))
    user = User(phone_e164=phone, name=name, must_set_pin=False)
    user.set_password(pin)
    user.save()
    with tenant_context(org):
        Location.objects.create(name=location_name)
        Membership.objects.create(user=user, role=MembershipRole.OWNER)
print(f"Done. Log in with {phone} and your PIN.")
