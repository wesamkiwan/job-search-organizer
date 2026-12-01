from typing import Any

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest

from . import services
from .models import BuiltinFieldSetting, FieldDefinition, SavedView


@admin.register(FieldDefinition)
class FieldDefinitionAdmin(admin.ModelAdmin):
    list_display = ("label", "entity", "key", "field_type", "is_required", "is_active", "order")
    list_editable = ("is_active", "order")
    list_filter = ("entity", "field_type", "is_active")
    search_fields = ("label", "key")

    def get_readonly_fields(
        self, request: HttpRequest, obj: FieldDefinition | None = None
    ) -> tuple[str, ...]:
        # key and type are fixed after creation (the model's clean() also enforces it).
        fixed = ("entity", "key", "field_type") if obj else ()
        return (*fixed, "created_at", "updated_at")

    # Deleting goes through the service, so the stored values are removed too. Both the
    # single delete and the "delete selected" action are covered.
    def delete_model(self, request: HttpRequest, obj: FieldDefinition) -> None:
        purged = services.delete_field_definition(obj)
        self.message_user(request, f"Removed values from {purged} record(s).", messages.INFO)

    def delete_queryset(self, request: HttpRequest, queryset: QuerySet[Any]) -> None:
        purged = sum(services.delete_field_definition(obj) for obj in queryset)
        self.message_user(request, f"Removed values from {purged} record(s).", messages.INFO)


@admin.register(SavedView)
class SavedViewAdmin(admin.ModelAdmin):
    """For looking at or repairing a view; the list page is the normal way to manage them
    (unknown filters or columns in a view are simply ignored there)."""

    list_display = ("name", "entity", "is_default", "updated_at")
    list_filter = ("entity", "is_default")
    readonly_fields = ("created_at", "updated_at")


@admin.register(BuiltinFieldSetting)
class BuiltinFieldSettingAdmin(admin.ModelAdmin):
    list_display = ("field_name", "entity", "label_override", "is_hidden")
    list_filter = ("entity", "is_hidden")
    readonly_fields = ("created_at", "updated_at")
