from django.urls import path

from . import views

app_name = "jobs"
urlpatterns = [
    path("postings/new/", views.posting_create, name="create"),
    path("postings/<int:pk>/", views.posting_detail, name="detail"),
    path("postings/<int:pk>/edit/", views.posting_edit, name="edit"),
]
