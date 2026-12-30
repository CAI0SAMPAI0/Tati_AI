import re

from django.db import migrations

_OLD_EMOJIS = ("💜", "🎯", "🔗", "📚", "✨", "🚀", "😊")
_DEFAULT_SLUGS = (
    "activity_share",
    "monthly_payment",
    "class_notice",
    "student_incentive",
)


def strip_default_template_emojis(apps, schema_editor):
    WhatsAppMessageTemplate = apps.get_model("dashboard", "WhatsAppMessageTemplate")
    for tpl in WhatsAppMessageTemplate.objects.filter(slug__in=_DEFAULT_SLUGS):
        body = tpl.body_template or ""
        cleaned = body
        for em in _OLD_EMOJIS:
            cleaned = cleaned.replace(em, "")
        cleaned = "\n".join(
            re.sub(r"[ \t]{2,}", " ", line).strip() for line in cleaned.splitlines()
        )
        if cleaned != body:
            tpl.body_template = cleaned
            tpl.save(update_fields=["body_template"])


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0007_whatsapp_schedule_recurrence"),
    ]

    operations = [
        migrations.RunPython(
            strip_default_template_emojis,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
