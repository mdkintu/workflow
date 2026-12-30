"""/calendar/... (docs/04-design.md §4.1)."""

from django.urls import path

from tasks import calendar_views as views

app_name = "calendar"

urlpatterns = [
    path("", views.page, name="page"),
    path("on/", views.turn_on, name="on"),
    path("off/", views.turn_off, name="off"),
]
