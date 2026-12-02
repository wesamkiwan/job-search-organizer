from django.urls import path

from . import views

app_name = "applications"
urlpatterns = [
    path("", views.application_list_view, name="list"),
    path("board/", views.application_board, name="board"),
    path("export/", views.application_export, name="export"),
    # Saved views of the list (all POST).
    path("views/save/", views.view_save, name="view_save"),
    path("views/<int:pk>/update/", views.view_update, name="view_update"),
    path("views/<int:pk>/default/", views.view_default, name="view_default"),
    path("views/<int:pk>/delete/", views.view_delete, name="view_delete"),
    path("new/", views.application_create, name="create"),
    # "Apply" on an existing posting: /applications/new/for-posting/12/
    path(
        "new/for-posting/<int:posting_pk>/",
        views.application_create_for_posting,
        name="create_for_posting",
    ),
    # <int:pk> captures a number from the URL and passes it to the view as pk=...
    path("<int:pk>/", views.application_detail, name="detail"),
    path("<int:pk>/edit/", views.application_edit, name="edit"),
    path("<int:pk>/stage/", views.application_change_stage, name="change_stage"),
    path("<int:pk>/close/", views.application_close, name="close"),
    path("<int:pk>/events/", views.application_add_event, name="add_event"),
    path("<int:pk>/delete/", views.application_delete, name="delete"),
    path("<int:pk>/move/", views.application_move, name="move"),
]
