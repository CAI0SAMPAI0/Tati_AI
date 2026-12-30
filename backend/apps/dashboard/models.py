import uuid
from django.db import models


class RagMaterialSource(models.TextChoices):
    CEFR = "CEFR", "CEFR Curriculum & Activity"
    GOOGLE_DRIVE = "GOOGLE_DRIVE", "Google Drive"
    NOTION = "NOTION", "Notion Workspace"
    LOCAL_UPLOAD = "LOCAL_UPLOAD", "Upload Local"


class RagMaterial(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255)
    source = models.CharField(
        max_length=50,
        choices=RagMaterialSource.choices,
        default=RagMaterialSource.LOCAL_UPLOAD,
        db_index=True,
    )
    source_identifier = models.CharField(
        max_length=512,
        blank=True,
        null=True,
        db_index=True,
    )
    file_url = models.CharField(max_length=1000, blank=True, null=True)
    file_size = models.BigIntegerField(default=0)
    chunk_count = models.IntegerField(default=0)
    metadata_info = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "rag_materials"
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.source}] {self.title}"


class RagChunk(models.Model):
    """
    Chunks vetorizados persistidos no banco de dados (com suporte nativo a pgvector vector(384)
    no PostgreSQL 18 e fallback JSON em SQLite/testes). Permite indexar acervos grandes
    (ex.: 20 GB no Google Drive) sem estourar a RAM dos workers, preservando a página exata do PDF.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    material = models.ForeignKey(
        RagMaterial,
        on_delete=models.CASCADE,
        related_name="chunks",
    )
    title = models.CharField(max_length=255)
    source = models.CharField(max_length=512, db_index=True)
    doc_type = models.CharField(max_length=32, default="pdf")
    page = models.IntegerField(null=True, blank=True, db_index=True)
    chunk_index = models.IntegerField(default=0)
    text = models.TextField()
    metadata = models.JSONField(default=dict, blank=True)
    embedding_json = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "rag_chunks"
        ordering = ["material", "page", "chunk_index"]
        indexes = [
            models.Index(fields=["material", "page"]),
            models.Index(fields=["material", "chunk_index"]),
        ]

    def __str__(self):
        page_label = f" p.{self.page}" if self.page else ""
        return f"{self.title}{page_label} (#{self.chunk_index})"


class RagDriveConfig(models.Model):
    """
    Configuração persistente da pasta do Google Drive conectada ao RAG
    (URL/ID da pasta raiz, subpastas selecionadas e resumo da última sincronização).
    """

    id = models.CharField(primary_key=True, max_length=64, default="default")
    folder_id = models.CharField(
        max_length=255,
        default="11V1PBdnTc51UC2giYb8kUwKuzgpodlMY",
    )
    folder_url = models.CharField(
        max_length=1000,
        blank=True,
        default="https://drive.google.com/drive/folders/11V1PBdnTc51UC2giYb8kUwKuzgpodlMY?usp=sharing",
    )
    selected_folder_ids = models.JSONField(default=list, blank=True)
    cached_subfolders = models.JSONField(default=list, blank=True)
    last_synced_at = models.DateTimeField(null=True, blank=True)
    last_sync_summary = models.JSONField(default=dict, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "rag_drive_config"

    def __str__(self):
        return f"DriveConfig({self.folder_id})"


class AgentApprovalItemType(models.TextChoices):
    LEARNING_TRAIL = "learning_trail", "Learning Trail (Rascunho)"
    STUDENT_GOALS = "student_goals", "Objetivos & Metas do Aluno"
    FLASHCARD_DECK = "flashcard_deck", "Flashcard Deck (Rascunho)"
    SIMULATION = "simulation", "Simulação de Conversação (Rascunho)"
    EXAM = "exam", "Exam / Avaliação Trimestral"
    STUDENT_MESSAGE = "student_message", "Mensagem / E-mail para Aluno"
    FEEDBACK_REPLY = "feedback_reply", "Resposta de Feedback"
    POST_CLASS_BUNDLE = "post_class_bundle", "Pacote Pós-aula (30s)"
    CEFR_REVIEW = "cefr_review", "Revisão CEFR Materials"


class AgentApprovalStatus(models.TextChoices):
    PENDING = "pending", "Aguardando Aprovação"
    APPROVED = "approved", "Aprovado e Aplicado"
    REJECTED = "rejected", "Descartado"
    FAILED = "failed", "Erro ao Aplicar"


class AgentApprovalItem(models.Model):
    """
    Inbox central de aprovações do Taty's Agent ("Inbox da Tati").
    Tudo que o agente cria ou propõe em segundo plano (trilhas, objetivos, pacotes pós-aula,
    flashcards, simulações, e-mails/mensagens e revisões) passa por aqui para revisão,
    edição opcional e aprovação com 1 clique da Tatiana.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_profile = models.CharField(max_length=64, default="tatiana", db_index=True)
    item_type = models.CharField(
        max_length=40,
        choices=AgentApprovalItemType.choices,
        default=AgentApprovalItemType.LEARNING_TRAIL,
        db_index=True,
    )
    status = models.CharField(
        max_length=24,
        choices=AgentApprovalStatus.choices,
        default=AgentApprovalStatus.PENDING,
        db_index=True,
    )
    student_username = models.CharField(
        max_length=150, blank=True, default="", db_index=True
    )
    title = models.CharField(max_length=255)
    summary = models.TextField(blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    result_info = models.JSONField(default=dict, blank=True)
    dashboard_url = models.CharField(max_length=500, blank=True, default="")
    created_by_source = models.CharField(
        max_length=64, blank=True, default="agent_chat"
    )
    reviewed_by = models.CharField(max_length=150, blank=True, default="")
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "agent_approval_items"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["owner_profile", "status", "-created_at"]),
            models.Index(fields=["student_username", "status"]),
        ]

    def __str__(self):
        return f"[{self.status}] {self.item_type}: {self.title}"


class ActivityTargetType(models.TextChoices):
    FLASHCARD_MODULE = "flashcard_module", "Flashcard Deck (Módulo)"
    CEFR_FLASHCARD_DECK = "cefr_flashcard_deck", "Flashcard Deck (CEFR)"
    SIMULATION = "simulation", "Simulação"
    CEFR_SIMULATION = "cefr_simulation", "Simulação (CEFR)"


class ActivityStudentTarget(models.Model):
    """
    Permite restringir flashcards ou simulações específicas (ex.: 'Grammar Review: Caio's Common Errors')
    exclusivamente para um ou mais alunos selecionados (lista vazia = visível a todos do nível).
    Mantido em tabela gerenciada para conviver de forma limpa com tabelas legadas `managed = False`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    activity_type = models.CharField(
        max_length=40,
        choices=ActivityTargetType.choices,
        db_index=True,
    )
    activity_id = models.CharField(max_length=160, db_index=True)
    target_students = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "activity_student_targets"
        constraints = [
            models.UniqueConstraint(
                fields=["activity_type", "activity_id"],
                name="uniq_activity_student_target",
            )
        ]

    def __str__(self):
        return f"{self.activity_type}:{self.activity_id} -> {self.target_students}"


class ClonedVoiceProfile(models.Model):
    """
    Perfil de voz clonada (ex.: 'teacher_taty' / 'Teacher Taty') integrado ao VoiceStudio / OmniVoice.
    Em produção nasce inativo (`is_active=False`) até a Tatiana gravar sua amostra e ativar o accent.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    accent_id = models.CharField(max_length=64, unique=True, default="teacher_taty")
    display_name = models.CharField(max_length=120, default="Teacher Taty")
    provider = models.CharField(max_length=40, default="omnivoice")
    remote_profile_id = models.CharField(max_length=180, blank=True, default="")
    reference_audio_path = models.CharField(max_length=500, blank=True, default="")
    reference_transcript = models.TextField(blank=True, default="")
    model_name = models.CharField(max_length=120, blank=True, default="omnivoice")
    language = models.CharField(max_length=32, blank=True, default="Auto")
    speech_speed = models.FloatField(default=0.92)
    is_active = models.BooleanField(default=False, db_index=True)
    recorded_by = models.CharField(max_length=150, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "cloned_voice_profiles"

    def __str__(self):
        return f"{self.display_name} ({self.accent_id}, active={self.is_active})"


class WhatsAppAllowedGroup(models.Model):
    """
    Grupos de WhatsApp sincronizados da Evolution API que o Agente tem permissão de enviar mensagens.
    Isolado por `owner_scope` ('teacher' = produção Tatiana | 'programmer' = sandbox dev do Caio).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_scope = models.CharField(max_length=32, default="teacher", db_index=True)
    group_jid = models.CharField(max_length=180, db_index=True)
    group_name = models.CharField(max_length=255)
    alias = models.CharField(max_length=160, blank=True, default="")
    participants_count = models.IntegerField(default=0)
    is_allowed = models.BooleanField(default=False, db_index=True)
    notes = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "whatsapp_allowed_groups"
        ordering = ["-is_allowed", "group_name"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner_scope", "group_jid"],
                name="uniq_whatsapp_allowed_group_scope_jid",
            )
        ]

    def __str__(self):
        return f"[{self.owner_scope}] {self.alias or self.group_name} (allowed={self.is_allowed})"


class WhatsAppMessageTemplate(models.Model):
    """
    Formatos/modelos configuráveis de mensagens de WhatsApp por tipo de notificação
    (ex.: atividade/jogo, mensalidade, aviso de aula, incentivo, personalizado).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_scope = models.CharField(max_length=32, default="teacher", db_index=True)
    slug = models.CharField(max_length=80, db_index=True)
    title = models.CharField(max_length=180)
    category = models.CharField(max_length=40, default="custom")
    body_template = models.TextField(default="")
    attach_activity_card = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "whatsapp_message_templates"
        ordering = ["category", "title"]
        constraints = [
            models.UniqueConstraint(
                fields=["owner_scope", "slug"],
                name="uniq_whatsapp_template_scope_slug",
            )
        ]

    def __str__(self):
        return f"[{self.owner_scope}] {self.title} ({self.category})"


class WhatsAppMonthlySchedule(models.Model):
    """
    Agendamentos mensais automáticos de envio no WhatsApp (ex.: cobrança/aviso mensal todo dia 5),
    com suporte a regra de fim de semana -> próximo dia útil (segunda-feira).
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner_scope = models.CharField(max_length=32, default="teacher", db_index=True)
    name = models.CharField(max_length=180)
    template = models.ForeignKey(
        WhatsAppMessageTemplate,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="monthly_schedules",
    )
    custom_message = models.TextField(blank=True, default="")
    target_type = models.CharField(
        max_length=32, default="group"
    )  # group | student | all_active_students
    target_group_jid = models.CharField(max_length=180, blank=True, default="")
    target_group_name = models.CharField(max_length=255, blank=True, default="")
    target_student_username = models.CharField(max_length=150, blank=True, default="")
    recurrence_type = models.CharField(
        max_length=16, default="monthly", db_index=True
    )  # monthly | once
    scheduled_date = models.DateField(null=True, blank=True)
    day_of_month = models.PositiveSmallIntegerField(default=5)
    send_time = models.CharField(
        max_length=5, default="09:00"
    )  # HH:MM (America/Sao_Paulo)
    move_weekend_to_next_business_day = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True, db_index=True)
    last_run_month = models.CharField(max_length=7, blank=True, default="")  # YYYY-MM
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_run_status = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "whatsapp_monthly_schedules"
        ordering = ["day_of_month", "send_time", "name"]

    def __str__(self):
        return f"[{self.owner_scope}] {self.name} (dia {self.day_of_month} às {self.send_time})"
