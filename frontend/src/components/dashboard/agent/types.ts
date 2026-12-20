export interface TrailAgentRefinement {
  id: string;
  scenario: string;
  issue: string;
  correction: string;
  active: boolean;
  created_at?: string;
}

export type FloatingWidgetMode = 'both' | 'dashboard_only' | 'widget_only' | 'disabled';

export interface CefrAutonomousReviewRun {
  trigger: string;
  timestamp: string;
  flashcards_checked: number;
  flashcards_fixed: number;
  flashcards_skipped_manual: number;
  flashcard_images_queued: number;
  simulations_checked: number;
  simulations_fixed: number;
  simulations_skipped_manual: number;
  details?: string[];
}

export interface CefrAutonomousReviewStatus {
  ok: boolean;
  enabled: boolean;
  schedule_label: string;
  protected_manual_edits_count: number;
  reviewed_items_count: number;
  last_run_at: string | null;
  recent_runs: CefrAutonomousReviewRun[];
}

export interface RagDriveConfigSummary {
  folder_id?: string | null;
  folder_url?: string | null;
  selected_folder_ids?: string[];
  subfolders?: Array<{ id: string; name: string }>;
  last_synced_at?: string | null;
  last_sync_summary?: Record<string, any>;
  job?: {
    running?: boolean;
    status?: string;
    processed_files?: number;
    total_files?: number;
  } | null;
}

export interface GoogleCalendarConfigSummary {
  enabled: boolean;
  calendar_name: string;
  pre_class_briefing_minutes: number;
  ical_url_configured: boolean;
  ical_url_masked: string;
  last_tested_at?: string | null;
  last_upcoming_count?: number;
}

export interface HeyGenConfigSummary {
  enabled: boolean;
  avatar_id: string;
  voice_id: string;
  api_key_configured: boolean;
  api_key_masked: string;
  last_tested_at?: string | null;
  last_test_status?: string | null;
}

export interface UpcomingCalendarClass {
  uid: string;
  summary: string;
  description?: string;
  location?: string;
  start: string;
  end: string;
  start_label: string;
  minutes_until: number;
  matched_student?: {
    username: string;
    name: string;
    level: string;
  } | null;
}

export interface ConnectionManualSection {
  id: string;
  title: string;
  status_hint: string;
  why: string;
  steps: string[];
  security_note: string;
}

export interface AgentApprovalItem {
  id: string;
  owner_profile: string;
  item_type: string;
  item_type_label: string;
  status: 'pending' | 'approved' | 'rejected' | 'failed';
  status_label: string;
  student_username: string;
  title: string;
  summary: string;
  payload: Record<string, any>;
  result_info: Record<string, any>;
  dashboard_url: string;
  created_by_source: string;
  reviewed_by: string;
  reviewed_at: string | null;
  created_at: string | null;
  updated_at: string | null;
}

export interface StructuredStudentGoals {
  macro_objective: string;
  target_date: string;
  weekly_sessions_target: number;
  weekly_minutes_target: number;
  focus_skills: string[];
  study_goals: string[];
  custom_prompt: string;
  teacher_notes: string;
  updated_at?: string | null;
  updated_by?: string;
}

export interface TrailAgentConfig {
  agent_name: string;
  brand_name: string;
  objective: string;
  audience?: string;
  cefr_levels: string[];
  floating_widget_mode: FloatingWidgetMode;
  proactive_cefr_review_enabled: boolean;
  tone_style: string;
  celebrate_progress: boolean;
  pt_fallback_when_stuck: boolean;
  capabilities: {
    orchestrate_cefr_materials: boolean;
    prepare_exams_for_review: boolean;
    suggest_learning_trails: boolean;
    answer_exercise_doubts: boolean;
    monitor_engagement_and_nudges: boolean;
    generate_monthly_report: boolean;
  };
  guardrails: {
    never_change_level_autonomously: boolean;
    never_discuss_pricing_or_payments: boolean;
    require_teacher_review_for_exams: boolean;
    preserve_manual_trails_and_edits: boolean;
    require_teacher_review_for_new_content: boolean;
  };
  knowledge_sources: {
    app_exercises: boolean;
    teacher_tati: boolean;
    pronunciation: boolean;
    news: boolean;
    games: boolean;
    cefr_reference: boolean;
    notion: boolean;
    rag_materials: boolean;
    google_drive: boolean;
  };
  trail_rules: {
    evaluation_cadence: 'weekly' | 'biweekly' | 'monthly' | 'quarterly';
    inactivity_days_threshold: number;
    monthly_report_day: number;
    custom_rules: string;
  };
  refinements: TrailAgentRefinement[];
}

export interface NotionPageItem {
  id: string;
  title: string;
  page_id: string;
  url: string;
  resource_type: 'page' | 'database';
  category: string;
  cefr_level: string;
  notes: string;
  enabled: boolean;
}

export interface DiscoveredNotionItem {
  page_id: string;
  title: string;
  url: string;
  resource_type: 'page' | 'database';
  is_wiki?: boolean;
  parent_id?: string;
  parent_title?: string;
  is_subpage?: boolean;
  root_ancestor_id?: string;
  root_ancestor_title?: string;
  subpage_count?: number;
  subpages_preview?: string[];
  suggested_category?: string;
  last_edited_time?: string;
}

export interface SetupTutorialVideo {
  title: string;
  description: string;
  video_url: string;
  embed_url: string;
  player_type: 'video' | 'iframe';
  provider: string;
  source_type?: string;
  enabled?: boolean;
  updated_at?: string | null;
  updated_by?: string;
}

export interface HermesProviderDef {
  id: string;
  label: string;
  env_var: string;
  default_base_url: string;
  key_placeholder: string;
  description: string;
  recommended?: boolean;
  models: string[];
}

export interface HermesMcpServerItem {
  id: string;
  name: string;
  transport: 'http' | 'sse' | 'stdio';
  url: string;
  command: string;
  args: string[];
  args_text?: string;
  headers?: Record<string, string>;
  headers_json?: string;
  env?: Record<string, string>;
  env_json?: string;
  target_agents: Array<'hermes' | 'teacher_tati'>;
  notes: string;
  enabled: boolean;
}

export interface HermesCustomSkillItem {
  id: string;
  name: string;
  description: string;
  content: string;
  target_agents: Array<'hermes' | 'teacher_tati'>;
  enabled: boolean;
}

export interface HermesPluginItem {
  id: string;
  name: string;
  plugin_type: 'http_tool' | 'webhook' | 'prompt_extension' | 'hermes_package';
  description: string;
  endpoint_url: string;
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  headers?: Record<string, string>;
  headers_json?: string;
  package_ref: string;
  instructions: string;
  target_agents: Array<'hermes' | 'teacher_tati'>;
  enabled: boolean;
}

export interface HermesChatAction {
  ok: boolean;
  action?: string;
  title?: string;
  status_label?: string;
  card_count?: number;
  dashboard_url?: string;
  dashboard_label?: string;
  url?: string;
}

export interface HermesChatTurn {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  status?: string;
  actions?: HermesChatAction[];
  created_at?: string;
}

export interface HermesSlashCommand {
  command: string;
  usage: string;
  description: string;
  category?: string;
}

export interface HermesSessionItem {
  id: string;
  title?: string;
  preview?: string;
  source?: string;
  platform?: string;
  model?: string;
  message_count?: number;
  started_at?: number | string | null;
  last_active?: number | string | null;
}

export interface SandboxScenario {
  id: string;
  title: string;
  description: string;
  prompt: string;
}

export interface AgentApiDocs {
  ok: boolean;
  profile: string;
  api_key_configured: boolean;
  rest_base_url: string;
  mcp_url: string;
  tools_count: number;
  auth_headers: Record<string, string>;
  endpoints: Array<{ method: string; path: string; summary: string }>;
}

export interface PromptItem {
  name: string;
  filename: string;
  title: string;
  category: string;
  description: string;
  content: string;
  default_content: string;
  required_variables: string[];
  current_variables: string[];
  is_customized: boolean;
  updated_at?: string | null;
  prompts_dir?: string;
}

export interface MonthlyReportData {
  ok: boolean;
  month: string;
  levels_filter: string[];
  inactivity_threshold_days: number;
  generated_at: string;
  summary: {
    total_students: number;
    active_students_month: number;
    total_activities_month: number;
    average_score_month: number | null;
    monthly_evaluations_count: number;
    advanced_count: number;
    stuck_count: number;
    inactive_count: number;
    level_review_candidates_count: number;
  };
  advanced: Array<{
    username: string;
    name: string;
    level: string;
    activities_month: number;
    avg_score: number | null;
    trail_progress_pct: number;
    ready_for_level_review: boolean;
    highlight: string;
  }>;
  stuck: Array<{
    username: string;
    name: string;
    level: string;
    activities_month: number;
    avg_score: number | null;
    next_trail_step?: string | null;
    stuck_areas: Array<{ area: string; avg_score: number | null; attempts: number }>;
    stuck_summary: string;
  }>;
  inactive: Array<{
    username: string;
    name: string;
    level: string;
    days_inactive: number;
    never_studied?: boolean;
    notifications_enabled?: boolean;
    last_activity_at?: string | null;
    next_trail_step?: string | null;
  }>;
  markdown_summary: string;
}

export function createDefaultTrailAgent(): TrailAgentConfig {
  return {
    agent_name: "Taty's Agent",
    brand_name: "Taty's English Class",
    objective:
      "Atuar 24h como copiloto pedagógico e operacional da Taty's English Class: orquestrar e aprimorar proativamente os flashcards e simulações gerados por IA em CEFR Materials (preservando sempre edições manuais), preparar questões de avaliação no módulo Exams para verificação e liberação da Taty, oferecer sugestões em tempo real para as Learning Trails gerenciadas manualmente por ela, acompanhar o engajamento de todos os alunos respeitando as preferências de notificação (e-mail e app) e consolidar o relatório mensal de evolução.",
    audience: '',
    cefr_levels: ['A1', 'A2', 'B1', 'B2', 'C1', 'C2'],
    floating_widget_mode: 'both',
    proactive_cefr_review_enabled: true,
    tone_style:
      "Bem friendly, leve, próximo e proativo, a cara da Taty's English Class. Com a Taty, fala em português claro, direto e organizado; com os alunos, adapta o inglês ao nível CEFR de cada um, comemora avanços e explica em português quando travarem.",
    celebrate_progress: true,
    pt_fallback_when_stuck: true,
    capabilities: {
      orchestrate_cefr_materials: true,
      prepare_exams_for_review: true,
      suggest_learning_trails: true,
      answer_exercise_doubts: true,
      monitor_engagement_and_nudges: true,
      generate_monthly_report: true,
    },
    guardrails: {
      never_change_level_autonomously: true,
      never_discuss_pricing_or_payments: true,
      require_teacher_review_for_exams: true,
      preserve_manual_trails_and_edits: true,
      require_teacher_review_for_new_content: true,
    },
    knowledge_sources: {
      app_exercises: true,
      teacher_tati: true,
      pronunciation: true,
      news: true,
      games: true,
      cefr_reference: true,
      notion: true,
      rag_materials: true,
      google_drive: true,
    },
    trail_rules: {
      evaluation_cadence: 'monthly',
      inactivity_days_threshold: 5,
      monthly_report_day: 1,
      custom_rules:
        '1. CEFR Materials 24h: revisar e melhorar proativamente flashcards e simulações gerados por IA, nunca sobrescrevendo edições manuais da Taty ou do programador.\n' +
        '2. Exams: preparar e sugerir questões de avaliação, mas toda prova aguarda obrigatoriamente a verificação e liberação manual da Taty.\n' +
        '3. Learning Trails: a Taty edita as trilhas manualmente; oferecer sugestões em tempo real de atividades do app sem sobrescrever trilhas sem pedido explícito.\n' +
        '4. Engajamento: incentivos automáticos seguem por e-mail e notificação no app, sempre respeitando alunos que desativaram notificações.\n' +
        '5. Limites invioláveis: nunca mudar o nível CEFR do aluno sozinho e nunca falar de valores ou pagamentos.',
    },
    refinements: [],
  };
}
