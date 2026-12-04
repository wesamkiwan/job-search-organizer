"""URLs for tasks. They live in the applications app but get their own URL namespace
("tasks:..."), so /tasks/ highlights its own sidebar item."""

from django.urls import path

from . import task_views

app_name = "tasks"
urlpatterns = [
    path("", task_views.task_list, name="list"),
    path("new/", task_views.task_create, name="create"),
    path("<int:pk>/edit/", task_views.task_edit, name="edit"),
    path("<int:pk>/done/", task_views.task_done, name="done"),
    path("<int:pk>/delete/", task_views.task_delete, name="delete"),
    path("follow-up/<int:application_pk>/done/", task_views.follow_up_done, name="follow_up_done"),
]
