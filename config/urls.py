"""Root URL configuration: maps URL paths to views."""

from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("accounts/", include("organizer.accounts.urls")),
    path("applications/", include("organizer.applications.urls")),
    path("tasks/", include("organizer.applications.task_urls")),
    path("companies/", include("organizer.companies.urls")),
    path("contacts/", include("organizer.companies.contact_urls")),
    path("documents/", include("organizer.documents.urls")),
    path("settings/fields/", include("organizer.customfields.urls")),
    path("settings/bookmarklet/", include("organizer.jobs.bookmarklet_urls")),
    # At the root: jobs owns /postings/ and /inbox/, analytics owns "/" (the dashboard),
    # core owns /settings/ and /ui/.
    path("", include("organizer.jobs.urls")),
    path("", include("organizer.analytics.urls")),
    path("", include("organizer.core.urls")),
]
