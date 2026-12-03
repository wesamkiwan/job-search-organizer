# Data migration: the source for postings imported from a company's own careers page
# (any site that isn't in your list of sources). Used by the URL import (Phase 5 C).

from django.db import migrations

NAME = "Company website"


def create_source(apps, schema_editor):
    Source = apps.get_model("sources", "Source")
    # get_or_create: a database that already has a source with this name keeps it.
    Source.objects.get_or_create(name=NAME, defaults={"kind": "url_import"})


class Migration(migrations.Migration):

    dependencies = [
        ("sources", "0002_default_sources"),
    ]

    operations = [
        # The way back does nothing: postings may point to the source by then, and
        # deleting it would need deleting them too. An extra source row does no harm.
        migrations.RunPython(create_source, migrations.RunPython.noop),
    ]
