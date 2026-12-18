from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0004_activitystudenttarget_clonedvoiceprofile"),
    ]

    operations = [
        migrations.AddField(
            model_name="clonedvoiceprofile",
            name="speech_speed",
            field=models.FloatField(default=0.92),
        ),
    ]
