"""Forms for the application pages."""

from typing import Any, ClassVar

from django import forms
from django.db.models import F

from organizer.core.forms import DateInput, DateTimeInput, now_for_input
from organizer.core.models import UserSettings
from organizer.customfields.entities import Entity
from organizer.customfields.forms import CustomFieldsFormMixin
from organizer.customfields.services import hidden_builtin_fields
from organizer.jobs.models import RemoteType

from .custom_filters import custom_filters
from .models import (
    FINAL_CATEGORIES,
    Application,
    ApplicationEvent,
    EventKind,
    PipelineStage,
    Priority,
    RejectionReason,
    StageCategory,
    Task,
)
from .selectors import DEFAULT_SORT, ApplicationFilters, Status, application_cities


class ApplicationFilterForm(forms.Form):
    """The filter bar above the application list.

    It reads the URL's query string (?q=...&stage=...), not a POST: filters are part of
    the address, so a filtered list can be bookmarked, shared and reloaded. A Form
    validates the values for us: an unknown stage id or status in a hand-edited URL is
    simply ignored instead of causing an error.
    """

    q = forms.CharField(label="Search", required=False, max_length=100)
    stage = forms.ModelChoiceField(
        queryset=PipelineStage.objects.all(), required=False, empty_label="All stages"
    )
    status = forms.ChoiceField(choices=Status.CHOICES, required=False)
    priority = forms.ChoiceField(choices=(("", "Any priority"), *Priority.choices), required=False)
    city = forms.ChoiceField(label="Location", required=False)  # choices: see __init__
    remote_type = forms.ChoiceField(
        label="Work mode", choices=(("", "Any work mode"), *RemoteType.choices), required=False
    )
    sort = forms.CharField(required=False)

    # Filters that belong to a built-in field: hidden with the field (Settings → Fields).
    BUILTIN_FILTERS: ClassVar[dict[str, tuple[str, str]]] = {
        "priority": (Entity.APPLICATION, "priority"),
        "city": (Entity.POSTING, "city"),
        "remote_type": (Entity.POSTING, "remote_type"),
    }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # The cities come from the database, so they are read each time the form is made
        # (a class-level choices list would be frozen at server start).
        cities = [(city, city) for city in application_cities()]
        self.fields["city"].choices = [("", "Any location"), *cities]  # type: ignore[attr-defined]
        for name, (entity, field_name) in self.BUILTIN_FILTERS.items():
            if field_name in hidden_builtin_fields(entity):
                del self.fields[name]
        # "More filters": one or two form fields per filterable custom field.
        self.custom_filters = custom_filters()
        for custom_filter in self.custom_filters:
            self.fields.update(custom_filter.form_fields())

    def custom_fields(self) -> list[forms.BoundField]:
        """The bound form fields of the custom filters, for the "More filters" panel."""
        names = [name for f in self.custom_filters for name in f.form_fields()]
        return [self[name] for name in names]

    def active_custom_filters(self) -> int:
        """How many custom filters have a value (shown on the "More filters" button)."""
        return sum(1 for field in self.custom_fields() if field.value() not in (None, ""))

    def filters(self) -> ApplicationFilters:
        """The valid values as ApplicationFilters; invalid or missing ones use defaults."""
        self.is_valid()  # runs validation; cleaned_data then holds only VALID fields
        data = self.cleaned_data
        return ApplicationFilters(
            search=data.get("q") or "",
            stage=data.get("stage"),
            status=data.get("status") or Status.OPEN,
            priority=data.get("priority") or "",
            city=data.get("city") or "",
            remote_type=data.get("remote_type") or "",
            sort=data.get("sort") or DEFAULT_SORT,
            custom_filters=tuple(self.custom_filters),
            custom_values=data,
        )


class SaveViewForm(forms.Form):
    """The "Save view" dialog. query is the list's current query string (a hidden field);
    saved_views.snapshot() keeps only the known filters, columns and sort from it."""

    name = forms.CharField(max_length=100)
    make_default = forms.BooleanField(label="Open this view when I go to the list", required=False)
    query = forms.CharField(required=False, widget=forms.HiddenInput)


# --- Create / edit -----------------------------------------------------------------------


class ApplicationForm(CustomFieldsFormMixin, forms.ModelForm):
    """The application part of the "Add application" and "Edit" pages.

    The stage can be chosen only when ADDING. Afterwards it changes through the stage
    form on the detail page (services.change_stage), never by editing.
    The mixin adds custom fields and applies the built-in field settings.
    """

    custom_entity = Entity.APPLICATION
    custom_fields_before = "tags"

    wide_fields = ("tags", "notes")

    class Meta:
        model = Application
        fields = (
            "stage",
            "applied_on",
            "channel",
            "priority",
            "interest",
            "follow_up_on",
            "referred_by",
            "salary_expectation",
            "salary_expectation_currency",
            "earliest_start_date",
            "notice_period",
            "tags",
            "notes",
        )
        labels: ClassVar[dict[str, str]] = {"stage": "Starting stage", "interest": "Interest (1-5)"}
        help_texts: ClassVar[dict[str, str]] = {
            "applied_on": "Leave empty for today (not needed while only saved)."
        }
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "applied_on": DateInput(),
            "follow_up_on": DateInput(),
            "earliest_start_date": DateInput(),
            "tags": forms.CheckboxSelectMultiple(),
            "notes": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            del self.fields["stage"]
        else:
            self.fields["stage"].initial = PipelineStage.objects.filter(
                category=StageCategory.APPLIED, is_default_for_category=True
            ).first()
            if "salary_expectation_currency" in self.fields:
                currency = self.fields["salary_expectation_currency"]
                currency.initial = UserSettings.load().default_currency


# --- Actions on the detail page ------------------------------------------------------------


class StageChangeForm(forms.Form):
    stage = forms.ModelChoiceField(queryset=PipelineStage.objects.none(), label="New stage")
    occurred_at = forms.DateTimeField(label="When", widget=DateTimeInput(), initial=now_for_input)
    note = forms.CharField(label="Note", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args: Any, application: Application, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Every stage except the current one.
        stages = PipelineStage.objects.exclude(pk=application.stage_id)
        self.fields["stage"].queryset = stages  # type: ignore[attr-defined]


class CloseForm(forms.Form):
    stage = forms.ModelChoiceField(
        queryset=PipelineStage.objects.filter(category__in=FINAL_CATEGORIES),
        label="Outcome",
        help_text="Rejected, ghosted, withdrawn or accepted.",
    )
    reason = forms.ChoiceField(
        label="Rejection reason",
        choices=(("", "—"), *RejectionReason.choices),
        required=False,
        help_text="Only for rejections.",
    )
    details = forms.CharField(
        label="Details", required=False, widget=forms.Textarea(attrs={"rows": 2})
    )
    occurred_at = forms.DateTimeField(label="When", widget=DateTimeInput(), initial=now_for_input)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["stage"].initial = PipelineStage.objects.filter(
            category=StageCategory.LOST, is_default_for_category=True
        ).first()


class EventForm(forms.ModelForm):
    """Add a note, call, email, ... to the timeline."""

    class Meta:
        model = ApplicationEvent
        fields = ("kind", "summary", "occurred_at", "details")
        labels: ClassVar[dict[str, str]] = {"kind": "Type", "occurred_at": "When"}
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "occurred_at": DateTimeInput(),
            "details": forms.Textarea(attrs={"rows": 3}),
            "summary": forms.TextInput(attrs={"placeholder": "e.g. Call with the recruiter"}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Stage changes are made with the stage form, so they are not offered here.
        kinds = [(value, label) for value, label in EventKind.choices if value != "stage_change"]
        self.fields["kind"].choices = kinds  # type: ignore[attr-defined]
        self.fields["kind"].initial = EventKind.NOTE
        self.fields["summary"].required = True
        self.fields["occurred_at"].initial = now_for_input


class ApplicationChoiceField(forms.ModelChoiceField):
    """A select of applications that shows "Job title · Company"."""

    def label_from_instance(self, obj: Application) -> str:
        company = obj.posting.company_display
        return f"{obj.posting.title} · {company}" if company else obj.posting.title


class TaskForm(forms.ModelForm):
    """Add or edit a task. The pages that add one only show some of the fields."""

    application = ApplicationChoiceField(
        # Open applications first, then by job title.
        queryset=Application.objects.select_related("posting__company").order_by(
            F("closed_at").asc(nulls_first=True), "posting__title"
        ),
        required=False,
        empty_label="None",
    )
    wide_fields = ("title", "notes")

    class Meta:
        model = Task
        fields = ("title", "due_on", "application", "notes")
        labels: ClassVar[dict[str, str]] = {"title": "Task", "due_on": "Due on"}
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "title": forms.TextInput(attrs={"placeholder": "e.g. Send thank-you email"}),
            "due_on": DateInput(),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }
