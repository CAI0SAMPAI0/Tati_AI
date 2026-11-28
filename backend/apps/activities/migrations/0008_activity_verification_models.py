import uuid
from django.db import migrations, models


def add_scraped_extra_data_column(apps, schema_editor):
    conn = schema_editor.connection
    with conn.cursor() as cursor:
        if conn.vendor == "postgresql":
            cursor.execute("SELECT to_regclass('public.scraped_activity_contents')")
            row = cursor.fetchone()
            if row and row[0]:
                cursor.execute(
                    "ALTER TABLE scraped_activity_contents "
                    "ADD COLUMN IF NOT EXISTS extra_data JSONB DEFAULT '{}'::jsonb"
                )
        elif conn.vendor == "sqlite":
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='scraped_activity_contents'"
            )
            if cursor.fetchone():
                cols = {c[1] for c in cursor.execute("PRAGMA table_info(scraped_activity_contents)").fetchall()}
                if "extra_data" not in cols:
                    cursor.execute("ALTER TABLE scraped_activity_contents ADD COLUMN extra_data TEXT DEFAULT '{}'")


class Migration(migrations.Migration):

    dependencies = [
        ("activities", "0007_add_performance_indexes"),
    ]

    operations = [
        migrations.CreateModel(
            name="ActivityAttempt",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("username", models.CharField(db_index=True, max_length=150)),
                ("activity_key", models.CharField(db_index=True, max_length=1000)),
                ("activity_type", models.CharField(default="exercise", max_length=50)),
                ("title", models.CharField(blank=True, default="", max_length=500)),
                ("level", models.CharField(blank=True, default="A1", max_length=20)),
                ("source_domain", models.CharField(blank=True, default="", max_length=120)),
                ("verification_method", models.CharField(default="screenshot_ai", max_length=50)),
                ("status", models.CharField(db_index=True, default="started", max_length=40)),
                ("started_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("metadata", models.JSONField(blank=True, default=dict)),
            ],
            options={
                "db_table": "activity_attempts",
                "ordering": ["-started_at"],
            },
        ),
        migrations.CreateModel(
            name="ActivityVerificationProof",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("attempt_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("submission_id", models.UUIDField(blank=True, db_index=True, null=True)),
                ("username", models.CharField(db_index=True, max_length=150)),
                ("activity_key", models.CharField(db_index=True, max_length=1000)),
                ("activity_title", models.CharField(blank=True, default="", max_length=500)),
                ("activity_type", models.CharField(default="exercise", max_length=50)),
                ("source_domain", models.CharField(blank=True, default="", max_length=120)),
                ("image_url", models.CharField(blank=True, default="", max_length=1000)),
                ("image_sha256", models.CharField(blank=True, db_index=True, default="", max_length=64)),
                ("image_dhash", models.CharField(blank=True, default="", max_length=32)),
                ("ai_verdict", models.CharField(default="needs_review", max_length=40)),
                ("ai_confidence", models.IntegerField(default=0)),
                ("ai_extracted_score", models.IntegerField(blank=True, null=True)),
                ("ai_reason", models.TextField(blank=True, default="")),
                ("ai_raw_response", models.JSONField(blank=True, default=dict)),
                ("review_status", models.CharField(db_index=True, default="pending_review", max_length=40)),
                ("reviewed_by", models.CharField(blank=True, default="", max_length=150)),
                ("teacher_note", models.TextField(blank=True, default="")),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "db_table": "activity_verification_proofs",
                "ordering": ["-created_at"],
            },
        ),
        migrations.RunPython(add_scraped_extra_data_column, migrations.RunPython.noop),
    ]
