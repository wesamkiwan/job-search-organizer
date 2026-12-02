"""Forms for job postings."""

from typing import Any, ClassVar

from django import forms

from organizer.companies.models import Company
from organizer.companies.services import find_or_create_company
from organizer.core.models import UserSettings
from organizer.customfields.entities import Entity
from organizer.customfields.forms import CustomFieldsFormMixin
from organizer.sources.models import Source

from .models import JobPosting, TriageStatus
from .selectors import INBOX_STATUSES


class PostingForm(CustomFieldsFormMixin, forms.ModelForm):
    """A job posting: the "Add posting" / "Edit posting" pages, and the job part of the
    "Add application" and "Edit application" pages.

    company_name is not a model field: you type a name, and save() links the existing
    company with that name or creates it (find_or_create_company).
    The mixin adds the posting's custom fields and applies the built-in field settings,
    so a field may be missing here when you hid it (hence the "in self.fields" checks).
    """

    custom_entity = Entity.POSTING
    builtin_aliases: ClassVar[dict[str, str]] = {"company": "company_name"}
    custom_fields_before = "description_text"

    company_name = forms.CharField(
        label="Company",
        max_length=200,
        required=False,
        help_text="An existing company is linked; a new name adds the company.",
        widget=forms.TextInput(attrs={"list": "company-names"}),
    )
    # Fields that span the whole width of the form (used by the template).
    wide_fields = ("title", "url", "description_text")

    class Meta:
        model = JobPosting
        fields = (
            "title",
            "company_name",
            "source",
            "url",
            "city",
            "remote_type",
            "employment_type",
            "contract_type",
            "seniority",
            "salary_min",
            "salary_max",
            "salary_currency",
            "salary_period",
            "description_text",
        )
        labels: ClassVar[dict[str, str]] = {
            "title": "Job title",
            "salary_min": "Salary from",
            "salary_max": "Salary to",
        }
        widgets: ClassVar[dict[str, forms.Widget]] = {
            "description_text": forms.Textarea(attrs={"rows": 6}),
            "url": forms.URLInput(attrs={"placeholder": "https://"}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        posting: JobPosting = self.instance
        # Only enabled sources are offered (plus the posting's own, even if disabled now).
        sources = Source.objects.filter(is_enabled=True)
        if posting.source_id:
            sources = sources | Source.objects.filter(pk=posting.source_id)
        self.fields["source"].queryset = sources  # type: ignore[attr-defined]
        if posting.pk:
            if "company_name" in self.fields:
                self.fields["company_name"].initial = posting.company_display
        else:
            self.fields["source"].initial = Source.objects.filter(name="Manual").first()
            if "salary_currency" in self.fields:
                self.fields["salary_currency"].initial = UserSettings.load().default_currency

    def save(self, commit: bool = True) -> JobPosting:
        posting: JobPosting = super().save(commit=False)
        if "company_name" in self.cleaned_data:  # not when the company field is hidden
            posting.company = find_or_create_company(self.cleaned_data["company_name"])
            posting.company_name_raw = posting.company.name if posting.company else ""
        # The page shows the imported HTML when there is some. Once you edit the text,
        # your text wins: the old HTML would show the old version.
        if self.description_changed():
            posting.description_html = ""
        if commit:
            posting.save()
            self.save_m2m()
        return posting

    def description_changed(self) -> bool:
        """Did you change the description text (not just its spaces or line breaks)?

        Not simply changed_data: browsers send a <textarea>'s line breaks as "\\r\\n", so
        text that came in with "\\n" would always count as changed.
        """
        name = "description_text"
        if name not in self.fields or name not in self.changed_data:
            return False
        before = self.get_initial_for_field(self.fields[name], name) or ""
        return str(before).split() != str(self.cleaned_data.get(name, "")).split()


class ImportForm(forms.Form):
    """The link to import on "Import from link"."""

    url = forms.URLField(
        label="Link to the job ad",
        max_length=2000,
        assume_scheme="https",  # "stepstone.de/..." becomes "https://stepstone.de/..."
        widget=forms.URLInput(attrs={"placeholder": "https://", "autofocus": True}),
    )


def company_names() -> list[str]:
    """All company names, for the type-ahead suggestions (<datalist>) of company_name."""
    return list(Company.objects.order_by("name").values_list("name", flat=True))


class InboxFilterForm(forms.Form):
    """The inbox's tab, search box and source filter (all from the query string).

    Invalid values (?status=nonsense, ?source=999) are simply ignored: values() falls back
    to the defaults instead of showing an error, as for a broken bookmark.
    """

    status = forms.ChoiceField(
        choices=[(status.value, status.label) for status in INBOX_STATUSES], required=False
    )
    q = forms.CharField(max_length=100, required=False)
    source = forms.ModelChoiceField(
        queryset=Source.objects.all(), required=False, empty_label="All sources"
    )

    def values(self) -> dict[str, Any]:
        """{"status": ..., "search": ..., "source_id": ...} for selectors.inbox_postings()."""
        self.is_valid()  # fills cleaned_data with every field that IS valid
        data = self.cleaned_data
        source = data.get("source")
        return {
            "status": data.get("status") or TriageStatus.NEW,
            "search": data.get("q", ""),
            "source_id": source.pk if source else None,
        }


class TriageForm(forms.Form):
    """One Save / Ignore / Back-to-new click (a POST from the inbox or the detail page).

    query: the inbox's query string (tab, search, source, page), so the inbox can be shown
    again exactly as it was. undo: this click is the "Undo" of the previous one.
    """

    status = forms.ChoiceField(choices=TriageStatus.choices)
    query = forms.CharField(required=False, max_length=500)
    undo = forms.BooleanField(required=False)
