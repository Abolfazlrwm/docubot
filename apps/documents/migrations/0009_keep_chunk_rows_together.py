from django.db import migrations


class Migration(migrations.Migration):
    # By default PostgreSQL moves most embeddings to a side table, and an exact search
    # spends most of its time fetching them back. Rows of up to one page now stay whole.
    # Existing rows change when their document is processed again.

    dependencies = [
        ("documents", "0008_fold_persian_spelling"),
    ]

    operations = [
        migrations.RunSQL(
            "ALTER TABLE documents_chunk SET (toast_tuple_target = 8160)",
            "ALTER TABLE documents_chunk RESET (toast_tuple_target)",
        ),
    ]
