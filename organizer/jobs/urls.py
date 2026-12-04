from django.urls import path

from . import views

app_name = "jobs"
urlpatterns = [
    path("inbox/", views.inbox, name="inbox"),
    path("postings/new/", views.posting_create, name="create"),
    path("postings/import/", views.posting_import, name="import"),
    path("postings/capture/", views.posting_capture, name="capture"),
    path("postings/<int:pk>/", views.posting_detail, name="detail"),
    path("postings/<int:pk>/edit/", views.posting_edit, name="edit"),
    path("postings/<int:pk>/preview/", views.posting_preview, name="preview"),
    path("postings/<int:pk>/triage/", views.posting_triage, name="triage"),
]
