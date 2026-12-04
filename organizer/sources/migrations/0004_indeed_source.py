# Data migration: Indeed as a source, so jobs saved from it aren't "Company website".

from django.db import migrations

NAME = "Indeed"


def create_source(apps, schema_editor):
    Source = apps.get_model("sources", "Source")
    # get_or_create: a database that already has a source with this name keeps it.
    Source.objects.get_or_create(
        name=NAME, defaults={"kind": "manual", "website": "https://www.indeed.com"}
    )


class Migration(migrations.Migration):

    dependencies = [
        ("sources", "0003_company_website_source"),
    ]

    operations = [
        # The way back does nothing: postings may point to the source by then.
        migrations.RunPython(create_source, migrations.RunPython.noop),
    ]
