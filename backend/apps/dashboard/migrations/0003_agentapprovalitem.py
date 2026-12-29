import uuid
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0002_ragdriveconfig_ragchunk"),
    ]

    operations = [
        migrations.CreateModel(
            name="AgentApprovalItem",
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
                    "owner_profile",
                    models.CharField(db_index=True, default="tatiana", max_length=64),
                ),
                (
                    "item_type",
                    models.CharField(
                        choices=[
                            ("learning_trail", "Learning Trail (Rascunho)"),
                            ("student_goals", "Objetivos & Metas do Aluno"),
                            ("flashcard_deck", "Flashcard Deck (Rascunho)"),
                            ("simulation", "Simulação de Conversação (Rascunho)"),
                            ("exam", "Exam / Avaliação Trimestral"),
                            ("student_message", "Mensagem / E-mail para Aluno"),
                            ("feedback_reply", "Resposta de Feedback"),
                            ("post_class_bundle", "Pacote Pós-aula (30s)"),
                            ("cefr_review", "Revisão CEFR Materials"),
                        ],
                        db_index=True,
                        default="learning_trail",
                        max_length=40,
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Aguardando Aprovação"),
                            ("approved", "Aprovado e Aplicado"),
                            ("rejected", "Descartado"),
                            ("failed", "Erro ao Aplicar"),
                        ],
                        db_index=True,
                        default="pending",
                        max_length=24,
                    ),
                ),
                (
                    "student_username",
                    models.CharField(
                        blank=True, db_index=True, default="", max_length=150
                    ),
                ),
                ("title", models.CharField(max_length=255)),
                ("summary", models.TextField(blank=True, default="")),
                ("payload", models.JSONField(blank=True, default=dict)),
                ("result_info", models.JSONField(blank=True, default=dict)),
                (
                    "dashboard_url",
                    models.CharField(blank=True, default="", max_length=500),
                ),
                (
                    "created_by_source",
                    models.CharField(blank=True, default="agent_chat", max_length=64),
                ),
                (
                    "reviewed_by",
                    models.CharField(blank=True, default="", max_length=150),
                ),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("created_at", models.DateTimeField(auto_now_add=True, db_index=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "agent_approval_items",
                "ordering": ["-created_at"],
                "indexes": [
                    models.Index(
                        fields=["owner_profile", "status", "-created_at"],
                        name="agent_appro_owner_p_a12f1d_idx",
                    ),
                    models.Index(
                        fields=["student_username", "status"],
                        name="agent_appro_student_42a84c_idx",
                    ),
                ],
            },
        ),
    ]
