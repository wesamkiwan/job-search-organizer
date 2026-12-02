"""manage.py refresh_posting_identity: recompute the duplicate signals of every posting.

save() keeps canonical_url, external_id and fingerprint up to date. Run this after the
rules in organizer/jobs/dedup.py changed (a new site rule, a new legal form, ...), so
existing postings are compared with the new rules too.

    uv run python manage.py refresh_posting_identity
"""

from typing import Any

from django.core.management.base import BaseCommand

from organizer.jobs.models import JobPosting


class Command(BaseCommand):
    help = "Recompute canonical link, job id and fingerprint of all job postings."

    def handle(self, *args: Any, **options: Any) -> None:
        updated = conflicts = 0
        # Oldest first: when two postings would get the same job id from the same
        # source, the older one keeps it (like migration 0003 does).
        postings = JobPosting.objects.select_related("company").order_by("found_at", "pk")
        for posting in postings:
            before = [getattr(posting, name) for name in JobPosting.IDENTITY_FIELDS]
            posting.refresh_identity()
            if posting.external_id and posting.external_id != before[1]:
                taken = JobPosting.objects.filter(
                    source_id=posting.source_id, external_id=posting.external_id
                ).exclude(pk=posting.pk)
                if taken.exists():
                    posting.external_id = ""  # still found by its canonical link
                    conflicts += 1
            after = [getattr(posting, name) for name in JobPosting.IDENTITY_FIELDS]
            if after != before:
                # update() writes just these columns: updated_at stays, because the
                # posting itself didn't change, only how it is compared.
                JobPosting.objects.filter(pk=posting.pk).update(
                    **dict(zip(JobPosting.IDENTITY_FIELDS, after, strict=True))
                )
                updated += 1

        self.stdout.write(self.style.SUCCESS(f"Updated {updated} posting(s)."))
        if conflicts:
            self.stdout.write(
                self.style.WARNING(
                    f"{conflicts} posting(s) left without a job id: an older posting from "
                    "the same source already has it (see the admin's possible duplicates)."
                )
            )
