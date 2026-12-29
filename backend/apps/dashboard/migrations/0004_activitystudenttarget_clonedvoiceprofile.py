import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0003_agentapprovalitem"),
    ]

    operations = [
        migrations.CreateModel(
            name="ActivityStudentTarget",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "activity_type",
                    models.CharField(
                        choices=[
                            ("flashcard_module", "Flashcard Deck (Módulo)"),
                            ("cefr_flashcard_deck", "Flashcard Deck (CEFR)"),
                            ("simulation", "Simulação"),
                            ("cefr_simulation", "Simulação (CEFR)"),
                        ],
                        db_index=True,
                        max_length=40,
                    ),
                ),
                ("activity_id", models.CharField(db_index=True, max_length=160)),
                ("target_students", models.JSONField(blank=True, default=list)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "activity_student_targets",
            },
        ),
        migrations.AddConstraint(
            model_name="activitystudenttarget",
            constraint=models.UniqueConstraint(
                fields=("activity_type", "activity_id"),
                name="uniq_activity_student_target",
            ),
        ),
        migrations.CreateModel(
            name="ClonedVoiceProfile",
            fields=[
                (
                    "id",
                    models.UUIDField(
                        default=uuid.uuid4,
                        editable=False,
                        primary_key=True,
                        serialize=False,
                    ),
                ),
                (
                    "accent_id",
                    models.CharField(
                        default="teacher_taty", max_length=64, unique=True
                    ),
                ),
                (
                    "display_name",
                    models.CharField(default="Teacher Taty", max_length=120),
                ),
                ("provider", models.CharField(default="omnivoice", max_length=40)),
                (
                    "remote_profile_id",
                    models.CharField(blank=True, default="", max_length=180),
                ),
                (
                    "reference_audio_path",
                    models.CharField(blank=True, default="", max_length=500),
                ),
                ("reference_transcript", models.TextField(blank=True, default="")),
                (
                    "model_name",
                    models.CharField(blank=True, default="omnivoice", max_length=120),
                ),
                (
                    "language",
                    models.CharField(blank=True, default="Auto", max_length=32),
                ),
                ("is_active", models.BooleanField(db_index=True, default=False)),
                (
                    "recorded_by",
                    models.CharField(blank=True, default="", max_length=150),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "cloned_voice_profiles",
            },
        ),
    ]
