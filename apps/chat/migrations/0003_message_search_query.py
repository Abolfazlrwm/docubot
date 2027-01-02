from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("chat", "0002_message_rated_at_message_rating_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="message",
            name="search_query",
            field=models.TextField(blank=True, db_default="", default=""),
        ),
    ]
