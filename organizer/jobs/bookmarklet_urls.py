"""URL of the bookmarklet's Settings page. It lives in the jobs app but gets its own URL
namespace, so the sidebar highlights "Settings" there, not "Inbox"."""

from django.urls import path

from . import views

app_name = "bookmarklet"
urlpatterns = [
    path("", views.bookmarklet_settings, name="settings"),
]
