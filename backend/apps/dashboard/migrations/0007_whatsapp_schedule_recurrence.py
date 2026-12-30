from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0006_whatsapp_agent_models"),
    ]

    operations = [
        migrations.AddField(
            model_name="whatsappmonthlyschedule",
            name="recurrence_type",
            field=models.CharField(db_index=True, default="monthly", max_length=16),
        ),
        migrations.AddField(
            model_name="whatsappmonthlyschedule",
            name="scheduled_date",
            field=models.DateField(blank=True, null=True),
        ),
    ]
