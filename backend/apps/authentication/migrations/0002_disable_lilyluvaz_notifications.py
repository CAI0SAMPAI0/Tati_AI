from django.db import migrations

EMAIL_CATEGORY_KEYS = (
    "streaks",
    "weekly_reports",
    "inactivity_nudges",
    "new_activities",
    "achievements",
    "feedback_replies",
    "learning_trails",
)


def disable_lilyluvaz_notifications(apps, schema_editor):
    User = apps.get_model("authentication", "User")
    PushSubscription = apps.get_model("notifications", "PushSubscription")

    targets = list(User.objects.filter(username__iexact="lilyluvaz"))
    for user in targets:
        prof = dict(user.profile) if isinstance(user.profile, dict) else {}
        prof["notifications_disabled"] = True
        prof["allow_email_notifications"] = False
        prof["allow_whatsapp_notifications"] = False
        prof["daily_reminder"] = False
        prof["streak_alerts"] = False
        prof["email_notification_categories"] = {
            key: False for key in EMAIL_CATEGORY_KEYS
        }
        custom_prefs = dict(prof.get("notification_preferences") or {})
        custom_prefs["email_enabled"] = False
        custom_prefs["streaks"] = {"email": False, "push": False}
        custom_prefs["challenges"] = {"email": False, "push": False}
        custom_prefs["cefr"] = {"email": False, "push": False}
        prof["notification_preferences"] = custom_prefs
        user.profile = prof
        user.save(update_fields=["profile"])

    PushSubscription.objects.filter(username__iexact="lilyluvaz").update(
        is_active=False
    )


class Migration(migrations.Migration):
    dependencies = [
        ("authentication", "0001_initial"),
        ("notifications", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            disable_lilyluvaz_notifications, migrations.RunPython.noop
        ),
    ]
