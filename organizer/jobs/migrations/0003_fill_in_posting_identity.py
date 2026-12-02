# Data migration: fills in canonical_url, external_id and fingerprint for the postings
# that existed before these fields (0002 added them empty).
#
# Created with
#   python manage.py makemigrations jobs --empty --name fill_in_posting_identity
#
# It runs BEFORE 0004 adds the unique constraint on (source, external_id), so it must
# make sure that no two postings of one source get the same id: the oldest one keeps it,
# later ones stay without an id (they are still found as duplicates by the same link).

from django.db import migrations

# Plain functions without models are safe to import here. (Importing the MODEL is not:
# see the comment in fill_in.) If these functions improve later, this migration simply
# computes the improved values; `manage.py refresh_posting_identity` recomputes them.
from organizer.jobs.dedup import identify_posting


def fill_in(apps, schema_editor):
    # The historical model: the table as it is at THIS point in the migration history.
    # It has the fields, but none of the model's methods (no company_display, no custom
    # save()), so the company name is worked out here by hand.
    JobPosting = apps.get_model("jobs", "JobPosting")
    taken = set()  # (source_id, external_id) pairs already given out
    postings = JobPosting.objects.select_related("company").order_by("found_at", "pk")
    for posting in postings.iterator(chunk_size=500):  # in batches, not all in memory
        identity = identify_posting(
            url=posting.url,
            company=posting.company.name if posting.company_id else posting.company_name_raw,
            title=posting.title,
            city=posting.city,
            remote=posting.remote_type == "remote",
        )
        external_id = identity.external_id
        if (posting.source_id, external_id) in taken:
            external_id = ""
        elif external_id:
            taken.add((posting.source_id, external_id))
        # update() writes these three columns only; it doesn't touch updated_at.
        JobPosting.objects.filter(pk=posting.pk).update(
            canonical_url=identity.canonical_url,
            external_id=external_id,
            fingerprint=identity.fingerprint,
        )


class Migration(migrations.Migration):

    dependencies = [
        ("jobs", "0002_posting_identity_fields"),
    ]

    operations = [
        # Going back (migrate jobs 0002) needs no clean-up: undoing 0002 drops the columns.
        migrations.RunPython(fill_in, migrations.RunPython.noop),
    ]
