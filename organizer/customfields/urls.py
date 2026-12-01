from django.urls import path

from . import views

app_name = "customfields"
urlpatterns = [
    # ?entity=application|posting|company|contact chooses the tab.
    path("", views.field_overview, name="overview"),
    path("new/", views.field_create, name="create"),
    path("builtin/", views.builtin_save, name="builtin_save"),
    path("<int:pk>/edit/", views.field_edit, name="edit"),
    path("<int:pk>/toggle/", views.field_toggle, name="toggle"),
    path("<int:pk>/move/<str:direction>/", views.field_move, name="move"),
    path("<int:pk>/delete/", views.field_delete, name="delete"),
]
