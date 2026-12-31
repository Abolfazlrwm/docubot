import django.contrib.postgres.indexes
import django.contrib.postgres.search
from django.db import migrations, models


class Migration(migrations.Migration):
    # PostgreSQL 16 cannot change a generated column in place. Adding it again
    # rewrites the chunks table and rebuilds every index on it.

    dependencies = [
        ("documents", "0007_chunk_page"),
    ]

    operations = [
        migrations.RemoveIndex(model_name="chunk", name="chunk_search_gin"),
        migrations.RemoveField(model_name="chunk", name="search"),
        migrations.AddField(
            model_name="chunk",
            name="search",
            field=models.GeneratedField(
                db_persist=True,
                expression=django.contrib.postgres.search.SearchVector(
                    models.Func(
                        models.F("content"),
                        models.Value(
                            "\u200c\u064a\u0649\u06d2\u0643\u0629\u06c0\u06c1"
                            "\u0622\u0623\u0625\u0624\u0660\u0661\u0662\u0663"
                            "\u0664\u0665\u0666\u0667\u0668\u0669\u06f0\u06f1"
                            "\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9"
                            "\u0640\u064b\u064c\u064d\u064e\u064f\u0650\u0651"
                            "\u0652\u0653\u0654"
                        ),
                        models.Value(
                            " \u06cc\u06cc\u06cc\u06a9\u0647\u0647\u0647"
                            "\u0627\u0627\u0627\u06480123"
                            "45678901"
                            "23456789"
                        ),
                        function="translate",
                        output_field=models.TextField(),
                    ),
                    config="simple",
                ),
                output_field=django.contrib.postgres.search.SearchVectorField(),
            ),
        ),
        migrations.AddIndex(
            model_name="chunk",
            index=django.contrib.postgres.indexes.GinIndex(
                fields=["search"], name="chunk_search_gin"
            ),
        ),
    ]
