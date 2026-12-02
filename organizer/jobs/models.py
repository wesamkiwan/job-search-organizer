"""Job postings (the job ads you find) and the tags you put on them."""

from typing import Any

from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db import models
from django.db.models import F, Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone

from organizer.companies.models import Company
from organizer.core.fields import HttpsURLField
from organizer.core.models import Currency, CustomDataModel, TimeStampedModel, Tone
from organizer.sources.models import Source

from .dedup import canonicalize_url, identify_posting, is_url_derived


class Tag(TimeStampedModel):
    """A label such as "remote", "dream job" or "Python". Used on postings (and later on
    applications)."""

    name = models.CharField(max_length=50)
    color = models.CharField(max_length=10, choices=Tone.choices, default=Tone.NEUTRAL)

    class Meta:
        ordering = ("name",)
        constraints = (
            models.UniqueConstraint(
                Lower("name"),
                name="tag_name_unique_ignoring_case",
                violation_error_message="A tag with this name already exists.",
            ),
        )

    def __str__(self) -> str:
        return self.name


# --- Choices for JobPosting --------------------------------------------------------------


class RemoteType(models.TextChoices):
    ON_SITE = "on_site", "On-site"
    HYBRID = "hybrid", "Hybrid"
    REMOTE = "remote", "Remote"


class EmploymentType(models.TextChoices):
    FULL_TIME = "full_time", "Full-time"
    PART_TIME = "part_time", "Part-time"
    MINI_JOB = "mini_job", "Mini-job"
    INTERNSHIP = "internship", "Internship"
    WORKING_STUDENT = "working_student", "Working student (Werkstudent)"
    FREELANCE = "freelance", "Freelance"
    APPRENTICESHIP = "apprenticeship", "Apprenticeship (Ausbildung)"


class ContractType(models.TextChoices):
    PERMANENT = "permanent", "Permanent (unbefristet)"
    FIXED_TERM = "fixed_term", "Fixed-term (befristet)"


class Seniority(models.TextChoices):
    JUNIOR = "junior", "Junior"
    MID = "mid", "Mid-level"
    SENIOR = "senior", "Senior"
    LEAD = "lead", "Lead"
    EXECUTIVE = "executive", "Executive"


class SalaryPeriod(models.TextChoices):
    YEAR = "year", "per year"
    MONTH = "month", "per month"
    HOUR = "hour", "per hour"


class PostingLanguage(models.TextChoices):
    GERMAN = "de", "German"
    ENGLISH = "en", "English"
    OTHER = "other", "Other"


class TriageStatus(models.TextChoices):
    """What you decided about a posting you found."""

    NEW = "new", "New"  # found, not looked at yet
    SAVED = "saved", "Saved"  # interesting, maybe apply
    IGNORED = "ignored", "Ignored"  # not for me
    APPLIED = "applied", "Applied"  # an application exists


# TextChoices members ARE strings (TriageStatus.NEW == "new"), so plain str keys work
# for the value stored in the field.
TRIAGE_TONES: dict[str, str] = {
    TriageStatus.NEW: Tone.INFO,
    TriageStatus.SAVED: Tone.ACCENT,
    TriageStatus.IGNORED: Tone.NEUTRAL,
    TriageStatus.APPLIED: Tone.SUCCESS,
}


# --- JobPosting --------------------------------------------------------------------------


class JobPosting(TimeStampedModel, CustomDataModel):
    """A job ad. It exists on its own, before (or without) an application.

    canonical_url, external_id and fingerprint are filled in by save() from the link,
    company, title and city; they let the app spot the same ad twice (jobs/dedup.py,
    selectors.find_duplicates, docs/adr/0008).
    """

    # Fields that save() computes, and the fields they are computed from.
    IDENTITY_FIELDS = ("canonical_url", "external_id", "fingerprint")
    IDENTITY_SOURCES = frozenset(
        {"url", "title", "company", "company_name_raw", "city", "remote_type"}
    )

    title = models.CharField(max_length=200)
    # The company may not be in your list yet (or is hidden behind an agency), so the
    # name as written in the ad is kept separately until you link it.
    company = models.ForeignKey(
        Company, on_delete=models.SET_NULL, null=True, blank=True, related_name="postings"
    )
    company_name_raw = models.CharField(
        "company name (as in the ad)",
        max_length=200,
        blank=True,
        help_text="Used when the company isn't in your list (yet).",
    )
    url = HttpsURLField("link to the ad", max_length=2000, blank=True)
    # The link without tracking parameters (CharField: it is computed, not typed in).
    canonical_url = models.CharField(max_length=2000, blank=True, editable=False)
    # PROTECT: a source that postings point to can't be deleted (that would lose the
    # information where those postings came from). Disable it instead.
    source = models.ForeignKey(Source, on_delete=models.PROTECT, related_name="postings")
    # The job's id at the site, e.g. "linkedin:4012345678". Unique per source (see Meta).
    external_id = models.CharField(max_length=200, blank=True, editable=False)

    # Location
    location_text = models.CharField(
        "location", max_length=200, blank=True, help_text="As written in the ad."
    )
    city = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=10, blank=True)
    country = models.CharField(max_length=2, default="DE", help_text="Two-letter code, e.g. DE.")
    remote_type = models.CharField(max_length=10, choices=RemoteType.choices, blank=True)
    distance_km = models.PositiveIntegerField("distance (km)", null=True, blank=True)

    # The job
    employment_type = models.CharField(max_length=20, choices=EmploymentType.choices, blank=True)
    contract_type = models.CharField(max_length=20, choices=ContractType.choices, blank=True)
    seniority = models.CharField(max_length=20, choices=Seniority.choices, blank=True)
    posting_language = models.CharField(
        "language of the ad", max_length=5, choices=PostingLanguage.choices, blank=True
    )

    # Salary, stored exactly as stated in the ad (whole euros; no cents needed).
    salary_min = models.PositiveIntegerField(null=True, blank=True)
    salary_max = models.PositiveIntegerField(null=True, blank=True)
    salary_currency = models.CharField(max_length=3, choices=Currency.choices, default=Currency.EUR)
    salary_period = models.CharField(
        max_length=10, choices=SalaryPeriod.choices, default=SalaryPeriod.YEAR
    )

    description_text = models.TextField("description", blank=True)
    # The description as the site formatted it (filled by the URL import, Phase 5 C).
    # Only ever shown after cleaning: HTML from another site may contain scripts.
    description_html = models.TextField("description (HTML)", blank=True, editable=False)
    # Everything an import read from the site, unchanged, so the posting can be read
    # again when the import code improves.
    raw_data = models.JSONField("imported data", default=dict, blank=True, editable=False)
    # SHA-256 of normalised company|title|city: "probably the same job".
    fingerprint = models.CharField(max_length=64, blank=True, editable=False)

    # Dates. date_posted / valid_through come from the ad; found_at is when YOU found it.
    date_posted = models.DateField(null=True, blank=True)
    valid_through = models.DateField("apply until", null=True, blank=True)
    # default=timezone.now: the function (no parentheses!), called for each new posting.
    found_at = models.DateTimeField(default=timezone.now)

    triage_status = models.CharField(
        max_length=10, choices=TriageStatus.choices, default=TriageStatus.NEW
    )
    # ManyToMany: a posting has many tags, a tag is on many postings. Django creates a
    # hidden third table (jobs_jobposting_tags) with pairs of (posting_id, tag_id).
    tags = models.ManyToManyField(Tag, blank=True, related_name="postings")

    class Meta:
        ordering = ("-found_at",)  # "-" = descending: newest first
        indexes = (
            # The inbox will ask "all NEW postings, newest first" all the time. An index is
            # like a book's index: the database jumps to the rows instead of reading all.
            models.Index(fields=("triage_status", "-found_at"), name="posting_status_found_idx"),
            # Looking up duplicates asks "who else has this link / fingerprint?".
            models.Index(fields=("canonical_url",), name="posting_canonical_url_idx"),
            models.Index(fields=("fingerprint",), name="posting_fingerprint_idx"),
        )
        constraints = (
            # The database refuses a salary range like "70,000 to 50,000".
            models.CheckConstraint(
                condition=Q(salary_min__isnull=True)
                | Q(salary_max__isnull=True)
                | Q(salary_min__lte=F("salary_max")),
                name="posting_salary_min_lte_max",
                violation_error_message="The minimum salary can't be higher than the maximum.",
            ),
            # The same job id from the same source only once. condition= makes it a
            # "partial" unique index: rows without an id ("") are not checked at all,
            # otherwise there could be only one posting without an id per source.
            models.UniqueConstraint(
                fields=("source", "external_id"),
                condition=~Q(external_id=""),
                name="posting_source_external_id_unique",
                violation_error_message="This job (same id, same source) is already saved.",
            ),
        )

    def __str__(self) -> str:
        return self.title

    def clean(self) -> None:
        # clean() = extra validation across several fields. Forms and the admin call it
        # (through full_clean()) before saving. Errors are collected in a dict: the key
        # is the field the message belongs to, NON_FIELD_ERRORS means "the whole form".
        super().clean()
        errors: dict[str, str] = {}
        if self.valid_through and self.date_posted and self.valid_through < self.date_posted:
            errors["valid_through"] = "Can't be before the posting date."
        if same_job := self._same_job_id():
            # Not on the "url" field: a form may hide that field, and Django refuses an
            # error for a field the form doesn't have.
            errors[NON_FIELD_ERRORS] = (
                f"This job is already saved: “{same_job.title}” (the link has the same "
                f"job id, from the same source)."
            )
        if errors:
            raise ValidationError(errors)

    def _same_job_id(self) -> "JobPosting | None":
        """Another posting with the job id this one will get on save(), from the same source.

        The database refuses that row anyway (the unique constraint), but only with an
        IntegrityError (an error page). Forms don't check it themselves either: they skip
        constraints on fields they don't show, and external_id is never shown.
        """
        external_id = self._new_external_id()
        if not (external_id and self.source_id):
            return None
        # exclude(pk=None) on a new posting excludes nothing.
        others = JobPosting.objects.filter(source_id=self.source_id, external_id=external_id)
        return others.exclude(pk=self.pk).first()

    def save(self, *args: Any, **kwargs: Any) -> None:
        """Recompute the duplicate signals, then save as usual.

        save(update_fields=[...]) writes only the named columns. When one of them feeds
        the signals (e.g. "url"), the signals are recomputed and written too; when none
        does (e.g. only "triage_status"), nothing is recomputed.
        """
        update_fields = kwargs.get("update_fields")
        if update_fields is None:
            self.refresh_identity()
        elif self.IDENTITY_SOURCES.intersection(update_fields):
            self.refresh_identity()
            kwargs["update_fields"] = {*update_fields, *self.IDENTITY_FIELDS}
        super().save(*args, **kwargs)

    def refresh_identity(self) -> None:
        """Set canonical_url, external_id and fingerprint from the current values."""
        identity = identify_posting(
            url=self.url,
            company=self.company_display,
            title=self.title,
            city=self.city,
            remote=self.remote_type == RemoteType.REMOTE,
        )
        self.canonical_url = identity.canonical_url
        self.fingerprint = identity.fingerprint
        self.external_id = self._new_external_id()

    def _new_external_id(self) -> str:
        """The id read from the link; else the current id, unless it came from an old link.

        An id from elsewhere (e.g. an API adapter later) is kept when the link has none.
        """
        if from_link := canonicalize_url(self.url).external_id:
            return from_link
        return "" if is_url_derived(self.external_id) else self.external_id

    @property
    def company_display(self) -> str:
        """The linked company's name, else the name from the ad.

        Uses self.company, so lists must load it with select_related("company").
        """
        if self.company_id:
            return self.company.name  # type: ignore[union-attr]
        return self.company_name_raw

    @property
    def salary_display(self) -> str:
        """The salary range as text: "55,000-70,000 EUR per year", "from 55,000 EUR ...", ""."""
        low, high = self.salary_min, self.salary_max
        if low and high:
            amount = f"{low:,}-{high:,}" if low != high else f"{low:,}"  # :, = thousands
        elif low:
            amount = f"from {low:,}"
        elif high:
            amount = f"up to {high:,}"
        else:
            return ""
        return f"{amount} {self.salary_currency} {self.get_salary_period_display()}"

    @property
    def triage_tone(self) -> str:
        """The badge colour for the triage status (a tone of <c-badge>)."""
        return TRIAGE_TONES[self.triage_status]

    def get_absolute_url(self) -> str:
        return reverse("jobs:detail", args=[self.pk])
