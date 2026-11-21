from django.db import migrations


PERFORMANCE_INDEXES = [
    (
        "messages",
        "CREATE INDEX IF NOT EXISTS idx_messages_role_created "
        "ON messages (role, created_at DESC)",
    ),
    (
        "messages",
        "CREATE INDEX IF NOT EXISTS idx_messages_user_only_created "
        "ON messages (username, created_at DESC) WHERE role = 'user'",
    ),
    (
        "activity_submissions",
        "CREATE INDEX IF NOT EXISTS idx_activity_submissions_user_created_desc "
        "ON activity_submissions (username, created_at DESC)",
    ),
    (
        "activity_submissions",
        "CREATE INDEX IF NOT EXISTS idx_activity_submissions_status_created "
        "ON activity_submissions (status, created_at DESC)",
    ),
    (
        "user_vocabulary",
        "CREATE INDEX IF NOT EXISTS idx_user_vocabulary_user_created "
        "ON user_vocabulary (username, created_at DESC)",
    ),
    (
        "user_flashcard_progress",
        "CREATE INDEX IF NOT EXISTS idx_user_flashcard_progress_user_reviewed "
        "ON user_flashcard_progress (user_id, reviewed_at DESC)",
    ),
    (
        "pronunciation_history",
        "CREATE INDEX IF NOT EXISTS idx_pronunciation_history_user_created "
        "ON pronunciation_history (username, created_at DESC)",
    ),
]


def create_performance_indexes(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return

    with schema_editor.connection.cursor() as cursor:
        for table_name, sql in PERFORMANCE_INDEXES:
            cursor.execute("SELECT to_regclass(%s)", [f"public.{table_name}"])
            exists = cursor.fetchone()
            if exists and exists[0]:
                cursor.execute(sql)


class Migration(migrations.Migration):

    dependencies = [
        ("activities", "0006_restore_flashcard_topics_and_set_all_draft"),
    ]

    operations = [
        migrations.RunPython(
            create_performance_indexes,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
