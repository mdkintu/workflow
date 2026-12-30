"""My calendar (F1.8, ADR-26): the page where a member turns their calendar
link on, and the file that calendar apps read."""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from tasks import calendar_link
from tasks.models import CalendarLink


@login_required
def page(request: HttpRequest) -> HttpResponse:
    link = CalendarLink.objects.filter(membership=request.membership).first()
    return render(
        request, "tasks/calendar.html", {"address": calendar_link.address(link) if link else None}
    )


@login_required
@require_POST
def turn_on(request: HttpRequest) -> HttpResponse:
    calendar_link.turn_on(request.membership)
    return redirect("calendar:page")


@login_required
@require_POST
def turn_off(request: HttpRequest) -> HttpResponse:
    calendar_link.turn_off(request.membership)
    return redirect("calendar:page")


@require_safe
def feed(request: HttpRequest, token: str) -> HttpResponse:
    """Needs no login: calendar apps can't log in, so the secret in the
    address says whose calendar it is."""
    link = calendar_link.find(token)
    if link is None:
        raise Http404
    response = HttpResponse(
        calendar_link.build(link, now=timezone.now()), content_type="text/calendar; charset=utf-8"
    )
    response["Cache-Control"] = "private, no-store"
    return response
