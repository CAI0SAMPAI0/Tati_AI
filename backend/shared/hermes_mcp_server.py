import json
import logging
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2024-11-05"

# Curated JSON-RPC 2.0 MCP tool catalog exposed to Hermes Agent, Instinct / Open-Instinct,
# Claude Desktop, Cursor, or any external MCP-compatible agent client.
TATI_MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "tati_list_activities",
        "description": (
            "List and filter ALL Tati_AI activities across grammar, vocabulary, reading, listening, "
            "worksheets, flashcards, simulations, games, news, podcasts, musics, CEFR references, and RAG materials. "
            "Filter by CEFR level(s), category, topic/keyword, and publish status."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "level": {
                    "type": "string",
                    "description": "CEFR level (A1, A2, B1, B2, C1, C2, or ALL).",
                },
                "levels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Multiple CEFR levels.",
                },
                "category": {
                    "type": "string",
                    "description": "Category (grammar, vocabulary, reading, listening, worksheets, flashcards, simulations, games, news, podcasts, musics, cefr_references, rag_materials, or all).",
                },
                "topic": {
                    "type": "string",
                    "description": "Topic or keyword search filter.",
                },
                "status": {"type": "string", "enum": ["all", "published", "draft"]},
                "limit": {"type": "integer", "default": 60},
            },
        },
    },
    {
        "name": "tati_list_topics_by_level",
        "description": "Group and filter available Tati_AI topics cleanly by CEFR level (A1..C2) and optional category/keyword.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "level": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "category": {"type": "string"},
                "topic": {"type": "string"},
                "limit_per_level": {"type": "integer", "default": 30},
            },
        },
    },
    {
        "name": "tati_analyze_student_performance",
        "description": (
            "Run a deep 360-degree pedagogical performance analysis of a student: weekly study time, "
            "activity scores by category, strongest/weakest areas, real grammar errors, pronunciation accuracy/fluency, "
            "struggling vocabulary, exams, learning trail progress, feedbacks, and memory dossier."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {
                "username": {
                    "type": "string",
                    "description": "Student username or name.",
                },
            },
        },
    },
    {
        "name": "tati_get_platform_overview",
        "description": "Get global Tati_AI class analytics: total/active students, level distribution, difficulties, content counts, top students, and inactive students at risk.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tati_list_students",
        "description": "List students filtered by CEFR level or name/username search.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "level": {"type": "string"},
                "search": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_get_student_context",
        "description": "Fetch a student's memory dossier and recent learning context.",
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {"username": {"type": "string"}},
        },
    },
    {
        "name": "tati_list_flashcard_decks",
        "description": "List Tati_AI flashcard decks (Modules and CEFR groups) filtered by level or search term.",
        "inputSchema": {
            "type": "object",
            "properties": {"level": {"type": "string"}, "search": {"type": "string"}},
        },
    },
    {
        "name": "tati_get_flashcard_deck",
        "description": "Inspect every card, explanation, distractor, and image_prompt of an existing flashcard deck.",
        "inputSchema": {
            "type": "object",
            "properties": {"deck_id": {"type": "string"}, "title": {"type": "string"}},
        },
    },
    {
        "name": "tati_create_flashcard_deck",
        "description": (
            "Create an English flashcard deck (single or multi-level CEFR) with automatic Google Colab GPU SDXL images. "
            "IMPORTANT: When creating a personalized deck for specific student(s) (e.g. 'Grammar Review: Caio's Common Errors'), "
            "ALWAYS pass target_students=['username'] so ONLY those students see it. "
            "For every card, write a concrete, photo-literal single-subject image_prompt in English with NO text/chalkboards/abstract grammar terms."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["title", "cards"],
            "properties": {
                "title": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "level": {"type": "string"},
                "target_students": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of student usernames/names. If provided, ONLY these students (plus staff) can see this deck.",
                },
                "description": {"type": "string"},
                "is_published": {"type": "boolean", "default": False},
                "generate_images": {"type": "boolean", "default": True},
                "cards": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "tati_update_flashcard_deck",
        "description": "Update an existing flashcard deck's metadata, levels, target_students, cards, or image prompts and optionally regenerate Colab GPU images.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deck_id": {"type": "string"},
                "title": {"type": "string"},
                "new_title": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "target_students": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Set to restrict visibility to specific student usernames/names, or [] to make visible to all students of the level.",
                },
                "is_published": {"type": "boolean"},
                "card_updates": {"type": "array", "items": {"type": "object"}},
                "cards": {"type": "array", "items": {"type": "object"}},
                "regenerate_images": {"type": "boolean"},
                "overwrite_images": {"type": "boolean"},
            },
        },
    },
    {
        "name": "tati_regenerate_deck_images",
        "description": "Queue Google Colab GPU image regeneration for an existing flashcard deck.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "deck_id": {"type": "string"},
                "title": {"type": "string"},
                "overwrite": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_create_simulation",
        "description": (
            "Create a new English roleplay simulation scenario in Tati_AI. "
            "IMPORTANT: When creating a simulation for specific student(s), ALWAYS pass target_students=['username'] so only those students see it."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "level": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "target_students": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of student usernames/names. Restricts visibility exclusively to those students.",
                },
                "system_prompt": {"type": "string"},
                "initial_message": {"type": "string"},
                "emoji": {"type": "string"},
                "is_published": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tati_update_simulation",
        "description": "Update an existing English roleplay simulation (including target_students restriction).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string"},
                "title": {"type": "string"},
                "new_title": {"type": "string"},
                "description": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "target_students": {"type": "array", "items": {"type": "string"}},
                "is_published": {"type": "boolean"},
            },
        },
    },
    {
        "name": "tati_create_game",
        "description": "Create a Wordwall or external interactive English game.",
        "inputSchema": {
            "type": "object",
            "required": ["title", "wordwall_url"],
            "properties": {
                "title": {"type": "string"},
                "wordwall_url": {"type": "string"},
                "description": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "is_published": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tati_create_news",
        "description": "Create a curated English reading/news item.",
        "inputSchema": {
            "type": "object",
            "required": ["title", "url"],
            "properties": {
                "title": {"type": "string"},
                "url": {"type": "string"},
                "description": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "is_published": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tati_create_podcast",
        "description": "Create a new English Podcast or YouTube listening activity.",
        "inputSchema": {
            "type": "object",
            "required": ["title", "url"],
            "properties": {
                "title": {"type": "string"},
                "url": {"type": "string"},
                "description": {"type": "string"},
                "level": {"type": "string"},
                "category": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_publish_material",
        "description": "Publish or unpublish an existing flashcard_deck, simulation, game, or news item.",
        "inputSchema": {
            "type": "object",
            "required": ["type"],
            "properties": {
                "type": {
                    "type": "string",
                    "enum": ["flashcard_deck", "simulation", "game", "news"],
                },
                "id": {"type": "string"},
                "deck_id": {"type": "string"},
                "title": {"type": "string"},
                "is_published": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_restore_student_trail",
        "description": (
            "List or restore a previous snapshot of a student's Learning Trail (last 5 automatic backups). "
            "Use `list_only=True` to inspect available previous versions, or `version_index=0` to undo the last edit."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {
                "username": {"type": "string"},
                "version_index": {"type": "integer", "default": 0},
                "list_only": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "tati_add_trail_activities",
        "description": (
            "Append one or more activities/steps to a student's EXISTING Learning Trail without deleting or "
            "overwriting existing phases or activities. By default appends directly into the student's active "
            "(or last) phase without creating unnecessary extra phases. ALWAYS use this tool when asked to "
            "add, include, or append more activities to a student's trail."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username", "steps"],
            "properties": {
                "username": {"type": "string"},
                "steps": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "category": {"type": "string"},
                            "title": {"type": "string"},
                            "description": {"type": "string"},
                            "route": {"type": "string"},
                            "target_count": {"type": "integer", "default": 1},
                        },
                    },
                },
                "phase_id": {"type": "string"},
                "phase_number": {"type": "integer"},
                "create_new_phase": {"type": "boolean", "default": False},
                "new_phase_title": {"type": "string"},
                "is_unlocked_for_student": {"type": "boolean"},
            },
        },
    },
    {
        "name": "tati_propose_learning_trail",
        "description": (
            "Create or merge a structured English Learning Trail for a specific student or CEFR level(s). "
            "Safe by default (`mode='merge'`): NEVER erases existing phases or steps unless `mode='replace'` "
            "is explicitly requested. To simply add activities to a student's existing trail, prefer `tati_add_trail_activities`."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["phases"],
            "properties": {
                "username": {"type": "string"},
                "level": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "title": {"type": "string"},
                "teacher_notes": {"type": "string"},
                "is_unlocked_for_student": {"type": "boolean"},
                "mode": {
                    "type": "string",
                    "enum": ["merge", "append_steps", "append_phase", "replace"],
                    "default": "merge",
                },
                "phases": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "tati_get_student_trail",
        "description": "Inspect a student's current Learning Trail and step completion progress.",
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {"username": {"type": "string"}},
        },
    },
    {
        "name": "tati_toggle_student_trail_lock",
        "description": "Unlock or lock a student's Learning Trail.",
        "inputSchema": {
            "type": "object",
            "required": ["username", "is_unlocked_for_student"],
            "properties": {
                "username": {"type": "string"},
                "is_unlocked_for_student": {"type": "boolean"},
            },
        },
    },
    {
        "name": "tati_get_next_trail_activity",
        "description": (
            "Get a student's exact next pending activity on their Learning Trail plus curated "
            "app activities matching their CEFR level and weakest skill."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {"username": {"type": "string"}},
        },
    },
    {
        "name": "tati_list_inactive_students",
        "description": (
            "List students who have not studied for N days (default 5), including days inactive, "
            "next trail step, and a friendly check-in message draft."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "days": {"type": "integer", "default": 5},
                "levels": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "tati_record_monthly_evaluation",
        "description": (
            "Record a student's monthly evaluation with friendly feedback, strengths, blockers, "
            "optional trail reinforcement steps, and an optional level-review flag for Teacher Tatiana "
            "(NEVER alters the student's CEFR level autonomously)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {
                "username": {"type": "string"},
                "month": {
                    "type": "string",
                    "description": "YYYY-MM (defaults to current month).",
                },
                "score": {"type": "number"},
                "summary": {"type": "string"},
                "strengths": {"type": "array", "items": {"type": "string"}},
                "blockers": {"type": "array", "items": {"type": "string"}},
                "friendly_feedback": {"type": "string"},
                "recommend_level_review": {"type": "boolean", "default": False},
                "recommended_target_level": {"type": "string"},
                "adjust_trail_steps": {"type": "array", "items": {"type": "object"}},
            },
        },
    },
    {
        "name": "tati_list_monthly_evaluations",
        "description": "List recorded monthly evaluations for a specific student or all students.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "month": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_generate_monthly_teacher_report",
        "description": (
            "Generate the Monthly Report for Teacher Tatiana showing who advanced (and level-review candidates), "
            "who got stuck and in what exact skill/topic, and who disappeared."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "month": {
                    "type": "string",
                    "description": "YYYY-MM (defaults to current month).",
                },
                "levels": {"type": "array", "items": {"type": "string"}},
                "inactivity_days": {"type": "integer", "default": 5},
            },
        },
    },
    {
        "name": "tati_generate_student_exam",
        "description": "Generate a personalized Trimestral Exam for a student (pending teacher review).",
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {"username": {"type": "string"}},
        },
    },
    {
        "name": "tati_list_exams",
        "description": "List Trimestral Exams filtered by student, CEFR level, or status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "username": {"type": "string"},
                "level": {"type": "string"},
                "status": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_search_rag",
        "description": "Search Tati_AI's RAG vector knowledge base or list indexed RAG materials.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "top_k": {"type": "integer", "default": 6},
            },
        },
    },
    {
        "name": "tati_create_rag_material",
        "description": "Create and index a new Markdown/text pedagogical document in Tati_AI's RAG knowledge base.",
        "inputSchema": {
            "type": "object",
            "required": ["title", "content"],
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "level": {"type": "string"},
                "notes": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_list_feedbacks",
        "description": "List student feedbacks filtered by level, area, student, or status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "level": {"type": "string"},
                "area": {"type": "string"},
                "student": {"type": "string"},
                "status": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_reply_feedback",
        "description": "Reply to a student's feedback (triggers in-app notification, push & email).",
        "inputSchema": {
            "type": "object",
            "required": ["feedback_id", "reply"],
            "properties": {
                "feedback_id": {"type": "string"},
                "reply": {"type": "string"},
                "status": {"type": "string", "default": "resolved"},
            },
        },
    },
    {
        "name": "tati_list_bug_reports",
        "description": "List student-submitted developer bug reports.",
        "inputSchema": {"type": "object", "properties": {"status": {"type": "string"}}},
    },
    {
        "name": "tati_update_bug_report",
        "description": "Update a developer bug report status (open, in_progress, resolved).",
        "inputSchema": {
            "type": "object",
            "required": ["bug_id", "status"],
            "properties": {"bug_id": {"type": "string"}, "status": {"type": "string"}},
        },
    },
    {
        "name": "tati_send_notification",
        "description": (
            "Send an in-app notification (and optionally an email) to a specific student or all students of a CEFR level. "
            "Follows Teacher Tatiana's tone_style and taty_agent_communication prompt; respects student opt-out."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["title", "body"],
            "properties": {
                "username": {
                    "type": "string",
                    "description": "Student username, name, or email.",
                },
                "level": {"type": "string"},
                "levels": {"type": "array", "items": {"type": "string"}},
                "title": {
                    "type": "string",
                    "description": "Notification title / email subject.",
                },
                "body": {
                    "type": "string",
                    "description": "Warm, personalized message body.",
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["email", "in_app"]},
                    "description": "Delivery channels: ['in_app'], ['email'], or ['email', 'in_app'].",
                },
                "send_email": {"type": "boolean", "default": False},
                "send_in_app": {"type": "boolean", "default": True},
                "category": {"type": "string", "default": "general"},
                "url": {"type": "string", "default": "/activities"},
                "action_label": {
                    "type": "string",
                    "default": "Acessar Taty's English Class",
                },
                "send_push": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_send_email",
        "description": (
            "ACTUALLY send a branded HTML email (and optionally an in-app notification) to a student via Tati_AI's "
            "real SMTP/Brevo mailer. ALWAYS call this tool (or tati_send_student_message) before telling the teacher an email was sent, "
            "and strictly follow Teacher Tatiana's tone_style and taty_agent_communication prompt."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username", "subject", "body"],
            "properties": {
                "username": {
                    "type": "string",
                    "description": "Student username, full name, or email.",
                },
                "subject": {
                    "type": "string",
                    "description": "Warm, human email subject line.",
                },
                "body": {
                    "type": "string",
                    "description": "Email body paragraphs in Tatiana's tone_style.",
                },
                "send_in_app": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also send an in-app notification.",
                },
                "url": {
                    "type": "string",
                    "default": "/activities",
                    "description": "Target app route for CTA button.",
                },
                "action_label": {
                    "type": "string",
                    "default": "Acessar Taty's English Class",
                },
                "category": {"type": "string", "default": "nudge"},
            },
        },
    },
    {
        "name": "tati_send_student_message",
        "description": (
            "Send a real message to a student via email, in-app system notification, or both channels at once. "
            "Follows Teacher Tatiana's communication style and taty_agent_communication prompt, respects student opt-out, "
            "and returns exact delivery status (email_sent_count, in_app_sent_count, failures)."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username", "title", "body"],
            "properties": {
                "username": {
                    "type": "string",
                    "description": "Student username, name, or email.",
                },
                "title": {
                    "type": "string",
                    "description": "Email subject & notification title.",
                },
                "body": {
                    "type": "string",
                    "description": "Message body following Tatiana's tone_style and prompt.",
                },
                "channels": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["email", "in_app"]},
                    "default": ["email", "in_app"],
                    "description": "Choose ['email'], ['in_app'], or ['email', 'in_app'].",
                },
                "url": {"type": "string", "default": "/activities"},
                "action_label": {
                    "type": "string",
                    "default": "Acessar Taty's English Class",
                },
                "category": {"type": "string", "default": "nudge"},
            },
        },
    },
    {
        "name": "tati_list_prompts",
        "description": "List editable Tati_AI system prompt files.",
        "inputSchema": {"type": "object", "properties": {"search": {"type": "string"}}},
    },
    {
        "name": "tati_get_prompt",
        "description": "Read a specific Tati_AI system prompt file and its required template variables.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": {"type": "string"}},
        },
    },
    {
        "name": "tati_update_prompt",
        "description": "Update a Tati_AI system prompt file (validates all required {variables}).",
        "inputSchema": {
            "type": "object",
            "required": ["name", "content"],
            "properties": {"name": {"type": "string"}, "content": {"type": "string"}},
        },
    },
    {
        "name": "tati_update_student_notes",
        "description": "Update a student's custom AI tutor instructions (custom_prompt) or study_goals.",
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {
                "username": {"type": "string"},
                "custom_prompt": {"type": "string"},
                "study_goals": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
    {
        "name": "tati_manage_skill",
        "description": "List, create/update, or delete custom SKILL.md skills for Hermes, Instinct, and/or Teacher Tati AI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["list", "upsert", "delete"],
                    "default": "upsert",
                },
                "name": {"type": "string"},
                "description": {"type": "string"},
                "content": {"type": "string"},
                "target_agents": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["hermes", "instinct", "teacher_tati"],
                    },
                },
                "enabled": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_manage_mcp",
        "description": "List, add/update, or delete external MCP servers (HTTP/SSE/stdio) assigned to Hermes, Instinct, or Teacher Tati AI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["list", "upsert", "delete"],
                    "default": "upsert",
                },
                "name": {"type": "string"},
                "transport": {
                    "type": "string",
                    "enum": ["http", "sse", "stdio"],
                    "default": "http",
                },
                "url": {"type": "string"},
                "command": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "headers": {"type": "object"},
                "env": {"type": "object"},
                "target_agents": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["hermes", "instinct", "teacher_tati"],
                    },
                },
                "enabled": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_manage_plugin",
        "description": "List, create/update, or delete custom agent Plugins (http_tool, webhook, prompt_extension, hermes_package) for Hermes, Instinct, or Teacher Tati AI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": ["list", "upsert", "delete"],
                    "default": "upsert",
                },
                "name": {"type": "string"},
                "plugin_type": {
                    "type": "string",
                    "enum": [
                        "http_tool",
                        "webhook",
                        "prompt_extension",
                        "hermes_package",
                    ],
                },
                "description": {"type": "string"},
                "endpoint_url": {"type": "string"},
                "method": {
                    "type": "string",
                    "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"],
                },
                "headers": {"type": "object"},
                "package_ref": {"type": "string"},
                "instructions": {"type": "string"},
                "target_agents": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["hermes", "instinct", "teacher_tati"],
                    },
                },
                "enabled": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_run_plugin",
        "description": "Invoke an enabled custom HTTP API or Webhook plugin configured for your agents.",
        "inputSchema": {
            "type": "object",
            "required": ["name"],
            "properties": {
                "name": {"type": "string"},
                "payload": {"type": "object"},
                "query_params": {"type": "object"},
            },
        },
    },
    {
        "name": "tati_list_mcps",
        "description": "List configured MCP servers, Tati_AI's MCP server endpoint, and Instinct external agent connection status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "instinct_delegate",
        "description": "Delegate an external task, web/browser workflow, or prompt to the connected Instinct / Open-Instinct agent.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Natural-language task or prompt for Instinct.",
                },
                "tool": {
                    "type": "string",
                    "description": "Optional MCP tool name if Instinct is connected via MCP HTTP.",
                },
                "arguments": {
                    "type": "object",
                    "description": "Optional arguments for the Instinct MCP tool.",
                },
            },
        },
    },
    {
        "name": "tati_manage_student_goals",
        "description": (
            "Read or update a student's structured study goals (macro_objective, target_date, "
            "weekly_sessions_target, weekly_minutes_target, focus_skills, teacher_notes, custom_prompt). "
            "Automatically syncs with Teacher Tati AI tutor context."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {
                "username": {"type": "string"},
                "mode": {"type": "string", "enum": ["get", "set"], "default": "get"},
                "macro_objective": {"type": "string"},
                "target_date": {"type": "string"},
                "weekly_sessions_target": {"type": "integer"},
                "weekly_minutes_target": {"type": "integer"},
                "focus_skills": {"type": "array", "items": {"type": "string"}},
                "study_goals": {"type": "array", "items": {"type": "string"}},
                "teacher_notes": {"type": "string"},
                "custom_prompt": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_co_create_learning_trail",
        "description": (
            "Co-create a draft Learning Trail from Teacher Tatiana's instructions by combining "
            "Google Drive/RAG materials, real published app activities, and student weaknesses. "
            "Saves LOCKED draft and queues in Approval Inbox for Tatiana's 1-click review."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username", "teacher_brief"],
            "properties": {
                "username": {"type": "string"},
                "teacher_brief": {"type": "string"},
                "weeks": {"type": "integer", "default": 4},
                "focus_topics": {"type": "array", "items": {"type": "string"}},
                "use_drive_rag": {"type": "boolean", "default": True},
                "include_games": {"type": "boolean", "default": True},
                "queue_for_approval": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_post_class_workflow",
        "description": (
            "Run the 30-second Post-Class workflow after a live lesson: drafts student notes/goals update, "
            "unpublished flashcard deck (with Colab SDXL images), unpublished roleplay simulation, "
            "trail next-step suggestion, and follow-up student message — all queued in Approval Inbox."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username", "class_notes"],
            "properties": {
                "username": {"type": "string"},
                "class_notes": {"type": "string"},
                "difficulties": {"type": "array", "items": {"type": "string"}},
                "vocabulary_points": {"type": "array", "items": {"type": "string"}},
                "grammar_points": {"type": "array", "items": {"type": "string"}},
                "cards": {"type": "array", "items": {"type": "object"}},
                "create_flashcards": {"type": "boolean", "default": True},
                "generate_images": {"type": "boolean", "default": True},
                "create_simulation": {"type": "boolean", "default": True},
                "draft_student_message": {"type": "boolean", "default": True},
                "message_subject": {"type": "string"},
                "message_body": {"type": "string"},
                "message_channels": {"type": "array", "items": {"type": "string"}},
                "update_notes_and_goals": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "tati_generate_pre_class_briefing",
        "description": (
            "Generate a crisp 1-minute Pre-Class Briefing for a student: recent performance, "
            "recurring grammar errors, pronunciation accuracy, structured goals, teacher notes, "
            "and 3 warm-up suggestions pulled from Google Drive/RAG."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["username"],
            "properties": {"username": {"type": "string"}},
        },
    },
    {
        "name": "tati_list_upcoming_classes",
        "description": "Read upcoming scheduled lessons from Teacher Tatiana's connected Google Calendar (.ics) with automatic student matching.",
        "inputSchema": {
            "type": "object",
            "properties": {"days_ahead": {"type": "integer", "default": 7}},
        },
    },
    {
        "name": "tati_queue_approval_item",
        "description": "Queue a draft action (learning_trail, student_goals, flashcard_deck, simulation, student_message, feedback_reply, exam) in Tatiana's Approval Inbox for 1-click review.",
        "inputSchema": {
            "type": "object",
            "required": ["item_type", "title"],
            "properties": {
                "item_type": {
                    "type": "string",
                    "enum": [
                        "learning_trail",
                        "student_goals",
                        "flashcard_deck",
                        "simulation",
                        "exam",
                        "student_message",
                        "feedback_reply",
                        "post_class_bundle",
                        "cefr_review",
                    ],
                },
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "student_username": {"type": "string"},
                "payload": {"type": "object"},
                "dashboard_url": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_list_approval_items",
        "description": "List pending or reviewed items in Teacher Tatiana's Approval Inbox.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "status": {
                    "type": "string",
                    "enum": ["pending", "approved", "rejected", "failed", "all"],
                    "default": "pending",
                },
                "item_type": {"type": "string"},
                "student_username": {"type": "string"},
                "limit": {"type": "integer", "default": 30},
            },
        },
    },
    {
        "name": "tati_list_whatsapp_allowed_groups",
        "description": (
            "List WhatsApp groups authorized for the agent in the current owner scope "
            "(Teacher Tatiana vs Programmer Sandbox). Always check this before sending to a group."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tati_list_whatsapp_templates_and_schedules",
        "description": (
            "List configured WhatsApp message formats/templates and monthly recurring schedules "
            "(including day of month, time, and weekend-to-next-business-day rule)."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tati_send_whatsapp_message",
        "description": (
            "Send a WhatsApp message (text, photo, PDF, Word .doc/.docx, Excel, PowerPoint, audio, or a 1:1 Taty's Hub "
            "activity highlight screenshot) via Evolution API to an authorized group (by group name/alias), to a specific "
            "student (by username/name), or directly to a phone number (in Programmer Sandbox: 24 99913-9693, caio.sampaio, "
            "or allowed groups). Automatically checks if the student has a configured phone number and notifications enabled."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["target_type"],
            "properties": {
                "target_type": {
                    "type": "string",
                    "enum": ["group", "student", "phone"],
                },
                "group_name": {
                    "type": "string",
                    "description": "Name or alias of an authorized WhatsApp group.",
                },
                "student_username": {
                    "type": "string",
                    "description": "Username or name of the student.",
                },
                "phone": {
                    "type": "string",
                    "description": "Direct phone (in Programmer Sandbox allowed for 24 99913-9693).",
                },
                "message": {
                    "type": "string",
                    "description": "Text message or caption (optional if template_slug is used).",
                },
                "template_slug": {
                    "type": "string",
                    "description": "Optional configured template slug (e.g. activity_share, monthly_payment, class_notice, student_incentive).",
                },
                "variables": {
                    "type": "object",
                    "description": "Optional template placeholders: aluno, atividade, nivel, link, data, mes.",
                },
                "file_path": {
                    "type": "string",
                    "description": "Filename of any attachment (photo, PDF, Word, Excel, audio) uploaded in chat (saved in agent_uploads).",
                },
                "file_name": {
                    "type": "string",
                    "description": "Original display filename to show on WhatsApp (e.g. 'Exercicio_B1.pdf').",
                },
                "image_path": {
                    "type": "string",
                    "description": "Alias for file_path when sending an image/screenshot.",
                },
                "attach_activity_card": {
                    "type": "boolean",
                    "default": False,
                    "description": "Generate and attach a 1:1 Taty's Hub highlighted activity screenshot PNG.",
                },
                "activity_type": {
                    "type": "string",
                    "enum": [
                        "games",
                        "flashcards",
                        "simulations",
                        "news",
                        "exams",
                        "activity",
                    ],
                },
                "activity_title": {
                    "type": "string",
                    "description": "Activity title to highlight on the generated screenshot (e.g. 'Character Adjectives').",
                },
            },
        },
    },
    {
        "name": "tati_read_uploaded_file",
        "description": (
            "Read text content from a PDF, Word (.docx), or text file uploaded by the user in chat "
            "(saved in agent_uploads), so you can inspect or merge it into a new unified document."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["file_path"],
            "properties": {
                "file_path": {
                    "type": "string",
                    "description": "Filename in agent_uploads (e.g. 'chat_abc123_Grammar Activities.pdf').",
                },
            },
        },
    },
    {
        "name": "tati_generate_pdf_document",
        "description": (
            "Generate a clean A4 PDF document (matching 'Grammar Activities.pdf' minimalist layout: centered bold title, "
            "bold level headings, optional category subheadings, and bulleted items) saved in agent_uploads. "
            "Returns file_path and file_name ready to send via tati_send_whatsapp_message."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["title"],
            "properties": {
                "title": {
                    "type": "string",
                    "description": "Document title (e.g. 'Complete Activities – Grammar, Reading, Listening & Vocabulary').",
                },
                "filename": {
                    "type": "string",
                    "default": "Activities_Complete.pdf",
                    "description": "Desired PDF filename.",
                },
                "sections": {
                    "type": "array",
                    "description": "Structured list of sections: [{heading: 'Nível A1', subsections: [{title: 'Grammar', items: ['...']}, {title: 'Reading', items: ['...']}]}].",
                    "items": {"type": "object"},
                },
                "markdown_content": {
                    "type": "string",
                    "description": "Alternative raw markdown/bullet text if not passing structured sections.",
                },
            },
        },
    },
    {
        "name": "tati_export_activities_catalog_pdf",
        "description": (
            "Deterministically build the COMPLETE Test-English activities catalog PDF (A1, A2, B1, B1+, B2, C1/C2) "
            "grouped by Level -> Grammar / Reading / Listening / Vocabulary with ZERO omissions, matching "
            "'Grammar Activities.pdf' style, and optionally send both the full formatted text AND the PDF on WhatsApp in one call."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "categories": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["grammar", "reading", "listening", "vocabulary"],
                    },
                    "default": ["grammar", "reading", "listening", "vocabulary"],
                },
                "levels": {"type": "array", "items": {"type": "string"}},
                "title": {"type": "string", "default": "All Activities – Test English"},
                "filename": {
                    "type": "string",
                    "default": "All_Activities_Test_English.pdf",
                },
                "send_whatsapp": {"type": "boolean", "default": False},
                "target_type": {
                    "type": "string",
                    "enum": ["phone", "group", "student"],
                },
                "phone": {"type": "string"},
                "group_name": {"type": "string"},
                "student_username": {"type": "string"},
            },
        },
    },
    {
        "name": "tati_manage_whatsapp_schedule",
        "description": (
            "Create or update a WhatsApp notification schedule — either recurring monthly "
            "(recurrence_type='monthly', day_of_month 1-31) or one-time "
            "(recurrence_type='once', scheduled_date='YYYY-MM-DD'), with HH:MM BRT and "
            "move_weekend_to_next_business_day option."
        ),
        "inputSchema": {
            "type": "object",
            "required": ["name", "target_type"],
            "properties": {
                "id": {"type": "string"},
                "name": {"type": "string"},
                "template_id": {"type": "string"},
                "custom_message": {"type": "string"},
                "target_type": {
                    "type": "string",
                    "enum": ["group", "student", "all_active_students"],
                },
                "target_group_name": {"type": "string"},
                "target_student_username": {"type": "string"},
                "recurrence_type": {
                    "type": "string",
                    "enum": ["monthly", "once"],
                    "default": "monthly",
                },
                "scheduled_date": {
                    "type": "string",
                    "description": "Exact send date YYYY-MM-DD when recurrence_type='once'.",
                },
                "day_of_month": {"type": "integer", "minimum": 1, "maximum": 31},
                "send_time": {"type": "string", "default": "09:00"},
                "move_weekend_to_next_business_day": {
                    "type": "boolean",
                    "default": True,
                },
                "is_active": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "notion_search",
        "description": "Search pages, databases, and Wikis inside the user's connected Notion workspace (respects selected page scope).",
        "inputSchema": {"type": "object", "properties": {"query": {"type": "string"}}},
    },
    {
        "name": "notion_list_subpages",
        "description": "List nested subpages inside a Notion page or Wiki.",
        "inputSchema": {
            "type": "object",
            "properties": {"page_id": {"type": "string"}, "title": {"type": "string"}},
        },
    },
    {
        "name": "notion_read_page",
        "description": "Read content and subpages of a Notion page.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "page_id": {"type": "string"},
                "title": {"type": "string"},
                "include_subpages": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "notion_create_page",
        "description": "Create a new Notion page (only when explicitly requested).",
        "inputSchema": {
            "type": "object",
            "required": ["title", "markdown"],
            "properties": {
                "parent_page_id": {"type": "string"},
                "title": {"type": "string"},
                "markdown": {"type": "string"},
            },
        },
    },
]


class TatiMcpJsonRpcHandler:
    """
    Lightweight Streamable HTTP JSON-RPC 2.0 MCP Server embedded inside Tati_AI.
    Allows NousResearch Hermes Agent, Instinct / Open-Instinct, or any MCP client
    to discover and invoke every Tati_AI & scoped Notion tool natively via MCP.
    """

    @classmethod
    def handle_rpc(
        cls,
        *,
        user,
        rpc_body: Dict[str, Any],
        notion_token: str = "",
        notion_cfg: Dict[str, Any] | None = None,
        live_items: List[Dict[str, Any]] | None = None,
    ) -> Dict[str, Any]:
        req_id = rpc_body.get("id")
        method = str(rpc_body.get("method") or "").strip()
        params = (
            rpc_body.get("params") if isinstance(rpc_body.get("params"), dict) else {}
        )

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "tati-ai-mcp", "version": "2.0.0"},
                },
            }

        if method in ("notifications/initialized", "initialized"):
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": TATI_MCP_TOOLS},
            }

        if method == "tools/call":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            tool_name = str(params.get("name") or "").strip()
            arguments = (
                params.get("arguments")
                if isinstance(params.get("arguments"), dict)
                else {}
            )
            if not tool_name:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": "Missing required parameter 'name'.",
                    },
                }

            action_obj = dict(arguments)
            action_obj["action"] = tool_name
            exec_res = HermesTatiToolExecutor.execute(
                user=user,
                action_obj=action_obj,
                notion_token=notion_token,
                notion_cfg=notion_cfg or {},
                live_items=live_items or [],
            )
            is_err = not bool(exec_res.get("ok"))
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(exec_res, ensure_ascii=False),
                        }
                    ],
                    "isError": is_err,
                },
            }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
