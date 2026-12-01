"""The "Fields" settings page: custom fields and built-in field settings, per entity."""

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from . import services
from .entities import Entity
from .forms import BuiltinSettingsForm, FieldDefinitionForm
from .models import FieldDefinition
from .values import definitions_for


def _entity_from(request: HttpRequest) -> str:
    """The ?entity= of the URL; the first entity (applications) if missing or unknown."""
    entity = request.GET.get("entity", "")
    return entity if entity in Entity.values else Entity.APPLICATION


def _overview_url(entity: str) -> str:
    return f"{reverse('customfields:overview')}?entity={entity}"


def field_overview(request: HttpRequest) -> HttpResponse:
    entity = _entity_from(request)
    definitions = list(definitions_for(entity, include_inactive=True))
    for definition in definitions:
        # One small COUNT query per field; a settings page has a handful of fields.
        definition.usage = definition.count_usage()  # type: ignore[attr-defined]
    context = {
        "entity": entity,
        "entity_label": Entity(entity).label,
        "entities": Entity.choices,
        "definitions": definitions,
        "builtin_form": BuiltinSettingsForm(entity=entity),
    }
    return render(request, "customfields/field_overview.html", context)


def field_create(request: HttpRequest) -> HttpResponse:
    entity = _entity_from(request)
    definition = FieldDefinition(entity=entity, order=services.next_order(entity))
    form = FieldDefinitionForm(request.POST or None, instance=definition)
    if request.method == "POST" and form.is_valid():
        definition = form.save()
        messages.success(request, f"Field “{definition.label}” added.")
        return redirect(_overview_url(entity))
    context = {
        "form": form,
        "definition": None,
        "entity": entity,
        "entity_label": Entity(entity).label,
    }
    return render(request, "customfields/field_form.html", context)


def field_edit(request: HttpRequest, pk: int) -> HttpResponse:
    definition = get_object_or_404(FieldDefinition, pk=pk)
    form = FieldDefinitionForm(request.POST or None, instance=definition)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Changes saved.")
        return redirect(_overview_url(definition.entity))
    context = {
        "form": form,
        "definition": definition,
        "entity": definition.entity,
        "entity_label": definition.get_entity_display(),
    }
    return render(request, "customfields/field_form.html", context)


@require_POST
def field_toggle(request: HttpRequest, pk: int) -> HttpResponse:
    """Deactivate an active field (keeps its data) or activate an inactive one."""
    definition = get_object_or_404(FieldDefinition, pk=pk)
    definition.is_active = not definition.is_active
    definition.save(update_fields=["is_active", "updated_at"])
    state = "activated" if definition.is_active else "deactivated; its data is kept"
    messages.success(request, f"“{definition.label}” {state}.")
    return redirect(_overview_url(definition.entity))


@require_POST
def field_move(request: HttpRequest, pk: int, direction: str) -> HttpResponse:
    if direction not in ("up", "down"):
        raise Http404
    definition = get_object_or_404(FieldDefinition, pk=pk)
    services.move_field(definition, direction)
    return redirect(_overview_url(definition.entity))


@require_POST
def field_delete(request: HttpRequest, pk: int) -> HttpResponse:
    definition = get_object_or_404(FieldDefinition, pk=pk)
    entity, label = definition.entity, definition.label
    purged = services.delete_field_definition(definition)
    removed = f" and its values in {purged} record{'s' if purged != 1 else ''}" if purged else ""
    messages.success(request, f"Field “{label}”{removed} deleted.")
    return redirect(_overview_url(entity))


@require_POST
def builtin_save(request: HttpRequest) -> HttpResponse:
    entity = _entity_from(request)
    form = BuiltinSettingsForm(request.POST, entity=entity)
    if form.is_valid():
        services.save_builtin_settings(entity, form.changes())
        messages.success(request, "Built-in fields saved.")
    else:
        messages.error(request, "A name can have at most 100 characters.")
    return redirect(_overview_url(entity))
