import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

# Official providers & curated models supported by Hermes Agent on VPS
HERMES_PROVIDERS_CATALOG: List[Dict[str, Any]] = [
    {
        "id": "openrouter",
        "label": "OpenRouter (Recommended — Multi-Model)",
        "env_var": "OPENROUTER_API_KEY",
        "default_base_url": "https://openrouter.ai/api/v1",
        "key_placeholder": "sk-or-v1-...",
        "description": "Access Gemini, Claude, GPT, and DeepSeek with one prepaid key and strict spending caps.",
        "recommended": True,
        "models": [
            "google/gemini-2.5-flash",
            "google/gemini-2.5-pro",
            "anthropic/claude-sonnet-4.6",
            "anthropic/claude-haiku-4.5",
            "openai/gpt-5.4-mini",
            "openai/gpt-4.1-mini",
            "deepseek/deepseek-v3.2",
        ],
    },
    {
        "id": "gemini",
        "label": "Google AI Studio (Gemini Direct)",
        "env_var": "GEMINI_API_KEY",
        "default_base_url": "",
        "key_placeholder": "AIza...",
        "description": "Direct Google Gemini API key from Google AI Studio.",
        "recommended": False,
        "models": [
            "gemini-3.1-flash-lite",
            "gemini-3.1-flash-lite-preview",
            "gemini-3.5-flash-lite",
            "gemini-3.5-flash",
            "gemini-3.1-pro-preview",
            "gemini-2.5-flash",
            "gemini-2.5-pro",
        ],
    },
    {
        "id": "openai-api",
        "label": "OpenAI API (GPT)",
        "env_var": "OPENAI_API_KEY",
        "default_base_url": "https://api.openai.com/v1",
        "key_placeholder": "sk-proj-...",
        "description": "Direct OpenAI API key for GPT models.",
        "recommended": False,
        "models": [
            "gpt-5.4",
            "gpt-5.4-mini",
            "gpt-5-mini",
            "gpt-4.1",
            "gpt-4o",
            "gpt-4o-mini",
        ],
    },
    {
        "id": "anthropic",
        "label": "Anthropic (Claude Direct)",
        "env_var": "ANTHROPIC_API_KEY",
        "default_base_url": "",
        "key_placeholder": "sk-ant-...",
        "description": "Direct Anthropic Claude API key.",
        "recommended": False,
        "models": [
            "claude-sonnet-5",
            "claude-opus-5",
            "claude-sonnet-4-6",
            "claude-opus-4-6",
            "claude-haiku-4-5",
        ],
    },
    {
        "id": "deepseek",
        "label": "DeepSeek",
        "env_var": "DEEPSEEK_API_KEY",
        "default_base_url": "",
        "key_placeholder": "sk-...",
        "description": "Direct DeepSeek API for fast, low-cost reasoning and writing.",
        "recommended": False,
        "models": [
            "deepseek-flash",
            "deepseek-v4-pro",
            "deepseek-chat",
            "deepseek-reasoner",
        ],
    },
    {
        "id": "xai",
        "label": "xAI (Grok)",
        "env_var": "XAI_API_KEY",
        "default_base_url": "",
        "key_placeholder": "xai-...",
        "description": "Direct xAI Grok API.",
        "recommended": False,
        "models": [
            "grok-4.6",
            "grok-4.5",
            "grok-4.3",
            "grok-4.20-0309-reasoning",
            "grok-4.20-0309-non-reasoning",
        ],
    },
    {
        "id": "nvidia",
        "label": "NVIDIA NIM",
        "env_var": "NVIDIA_API_KEY",
        "default_base_url": "",
        "key_placeholder": "nvapi-...",
        "description": "NVIDIA NIM hosted open models (Nemotron, GLM, Kimi).",
        "recommended": False,
        "models": [
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "nvidia/nemotron-3-super-120b-a12b",
            "z-ai/glm-5.3",
            "moonshotai/kimi-k2.6",
        ],
    },
    {
        "id": "zai",
        "label": "Z.AI / GLM (ZhipuAI)",
        "env_var": "GLM_API_KEY",
        "default_base_url": "",
        "key_placeholder": "glm_...",
        "description": "ZhipuAI GLM-5 family.",
        "recommended": False,
        "models": [
            "glm-5.3",
            "glm-5.3-flash",
            "glm-5.2",
            "glm-5",
            "glm-4.7",
        ],
    },
    {
        "id": "kimi-coding",
        "label": "Kimi / Moonshot AI",
        "env_var": "KIMI_API_KEY",
        "default_base_url": "",
        "key_placeholder": "sk-...",
        "description": "Moonshot AI Kimi models.",
        "recommended": False,
        "models": [
            "kimi-k3",
            "kimi-k2.6",
            "kimi-k2.5",
            "kimi-k2-thinking",
        ],
    },
    {
        "id": "minimax",
        "label": "MiniMax",
        "env_var": "MINIMAX_API_KEY",
        "default_base_url": "",
        "key_placeholder": "eyJ...",
        "description": "MiniMax M3 / M2.7 models.",
        "recommended": False,
        "models": [
            "MiniMax-M3",
            "MiniMax-M2.7",
            "MiniMax-M2.5",
        ],
    },
    {
        "id": "alibaba",
        "label": "Alibaba Cloud (Qwen)",
        "env_var": "DASHSCOPE_API_KEY",
        "default_base_url": "",
        "key_placeholder": "sk-...",
        "description": "Qwen 3.8 / 3.7 models via DashScope.",
        "recommended": False,
        "models": [
            "qwen3.8-max",
            "qwen3.7-max",
            "qwen3.7-plus",
            "qwen3.6-flash",
        ],
    },
    {
        "id": "huggingface",
        "label": "Hugging Face Inference",
        "env_var": "HF_TOKEN",
        "default_base_url": "",
        "key_placeholder": "hf_...",
        "description": "Hugging Face Inference Providers.",
        "recommended": False,
        "models": [
            "Qwen/Qwen3.5-397B-A17B",
            "deepseek-ai/DeepSeek-V3.2",
            "moonshotai/Kimi-K2.5",
            "zai-org/GLM-5",
        ],
    },
    {
        "id": "nous-api",
        "label": "Nous Portal API",
        "env_var": "NOUS_API_KEY",
        "default_base_url": "",
        "key_placeholder": "nous_...",
        "description": "Nous Research Portal API.",
        "recommended": False,
        "models": [
            "anthropic/claude-sonnet-5",
            "openai/gpt-5.4",
            "google/gemini-3.8-flash",
        ],
    },
    {
        "id": "deepinfra",
        "label": "DeepInfra",
        "env_var": "DEEPINFRA_API_KEY",
        "default_base_url": "",
        "key_placeholder": "...",
        "description": "DeepInfra serverless inference.",
        "recommended": False,
        "models": [
            "meta-llama/Llama-4-Maverick-17B-128E-Instruct-FP8",
            "deepseek-ai/DeepSeek-V3.2",
            "Qwen/Qwen3-235B-A22B",
        ],
    },
    {
        "id": "custom",
        "label": "Custom OpenAI-Compatible Endpoint",
        "env_var": "OPENAI_API_KEY",
        "default_base_url": "https://api.groq.com/openai/v1",
        "key_placeholder": "API key for custom endpoint...",
        "description": "Any OpenAI-compatible provider (e.g., Groq, Ollama, LM Studio, vLLM).",
        "recommended": False,
        "models": [
            "openai/gpt-oss-120b",
            "llama-3.3-70b-versatile",
        ],
    },
]

_PROVIDER_BY_ID = {p["id"]: p for p in HERMES_PROVIDERS_CATALOG}
_ACTION_TAG_RE = re.compile(
    r"\[(?:TATI_ACTION|NOTION_ACTION)\]\s*(\{.*?\})\s*\[/(?:TATI_ACTION|NOTION_ACTION)\]",
    re.DOTALL,
)

# Telegram-style slash commands available to BOTH Teacher Tatiana and Programmer in Dashboard chat
HERMES_SLASH_COMMANDS: List[Dict[str, str]] = [
    {
        "command": "/help",
        "usage": "/help",
        "description": "Show all available Hermes commands and Tati_AI tools.",
        "category": "general",
    },
    {
        "command": "/new",
        "usage": "/new [optional title]",
        "description": "Start a brand-new clean Hermes session (previous sessions remain in Recent Sessions).",
        "category": "session",
    },
    {
        "command": "/sessions",
        "usage": "/sessions",
        "description": "List recent Hermes sessions so you can jump back into any conversation.",
        "category": "session",
    },
    {
        "command": "/status",
        "usage": "/status",
        "description": "Check live Hermes Gateway status, active model, profile, Notion & cron jobs.",
        "category": "system",
    },
    {
        "command": "/model",
        "usage": "/model [provider/model-name]",
        "description": "View available models or switch your account's active Hermes AI model.",
        "category": "system",
    },
    {
        "command": "/notion",
        "usage": "/notion [search term]",
        "description": "List or search pages and Wikis in your connected Notion workspace.",
        "category": "tati",
    },
    {
        "command": "/catalog",
        "usage": "/catalog [A1|A2|B1|B2|C1|C2|ALL]",
        "description": "Inspect real Tati_AI materials (flashcards, simulations, activities, CEFR PDFs).",
        "category": "tati",
    },
    {
        "command": "/activities",
        "usage": "/activities [level] [category] [topic]",
        "description": "List and filter ALL Tati_AI activities by CEFR level, category (grammar/vocabulary/reading/listening/flashcards/simulations/games/news/podcasts) and topic.",
        "category": "tati",
    },
    {
        "command": "/topics",
        "usage": "/topics [level] [category] [keyword]",
        "description": "Group and filter available Tati_AI topics cleanly by CEFR level (A1..C2).",
        "category": "tati",
    },
    {
        "command": "/students",
        "usage": "/students [level or name]",
        "description": "List active Tati_AI students with CEFR level, streak and XP.",
        "category": "tati",
    },
    {
        "command": "/analyze",
        "usage": "/analyze <student username or name>",
        "description": "Run a full 360-degree student performance report (scores, errors, pronunciation, vocab, exams & trail).",
        "category": "tati",
    },
    {
        "command": "/overview",
        "usage": "/overview",
        "description": "Show global Tati_AI class analytics, content counts, top students and inactive students at risk.",
        "category": "tati",
    },
    {
        "command": "/mcps",
        "usage": "/mcps",
        "description": "List configured MCP servers, Tati_AI MCP server endpoint, and Instinct agent link.",
        "category": "system",
    },
    {
        "command": "/instinct",
        "usage": "/instinct <task or prompt>",
        "description": "Send a task directly to your connected Instinct / Open-Instinct external agent.",
        "category": "system",
    },
    {
        "command": "/jobs",
        "usage": "/jobs",
        "description": "List scheduled recurring Hermes tasks (cron jobs).",
        "category": "system",
    },
    {
        "command": "/skills",
        "usage": "/skills",
        "description": "List built-in, custom, and remote Hermes Agent skills.",
        "category": "system",
    },
    {
        "command": "/plugins",
        "usage": "/plugins",
        "description": "List configured agent plugins (HTTP APIs, webhooks, prompt extensions, Hermes packages).",
        "category": "system",
    },
    {
        "command": "/sync",
        "usage": "/sync",
        "description": "Sync your Notion pages, AI provider/model and Telegram settings to Hermes now.",
        "category": "system",
    },
    {
        "command": "/compress",
        "usage": "/compress",
        "description": "Compact the current conversation context so long chats stay fast.",
        "category": "session",
    },
    {
        "command": "/review",
        "usage": "/review [now]",
        "description": "View recent autonomous CEFR quality reviews or trigger one immediately (respects manual edits).",
        "category": "tati",
    },
    {
        "command": "/clear",
        "usage": "/clear",
        "description": "Clear the current Dashboard chat view.",
        "category": "session",
    },
]


def get_provider_info(provider_id: str) -> Dict[str, Any]:
    return _PROVIDER_BY_ID.get(
        (provider_id or "").strip().lower(), _PROVIDER_BY_ID["openrouter"]
    )


class HermesAgentService:
    """
    Bridge between the Tati_AI Dashboard Config area and the Hermes Agent instance
    running on the VPS, with per-account isolated live Notion access (read, search,
    create pages, append blocks) strictly bound to the authenticated user's own Notion key.
    """

    @classmethod
    def get_catalog(cls) -> List[Dict[str, Any]]:
        return HERMES_PROVIDERS_CATALOG

    @classmethod
    def _read_env_fallback(cls, *names: str) -> str:
        for name in names:
            val = (os.getenv(name) or "").strip()
            if val:
                return val
        try:
            from pathlib import Path
            from dotenv import dotenv_values

            root_env = Path(__file__).resolve().parent.parent.parent / ".env"
            if root_env.exists():
                vals = dotenv_values(root_env, interpolate=False)
                for name in names:
                    v = str(vals.get(name) or "").strip()
                    if v:
                        return v
        except Exception:
            pass
        return ""

    @classmethod
    def _get_api_base_url(cls) -> str:
        url = cls._read_env_fallback("HERMES_API_URL").rstrip("/")
        # Em desenvolvimento nativo no Windows (fora de container Docker), `host.docker.internal`
        # aponta para o IP da placa de rede enquanto o Docker publica a porta 8642 em 127.0.0.1.
        # Em Linux/VPS dentro do Docker (/.dockerenv existe), preserva `host.docker.internal` intacto.
        if url and os.name == "nt" and not os.path.exists("/.dockerenv"):
            url = re.sub(
                r"^(https?://)host\.docker\.internal(?=[:/]|$)",
                r"\g<1>127.0.0.1",
                url,
                flags=re.IGNORECASE,
            )
        return url

    @classmethod
    def _get_api_key(cls) -> str:
        return cls._read_env_fallback("HERMES_API_KEY", "API_SERVER_KEY")

    @classmethod
    def _get_hermes_home(cls) -> Optional[str]:
        candidates = [
            os.getenv("HERMES_HOME_DIR", "").strip(),
            os.getenv("HERMES_HOME", "").strip(),
            "/hermes_home",
            "/home/deploy/.hermes",
        ]
        for path in candidates:
            if path and os.path.isdir(path):
                return path
        return None

    @classmethod
    def _resolve_profile_name(cls, user) -> str:
        from shared.integrations_service import StaffIntegrationsService

        cfg = StaffIntegrationsService.get_public_config(user)
        hermes_cfg = cfg.get("hermes") or {}
        explicit = re.sub(
            r"[^a-z0-9_\-]",
            "",
            str(hermes_cfg.get("profile_name") or "").lower().strip(),
        )
        if explicit:
            return explicit
        return "programador" if getattr(user, "is_programmer", False) else "tatiana"

    @classmethod
    def _profile_base_url(cls, base_url: str, profile: str) -> str:
        if not profile or profile == "default":
            return base_url
        return f"{base_url}/p/{profile}"

    @classmethod
    def _build_headers(cls) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        api_key = cls._get_api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    @classmethod
    def _build_compact_notion_context(
        cls,
        user,
        notion_cfg: Dict[str, Any],
        user_query: str = "",
        large_context: bool = True,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """
        Builds a rich, high-signal Notion directory using the user's OWN saved
        Notion API key (combining mapped pages + live accessible Notion items including Wikis).
        Scales automatically for large-context models while remaining concise in compact mode.
        """
        from shared.integrations_service import StaffIntegrationsService
        from shared.notion_client import NotionClient

        token = StaffIntegrationsService.get_decrypted_secret(user, "notion_api_key")
        mapped_pages = [
            p
            for p in (notion_cfg.get("pages") or [])
            if isinstance(p, dict) and p.get("enabled", True)
        ]

        if not token:
            return (
                "NOTION STATUS: NOT CONNECTED (user has not saved a Notion Integration Secret yet).",
                [],
            )

        all_live_items: List[Dict[str, Any]] = []
        try:
            all_live_items = NotionClient.list_all_accessible_items(
                token=token,
                max_items=200,
                cache_key_user=user.username,
            )
        except Exception as e:
            logger.debug(f"[Hermes] Live Notion listing skipped: {e}")

        # Enforce user's selected Notion pages (all nested subpages inside selected pages are AUTOMATICALLY included!)
        selected_ids = StaffIntegrationsService.get_selected_notion_page_ids(notion_cfg)
        live_items = (
            NotionClient.filter_items_by_selected_roots(all_live_items, selected_ids)
            if selected_ids
            else all_live_items
        )

        ws_name = notion_cfg.get("workspace_name") or "Connected Notion Workspace"
        default_parent = notion_cfg.get("default_parent_page_id") or (
            mapped_pages[0].get("page_id")
            if mapped_pages
            else (live_items[0].get("page_id") if live_items else "")
        )

        scope_note = (
            f"Scoped to {len(selected_ids)} selected page(s) + all nested subpages automatically ({len(live_items)} accessible)"
            if selected_ids
            else f"All {len(live_items)} shared pages/databases accessible"
        )
        lines: List[str] = [
            f"NOTION STATUS: CONNECTED (Workspace: {ws_name} | {scope_note}).",
        ]
        if default_parent:
            lines.append(f"Default Parent Page ID for new pages: {default_parent}")

        max_mapped = 25 if large_context else 10
        max_ranked = 20 if large_context else 8
        if mapped_pages:
            lines.append(
                "Selected Pages (subpages inside these are automatically authorized):"
            )
            for p in mapped_pages[:max_mapped]:
                pid = p.get("page_id") or ""
                lines.append(
                    f"- [{p.get('category', 'general')}] {p.get('title', 'Untitled')} ({pid})"
                )

        query_words = [
            w for w in re.findall(r"[a-zA-Z0-9À-ÿ]{3,}", (user_query or "").lower())
        ]
        ranked: List[Dict[str, Any]] = []
        seen: set[str] = {str(p.get("page_id") or "") for p in mapped_pages}

        for it in live_items:
            pid = it.get("page_id", "")
            if pid in seen:
                continue
            title_l = (it.get("title") or "").lower()
            parent_l = (it.get("parent_title") or "").lower()
            if query_words and any(w in title_l or w in parent_l for w in query_words):
                ranked.append(it)
                seen.add(pid)
            if len(ranked) >= max_ranked:
                break
        for it in live_items:
            if len(ranked) >= max_ranked:
                break
            pid = it.get("page_id", "")
            if pid in seen:
                continue
            if it.get("is_wiki") or len(ranked) < max_ranked:
                ranked.append(it)
                seen.add(pid)

        if ranked:
            lines.append("Top Accessible Pages/Wikis:")
            for it in ranked[:max_ranked]:
                crumb = (
                    f"{it['parent_title']} > {it['title']}"
                    if it.get("parent_title")
                    else it["title"]
                )
                tag = "wiki" if it.get("is_wiki") else it.get("resource_type", "page")
                lines.append(f"- [{tag}] {crumb} ({it['page_id']})")

        # Smart pre-read: if user's message directly mentions a Notion page title (e.g. "IA Wiki"),
        # pre-fetch a generous excerpt so Hermes can create Tati_AI activities from it in 1 fast turn!
        q_lower = (user_query or "").lower()
        if q_lower and live_items:
            matched_item = None
            candidates = [
                it
                for it in live_items
                if len((it.get("title") or "").strip()) >= 4
                and (it.get("title") or "").strip().lower() in q_lower
            ]
            if candidates:
                candidates.sort(key=lambda x: len(x.get("title") or ""), reverse=True)
                matched_item = candidates[0]
            if matched_item:
                try:
                    page_data = NotionClient.read_page_content(
                        token=token,
                        page_id=matched_item["page_id"],
                        max_blocks=80 if large_context else 30,
                        include_subpages=True,
                        max_subpages=6 if large_context else 3,
                    )
                    if page_data.get("ok"):
                        excerpt_cap = 6000 if large_context else 1300
                        excerpt = str(page_data.get("text") or "")[:excerpt_cap]
                        child_pages = page_data.get("child_pages") or []
                        sub_hint = ""
                        if child_pages:
                            sub_list = ", ".join(
                                f"{cp.get('title')} ({cp.get('id')})"
                                for cp in child_pages[:15]
                            )
                            sub_hint = f"\nSubpages inside '{page_data.get('title')}': {sub_list}"
                        lines.append(
                            f"\nPRE-LOADED CONTENT OF REFERENCED NOTION PAGE '{page_data.get('title')}' "
                            f"(id: {matched_item['page_id']}):{sub_hint}\n{excerpt}"
                        )
                except Exception as pre_err:
                    logger.debug(
                        f"[Hermes] Pre-read referenced Notion page skipped: {pre_err}"
                    )

        return "\n".join(lines), live_items

    @classmethod
    def _build_platform_snapshot(cls, cfg: Dict[str, Any]) -> str:
        """Compact live snapshot of Tati_AI entities so Hermes has immediate situational awareness."""
        try:
            from django.contrib.auth import get_user_model
            from apps.activities.models import (
                DeveloperBugReport,
                Game,
                Module,
                NewsItem,
                StudentFeedback,
            )
            from apps.chat.models import CEFRSimulation, SimulationScenario

            User = get_user_model()
            stu_qs = User.objects.filter(role="student")
            stu_total = stu_qs.count()
            lvl_counts = {}
            for lvl in ("A1", "A2", "B1", "B2", "C1", "C2"):
                c = stu_qs.filter(level__iexact=lvl).count()
                if c:
                    lvl_counts[lvl] = c
            lvl_str = ", ".join(f"{k}:{v}" for k, v in lvl_counts.items()) or "none"
            h_cfg = cfg.get("hermes") or {}
            inst = h_cfg.get("instinct") or {}
            mcps = [
                m.get("name")
                for m in (h_cfg.get("mcp_servers") or [])
                if m.get("enabled", True)
            ]
            skills = [
                s.get("name")
                for s in (h_cfg.get("custom_skills") or [])
                if s.get("enabled", True)
            ]
            plugins = [
                p.get("name")
                for p in (h_cfg.get("plugins") or [])
                if p.get("enabled", True)
            ]
            inst_status = (
                f"CONNECTED ({inst.get('name', 'Instinct')} via {inst.get('protocol', 'auto')})"
                if inst.get("enabled") and inst.get("api_url")
                else "Not connected"
            )

            def _safe_cnt(qs) -> int:
                try:
                    return int(qs.count())
                except Exception:
                    return 0

            return (
                "LIVE TATI_AI PLATFORM SNAPSHOT:\n"
                f"- Students: {stu_total} total ({lvl_str})\n"
                f"- Content: {_safe_cnt(Module.objects.all())} flashcard decks, "
                f"{_safe_cnt(SimulationScenario.objects.all()) + _safe_cnt(CEFRSimulation.objects.all())} simulations, "
                f"{_safe_cnt(Game.objects.all())} games, {_safe_cnt(NewsItem.objects.all())} news, plus full Test-English (Grammar/Vocab/Reading/Listening) & Liveworksheets catalogs\n"
                f"- Pending Student Feedbacks: {_safe_cnt(StudentFeedback.objects.filter(status='pending'))} | "
                f"Open Bug Reports: {_safe_cnt(DeveloperBugReport.objects.filter(status__in=['open', 'in_progress']))}\n"
                f"- External Agent (Instinct): {inst_status}\n"
                f"- Configured MCP Servers: {', '.join(mcps) if mcps else 'built-in tati_ai MCP'} | "
                f"Custom Skills: {', '.join(skills) if skills else 'built-in Tati_AI skills'} | "
                f"Plugins: {', '.join(plugins) if plugins else 'none yet'}"
            )
        except Exception:
            return ""

    @classmethod
    def _build_hermes_system_prompt(
        cls,
        user,
        cfg: Dict[str, Any],
        notion_context: str,
        has_notion_token: bool,
        user_query: str = "",
    ) -> str:
        hermes_cfg = cfg.get("hermes") or {}
        large_ctx = str(hermes_cfg.get("context_mode") or "large").lower() != "compact"
        owner_name = cfg.get("account", {}).get("name") or user.username
        owner_role = cfg.get("account", {}).get("role") or (
            "programador" if getattr(user, "is_programmer", False) else "professor"
        )
        persona = str(hermes_cfg.get("persona_instructions") or "").strip()
        from shared.trail_agent_service import TrailAgentService

        trail_agent_cfg = (
            hermes_cfg.get("trail_agent")
            if isinstance(hermes_cfg.get("trail_agent"), dict)
            else {}
        )
        trail_agent_block = TrailAgentService.build_trail_agent_prompt_block(
            trail_agent_cfg
        )

        agent_display_name = str(
            trail_agent_cfg.get("agent_name") or "Taty's Agent"
        ).strip()
        parts = [
            f"You are Hermes Agent — operating as {agent_display_name} inside Tati_AI assisting {owner_name} "
            f"(role={owner_role}, profile={cls._resolve_profile_name(user)}, provider={hermes_cfg.get('provider')}, "
            f"model={hermes_cfg.get('model')}, channel={hermes_cfg.get('channel')}, context_mode={'large' if large_ctx else 'compact'}).",
            trail_agent_block,
            "YOUR PLATFORM ACCESS: You can inspect and filter activities by topic/CEFR level, audit and improve AI-generated CEFR Materials "
            "(while strictly preserving manual human edits), prepare Exam questions for Teacher Tatiana's verification and release, "
            "give real-time suggestions for Learning Trails (managed manually by Tatiana), detect inactive students, "
            "send REAL emails and/or in-app notifications to students via `tati_send_email` / `tati_send_student_message` / `tati_send_notification`, "
            "run 360-degree student performance diagnostics, generate Teacher Tatiana's monthly report, search ALL Google Drive & RAG materials via `tati_search_rag`, and read authorized Notion pages.",
            "STRICT DELIVERY TRUTHFULNESS RULE: NEVER claim that you sent an email or in-app notification unless you ACTUALLY called "
            "`tati_send_email`, `tati_send_student_message`, or `tati_send_notification` AND verified `ok=true` with `email_sent_count > 0` / `in_app_sent_count > 0` in the tool result! "
            "If the tool reports an error or opt-out, report that honestly. Always write student emails/notifications strictly following Tatiana's `tone_style` and the `taty_agent_communication` prompt.",
            "CRITICAL AUTHORIZATION & TOOL FORMAT FACT: You are ALREADY FULLY CONNECTED and AUTHORIZED to Tati_AI! "
            "For Tati_AI, Notion, and Skill actions inside Dashboard Chat, emit one or more plain-text "
            "[TATI_ACTION]{...}[/TATI_ACTION] blocks directly in your reply and Tati_AI executes them immediately and feeds results back to you "
            "(up to 5 multi-step hops per request!). NEVER ask the user to authorize Tati_AI or run `manage_connections`.",
            notion_context,
        ]
        snap = cls._build_platform_snapshot(cfg)
        if snap:
            parts.append(snap)

        # Give Hermes immediate visibility of recent existing Tati_AI flashcard decks AND pre-load full cards
        # if the user's message references a specific deck (turns a 2-step inspect+edit into 1 ultra-fast turn!)
        try:
            from apps.activities.models import Module

            deck_limit = 25 if large_ctx else 15
            recent_mods = list(
                Module.objects.all()
                .order_by("-created_at")
                .only("id", "title", "level", "levels", "flashcards", "is_published")[
                    :deck_limit
                ]
            )
            if recent_mods:
                deck_lines = [
                    "EXISTING TATI_AI FLASHCARD DECKS (editable directly via [TATI_ACTION] tati_update_flashcard_deck):"
                ]
                for m in recent_mods:
                    cnt = len(m.flashcards or [])
                    lvls_s = (
                        ",".join(m.levels)
                        if isinstance(m.levels, list) and m.levels
                        else (m.level or "ALL")
                    )
                    deck_lines.append(
                        f"- \"{m.title}\" (deck_id={m.id}, levels={lvls_s}, cards={cnt}, {'published' if m.is_published else 'draft'})"
                    )
                parts.append("\n".join(deck_lines))

                q_low = (user_query or "").strip().lower()
                if q_low:
                    q_tokens = set(re.findall(r"[a-zA-Z0-9]{3,}", q_low))
                    matched_mod = None
                    best_score = 0
                    for m in recent_mods:
                        t_low = (m.title or "").strip().lower()
                        if not t_low:
                            continue
                        if t_low in q_low or (
                            len(t_low) >= 6 and t_low.split(":")[0].strip() in q_low
                        ):
                            matched_mod = m
                            best_score = 999
                            break
                        t_tokens = set(re.findall(r"[a-zA-Z0-9]{3,}", t_low)) - {
                            "the",
                            "and",
                            "for",
                            "english",
                            "technical",
                            "system",
                        }
                        overlap = len(q_tokens & t_tokens)
                        if overlap >= 2 and overlap > best_score:
                            best_score = overlap
                            matched_mod = m
                    if (
                        matched_mod
                        and isinstance(matched_mod.flashcards, list)
                        and matched_mod.flashcards
                    ):
                        card_cap = 40 if large_ctx else 25
                        card_lines = [
                            f'PRE-LOADED CARDS OF REFERENCED DECK "{matched_mod.title}" (deck_id={matched_mod.id}, level={matched_mod.level}):',
                            'You ALREADY HAVE every card below! If asked to edit/improve this deck, emit ONE [TATI_ACTION]{"action":"tati_update_flashcard_deck","deck_id":"'
                            f'{matched_mod.id}","regenerate_images":true,"overwrite_images":true,"card_updates":[...]}}[/TATI_ACTION] block RIGHT NOW!',
                        ]
                        for c_idx, c in enumerate(matched_mod.flashcards[:card_cap]):
                            if not isinstance(c, dict):
                                continue
                            f_txt = str(c.get("front") or "")[:80]
                            e_txt = str(c.get("explanation") or c.get("back") or "")[
                                :160
                            ]
                            p_txt = str(c.get("image_prompt") or "")[:180]
                            card_lines.append(
                                f"- [{c_idx}] {f_txt} | exp: {e_txt} | prompt: {p_txt}"
                            )
                        parts.append("\n".join(card_lines))
        except Exception:
            pass
        if persona:
            parts.append(
                f"Staff Custom Instructions:\n{persona[:3500 if large_ctx else 300]}"
            )

        # Inject active Hermes-targeted custom skills & plugins directly into live Dashboard context
        active_h_skills = [
            s
            for s in (hermes_cfg.get("custom_skills") or [])
            if isinstance(s, dict)
            and s.get("enabled", True)
            and "hermes" in (s.get("target_agents") or ["hermes"])
        ]
        active_h_plugins = [
            p
            for p in (hermes_cfg.get("plugins") or [])
            if isinstance(p, dict)
            and p.get("enabled", True)
            and "hermes" in (p.get("target_agents") or ["hermes"])
        ]
        if active_h_skills:
            sk_lines = ["ACTIVE CUSTOM HERMES SKILLS:"]
            for s in active_h_skills[:12]:
                sk_lines.append(
                    f"- `{s['name']}` ({s.get('description', '')}): {str(s.get('content') or '')[:900 if large_ctx else 240]}"
                )
            parts.append("\n".join(sk_lines))
        if active_h_plugins:
            plg_lines = [
                "ACTIVE HERMES PLUGINS (invoke http_tool/webhook plugins via tati_run_plugin):"
            ]
            for p in active_h_plugins[:12]:
                extra = (
                    f" -> {p.get('method', 'POST')} {p.get('endpoint_url')}"
                    if p.get("plugin_type") in ("http_tool", "webhook")
                    else (
                        f" -> {str(p.get('instructions') or '')[:700]}"
                        if p.get("plugin_type") == "prompt_extension"
                        else f" -> package:{p.get('package_ref')}"
                    )
                )
                plg_lines.append(
                    f"- `{p['name']}` [{p.get('plugin_type')}] {p.get('description', '')}{extra}"
                )
            parts.append("\n".join(plg_lines))

        parts.append(
            "CRITICAL PEDAGOGICAL & PLATFORM RULES:\n"
            "1. NOTION SUBPAGES & SCOPE: Notion is the teacher's CONTENT SOURCE / KNOWLEDGE BASE. Use `notion_search`, `notion_list_subpages(page_id)`, and `notion_read_page(page_id, include_subpages=true)`. Only use `notion_create_page` when explicitly asked to write in Notion.\n"
            "2. ENGLISH-ONLY STUDENT CONTENT: ALL student-facing titles, descriptions, flashcard `front`, `explanation`, `distractors`, `image_prompt`, simulation `name`/`description`/`system_prompt`/`initial_message`, and learning trail `title`/`phases`/`steps` MUST be written in natural CEFR-aligned ENGLISH, even when staff writes in Portuguese!\n"
            '3. COLAB GPU (SDXL 1.0) `image_prompt`: NEVER put Markdown images (`![...](...)`), HTML `<img>`, or URLs in `explanation`/`back`/`image_url`. Set `"generate_images": true` (or `"regenerate_images": true, "overwrite_images": true`). Write concrete text-free English visual scenes (bright lifestyle photography for concrete terms; clean isometric 3D editorial visual metaphors with zero text/letters/numbers/terminals/charts for abstract/technical concepts).\n'
            '4. SAFETY & CONTROL: Default new student-facing creations to draft/locked (`"is_published": false`, `"is_unlocked_for_student": false`) UNLESS the user explicitly asks to publish/unlock right now. Never touch financial/payment data and never change a student\'s CEFR level autonomously. You CAN run up to 10 `[TATI_ACTION]` blocks per reply and chain up to 5 multi-step tool hops automatically.\n'
            '5. MULTI-LEVEL SUPPORT: When asked for ONE resource spanning multiple CEFR levels (e.g. A1, A2 e B1), ALWAYS pass `"levels":["A1","A2","B1"]`.\n\n'
            "COMPLETE ACTION CATALOG — emit [TATI_ACTION]{...}[/TATI_ACTION]:\n"
            "- **Activities & Topics Filtering**:\n"
            '  * List/filter ALL activities: {"action":"tati_list_activities","level":"A2","levels":["A2","B1"],"category":"grammar|vocabulary|reading|listening|worksheets|flashcards|simulations|games|news|podcasts|musics|cefr_references|rag_materials|all","topic":"past simple","status":"all|published|draft","limit":60}\n'
            '  * Group topics by CEFR level: {"action":"tati_list_topics_by_level","levels":["A1","A2","B1"],"category":"grammar","topic":"optional keyword","limit_per_level":30}\n'
            '  * Compact catalog: {"action":"tati_get_catalog","level":"ALL"}\n'
            "- **Student Performance & Platform Analytics**:\n"
            '  * Deep 360° student analysis (scores, weakest/strongest areas, real grammar errors, pronunciation, vocab, exams, trail, memory): {"action":"tati_analyze_student_performance","username":"<username or name>"}\n'
            '  * Global class/platform overview (KPIs, level distribution, difficulties, inactive students): {"action":"tati_get_platform_overview"}\n'
            "  * List students / context / notes: tati_list_students(level,search) | tati_get_student_context(username) | tati_update_student_notes(username,custom_prompt,study_goals)\n"
            "- **Flashcards, Simulations, Games, News, Podcasts & Publishing**:\n"
            "  * Flashcards: tati_list_flashcard_decks(level,search) | tati_get_flashcard_deck(deck_id,title) | tati_create_flashcard_deck(title,levels,description,is_published,generate_images,cards) | tati_update_flashcard_deck(deck_id,title,new_title,levels,is_published,card_updates,cards,regenerate_images,overwrite_images) | tati_regenerate_deck_images(deck_id,title,overwrite) | tati_delete_flashcard_deck(deck_id,title)\n"
            "  * Simulations: tati_create_simulation(name,description,levels,system_prompt,initial_message,emoji,is_published) | tati_update_simulation(id,title,new_title,description,levels,is_published) | tati_delete_simulation(id,title)\n"
            "  * Games / News / Podcasts / Publish: tati_create_game(title,wordwall_url,description,levels,is_published) | tati_update_game(...) | tati_delete_game(...) | tati_create_news(title,url,description,levels,is_published) | tati_update_news(...) | tati_delete_news(...) | tati_create_podcast(title,url,level,description,category) | tati_publish_material(type,id,title,is_published)\n"
            "- **Learning Trails, Monthly Evaluations, Monthly Report, Exams, RAG, Feedbacks, Bugs, Notifications & AI Prompts**:\n"
            "  * Learning Trails & Guidance: tati_get_next_trail_activity(username) | tati_add_trail_activities(username,steps,phase_id,phase_number,create_new_phase) [USE THIS to ADD activities without wiping existing phases!] | tati_restore_student_trail(username,version_index,list_only) [Undo/restore previous trail snapshots!] | tati_propose_learning_trail(username,levels,title,teacher_notes,is_unlocked_for_student,mode='merge|append_steps|append_phase|replace',phases) | tati_get_student_trail(username) | tati_toggle_student_trail_lock(username,is_unlocked_for_student)\n"
            "  * Inactive Students & Monthly Evaluations/Report: tati_list_inactive_students(days,levels) | tati_record_monthly_evaluation(username,month,score,summary,strengths,blockers,friendly_feedback,recommend_level_review,recommended_target_level,adjust_trail_steps) | tati_list_monthly_evaluations(username,month) | tati_generate_monthly_teacher_report(month,levels,inactivity_days)\n"
            "  * Exams: tati_list_exams(username,level,status) | tati_generate_student_exam(username)\n"
            "  * RAG Knowledge Base: tati_search_rag(query,top_k) | tati_create_rag_material(title,content,level,notes)\n"
            "  * Feedbacks & Bugs: tati_list_feedbacks(level,area,student,status) | tati_reply_feedback(feedback_id,reply,status) | tati_list_bug_reports(status) | tati_update_bug_report(bug_id,status)\n"
            "  * Notifications: tati_send_notification(username,levels,title,body,category,url,send_push)\n"
            "  * WhatsApp & PDF Documents (YOU HAVE NATIVE PDF GENERATION!): "
            "tati_list_whatsapp_allowed_groups() | tati_list_whatsapp_templates_and_schedules() | "
            "tati_read_uploaded_file(file_path) | "
            "tati_export_activities_catalog_pdf(categories,levels,title,filename,send_whatsapp,target_type,phone,group_name,student_username) | "
            "tati_generate_pdf_document(title,filename,sections,markdown_content) | "
            'tati_send_whatsapp_message(target_type="group|student|phone",group_name,student_username,phone,message,template_slug,file_path,file_name,attach_activity_card,activity_type,activity_title) | '
            "tati_manage_whatsapp_schedule(name,day_of_month,send_time,target_type,target_group_name,move_weekend_to_next_business_day)\n"
            "    (IMPORTANT: For listing/exporting ALL Grammar, Reading, Listening & Vocabulary activities by CEFR level to PDF/WhatsApp, "
            "ALWAYS call `tati_export_activities_catalog_pdf(send_whatsapp=True, ...)` directly so 100% of real activities are included with ZERO omissions! "
            "NEVER pass `/opt/data/...` or spillover `.txt` paths as `file_path`!)\n"
            "  * Live AI Prompts: tati_list_prompts(search) | tati_get_prompt(name) | tati_update_prompt(name,content)\n"
            "- **MCP Servers, Custom Skills, Plugins & Instinct External Agent**:\n"
            '  * MCP, Skills & Plugins (assignable to `["hermes","instinct","teacher_tati"]`): tati_list_mcps() | tati_manage_mcp(operation="list|upsert|delete",name,transport,url,command,args,headers,env,target_agents) | tati_manage_skill(operation="list|upsert|delete",name,description,content,target_agents,enabled) | tati_manage_plugin(operation="list|upsert|delete",name,plugin_type="http_tool|webhook|prompt_extension|hermes_package",description,endpoint_url,method,headers,package_ref,instructions,target_agents,enabled) | tati_run_plugin(name,payload,query_params)\n'
            '  * Instinct Agent Delegation: {"action":"instinct_delegate","task":"<task for Instinct agent>","tool":"optional_mcp_tool","arguments":{}}\n'
            "- **Notion Tools**: notion_search(query) | notion_list_subpages(page_id,title) | notion_read_page(page_id,title,include_subpages) | notion_create_page(parent_page_id,title,markdown) | notion_append_blocks(page_id,markdown)\n"
            "Reply clearly and helpfully in the user's language (Portuguese or English)."
        )

        return "\n".join(parts)

    @classmethod
    def _execute_notion_action(
        cls,
        user,
        token: str,
        notion_cfg: Dict[str, Any],
        action_obj: Dict[str, Any],
        live_items: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        from shared.notion_client import NotionClient

        act = str(action_obj.get("action") or "").strip().lower()
        if act == "create_page":
            parent_id = str(action_obj.get("parent_page_id") or "").strip()
            parent_type = str(action_obj.get("parent_type") or "page_id").strip()
            if not parent_id:
                parent_id = str(notion_cfg.get("default_parent_page_id") or "").strip()
            if not parent_id:
                mapped = [
                    p
                    for p in (notion_cfg.get("pages") or [])
                    if isinstance(p, dict) and p.get("page_id")
                ]
                if mapped:
                    parent_id = str(mapped[0]["page_id"])
                    parent_type = (
                        "database_id"
                        if mapped[0].get("resource_type") == "database"
                        else "page_id"
                    )
                elif live_items:
                    parent_id = str(live_items[0]["page_id"])
                    parent_type = (
                        "database_id"
                        if live_items[0].get("resource_type") == "database"
                        else "page_id"
                    )
            return NotionClient.create_page(
                token=token,
                parent_page_id=parent_id,
                title=str(action_obj.get("title") or "Untitled from Hermes"),
                markdown_content=str(
                    action_obj.get("markdown") or action_obj.get("content") or ""
                ),
                parent_type=parent_type,
                cache_key_user=user.username,
            )

        if act == "append_blocks":
            return NotionClient.append_blocks(
                token=token,
                page_id=str(action_obj.get("page_id") or ""),
                markdown_content=str(
                    action_obj.get("markdown") or action_obj.get("content") or ""
                ),
            )

        if act == "read_page":
            return NotionClient.read_page_content(
                token=token,
                page_id=str(action_obj.get("page_id") or ""),
            )

        if act == "search_pages":
            q = str(action_obj.get("query") or "").strip()
            found = NotionClient.list_all_accessible_items(
                token=token, max_items=50, query=q
            )
            return {
                "ok": True,
                "action": "search_pages",
                "query": q,
                "count": len(found),
                "results": [
                    {
                        "page_id": it["page_id"],
                        "title": it["title"],
                        "parent_title": it.get("parent_title", ""),
                        "resource_type": it.get("resource_type", "page"),
                        "is_wiki": it.get("is_wiki", False),
                        "url": it.get("url", ""),
                    }
                    for it in found[:20]
                ],
            }

        return {"ok": False, "error": f"Unknown Notion action: {act}"}

    @classmethod
    def get_slash_commands(cls) -> List[Dict[str, str]]:
        return HERMES_SLASH_COMMANDS

    @classmethod
    def get_status(cls, user, force_refresh: bool = False) -> Dict[str, Any]:
        from shared.cache import sync_cache_get, sync_cache_set
        from shared.integrations_service import StaffIntegrationsService
        from shared.notion_client import NotionClient

        uname_low = str(getattr(user, "username", "") or "").strip().lower()
        cache_key = f"hermes_status_{uname_low}" if uname_low else ""
        if not force_refresh and cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, dict):
                return cached

        cfg = StaffIntegrationsService.get_public_config(user)
        hermes_cfg = cfg.get("hermes") or {}
        notion_cfg = cfg.get("notion") or {}
        profile = cls._resolve_profile_name(user)
        base_url = cls._get_api_base_url()
        hermes_home = cls._get_hermes_home()

        notion_live_count = len(notion_cfg.get("pages") or [])
        token = StaffIntegrationsService.get_decrypted_secret(user, "notion_api_key")
        if token:
            try:
                all_live_items = NotionClient.list_all_accessible_items(
                    token=token, max_items=200, cache_key_user=user.username
                )
                sel_ids = StaffIntegrationsService.get_selected_notion_page_ids(
                    notion_cfg
                )
                scoped_items = (
                    NotionClient.filter_items_by_selected_roots(all_live_items, sel_ids)
                    if sel_ids
                    else all_live_items
                )
                notion_live_count = len(scoped_items)
            except Exception:
                pass

        tati_api_url = (
            (os.getenv("API_URL") or "http://backend:8000").strip().rstrip("/")
        )
        instinct_cfg = hermes_cfg.get("instinct") or {}
        mcp_servers_list = hermes_cfg.get("mcp_servers") or []
        custom_skills_list = hermes_cfg.get("custom_skills") or []
        plugins_list = hermes_cfg.get("plugins") or []

        result: Dict[str, Any] = {
            "profile": profile,
            "account_scope": cfg.get("account", {}).get("scope"),
            "configured_provider": hermes_cfg.get("provider") or "openrouter",
            "configured_model": hermes_cfg.get("model") or "google/gemini-2.5-flash",
            "channel": hermes_cfg.get("channel") or "dashboard",
            "context_mode": hermes_cfg.get("context_mode") or "large",
            "max_context_turns": int(hermes_cfg.get("max_context_turns") or 20),
            "ai_key_configured": bool(hermes_cfg.get("ai_api_key_configured")),
            "notion_configured": bool(notion_cfg.get("api_key_configured")),
            "notion_pages_count": len(notion_cfg.get("pages") or []),
            "notion_accessible_count": notion_live_count,
            "tati_mcp_endpoint": f"{tati_api_url}/dashboard/config/hermes/mcp",
            "enable_tati_mcp": bool(hermes_cfg.get("enable_tati_mcp", True)),
            "mcp_servers_count": len(
                [m for m in mcp_servers_list if m.get("enabled", True)]
            ),
            "custom_skills_count": len(
                [s for s in custom_skills_list if s.get("enabled", True)]
            ),
            "plugins_count": len([p for p in plugins_list if p.get("enabled", True)]),
            "builtin_skills_count": 5,
            "instinct_enabled": bool(
                instinct_cfg.get("enabled") and instinct_cfg.get("api_url")
            ),
            "instinct_name": str(instinct_cfg.get("name") or "Instinct"),
            "instinct_protocol": str(instinct_cfg.get("protocol") or "auto"),
            "hermes_api_configured": bool(base_url),
            "hermes_home_accessible": bool(hermes_home),
            "gateway_online": False,
            "gateway_status": "not_configured" if not base_url else "offline",
            "active_model": hermes_cfg.get("model") or "",
            "sessions": [],
            "jobs": [],
            "commands": HERMES_SLASH_COMMANDS,
            "last_synced_at": hermes_cfg.get("last_synced_at"),
            "detail": "",
        }

        if not base_url:
            result["detail"] = (
                "Set HERMES_API_URL (and optional HERMES_API_KEY) in the VPS environment "
                "pointing to Hermes api_server (port 8642) to enable live status and Dashboard chat."
            )
            if cache_key:
                sync_cache_set(cache_key, result, ttl=30)
            return result

        headers = cls._build_headers()
        profile_url = cls._profile_base_url(base_url, profile)

        try:
            with httpx.Client(timeout=5.0) as client:
                health_res = client.get(
                    f"{profile_url}/health/detailed", headers=headers
                )
                if (
                    health_res.status_code in (401, 403, 404)
                    and profile_url != base_url
                ):
                    health_res = client.get(
                        f"{base_url}/health/detailed", headers=headers
                    )
                if health_res.status_code == 404:
                    health_res = client.get(f"{base_url}/health", headers=headers)

                if health_res.status_code == 200:
                    result["gateway_online"] = True
                    result["gateway_status"] = "online"
                    try:
                        hdata = health_res.json()
                        if isinstance(hdata, dict):
                            result["active_model"] = (
                                hdata.get("model")
                                or hdata.get("default_model")
                                or result["active_model"]
                            )
                            result["gateway_details"] = {
                                k: v
                                for k, v in hdata.items()
                                if k not in ("api_key", "token", "secret")
                            }
                    except Exception:
                        pass
                else:
                    result["gateway_status"] = f"http_{health_res.status_code}"
                    result["detail"] = (
                        f"Hermes API responded with status {health_res.status_code}."
                    )

                if result["gateway_online"]:
                    try:
                        s_res = client.get(
                            f"{profile_url}/api/sessions", headers=headers
                        )
                        if (
                            s_res.status_code in (401, 403, 404)
                            and profile_url != base_url
                        ):
                            s_res = client.get(
                                f"{base_url}/api/sessions", headers=headers
                            )
                        if s_res.status_code == 200:
                            s_json = s_res.json()
                            raw_sessions = (
                                s_json
                                if isinstance(s_json, list)
                                else (
                                    s_json.get("sessions") or s_json.get("data") or []
                                )
                            )
                            deleted_set = cls._get_deleted_sessions_set(user)
                            cleaned_sessions = []
                            for s in raw_sessions[:40]:
                                if not isinstance(s, dict):
                                    continue
                                if s.get("hidden") or s.get("is_internal_child"):
                                    continue
                                sid_str = str(s.get("id") or "")
                                if not sid_str or sid_str in deleted_set:
                                    continue
                                cleaned_sessions.append(
                                    {
                                        "id": sid_str,
                                        "title": str(
                                            s.get("title")
                                            or s.get("preview")
                                            or sid_str
                                            or "Session"
                                        )[:120],
                                        "preview": str(s.get("preview") or "")[:140],
                                        "source": str(
                                            s.get("source")
                                            or s.get("platform")
                                            or "api_server"
                                        ),
                                        "platform": str(
                                            s.get("platform")
                                            or s.get("source")
                                            or "api_server"
                                        ),
                                        "model": str(s.get("model") or ""),
                                        "message_count": int(
                                            s.get("message_count") or 0
                                        ),
                                        "started_at": s.get("started_at"),
                                        "last_active": s.get("last_active"),
                                    }
                                )
                                if len(cleaned_sessions) >= 25:
                                    break
                            result["sessions"] = cleaned_sessions
                    except Exception:
                        pass

                    try:
                        j_res = client.get(f"{profile_url}/api/jobs", headers=headers)
                        if (
                            j_res.status_code in (401, 403, 404)
                            and profile_url != base_url
                        ):
                            j_res = client.get(f"{base_url}/api/jobs", headers=headers)
                        if j_res.status_code == 200:
                            j_json = j_res.json()
                            raw_jobs = (
                                j_json
                                if isinstance(j_json, list)
                                else (j_json.get("jobs") or j_json.get("data") or [])
                            )
                            result["jobs"] = raw_jobs[:20]
                    except Exception:
                        pass
        except httpx.ConnectError:
            result["gateway_status"] = "offline"
            result["detail"] = (
                f"Could not reach Hermes API at {base_url}. Make sure hermes gateway is running."
            )
        except httpx.TimeoutException:
            result["gateway_status"] = "timeout"
            result["detail"] = f"Timed out contacting Hermes API at {base_url}."
        except Exception as e:
            result["gateway_status"] = "error"
            result["detail"] = str(e)

        if cache_key:
            sync_cache_set(
                cache_key, result, ttl=45 if result["gateway_online"] else 15
            )
        return result

    @classmethod
    def get_session_detail(cls, user, session_id: str) -> Dict[str, Any]:
        """
        Fetches metadata + full readable message history of a persisted Hermes session
        so the user can click any item in 'Recent Hermes Sessions', view its messages,
        and continue conversing inside it.
        """
        clean_id = str(session_id or "").strip()
        if not clean_id:
            raise ValueError("session_id is required.")

        base_url = cls._get_api_base_url()
        if not base_url:
            return {
                "ok": False,
                "session_id": clean_id,
                "messages": [],
                "error": "HERMES_API_URL is not configured.",
            }

        profile = cls._resolve_profile_name(user)
        profile_url = cls._profile_base_url(base_url, profile)
        headers = cls._build_headers()

        meta: Dict[str, Any] = {"id": clean_id, "title": clean_id}
        messages: List[Dict[str, Any]] = []

        try:
            with httpx.Client(timeout=10.0) as client:
                m_res = client.get(
                    f"{profile_url}/api/sessions/{clean_id}", headers=headers
                )
                if m_res.status_code in (401, 403, 404) and profile_url != base_url:
                    m_res = client.get(
                        f"{base_url}/api/sessions/{clean_id}", headers=headers
                    )
                if m_res.status_code == 200:
                    m_data = m_res.json()
                    if isinstance(m_data, dict):
                        raw_meta = (
                            m_data.get("session")
                            if isinstance(m_data.get("session"), dict)
                            else m_data
                        )
                        meta = {
                            "id": str(raw_meta.get("id") or clean_id),
                            "title": str(
                                raw_meta.get("title")
                                or raw_meta.get("preview")
                                or clean_id
                            )[:140],
                            "source": str(
                                raw_meta.get("source")
                                or raw_meta.get("platform")
                                or "api_server"
                            ),
                            "model": str(raw_meta.get("model") or ""),
                            "message_count": int(raw_meta.get("message_count") or 0),
                            "started_at": raw_meta.get("started_at"),
                            "last_active": raw_meta.get("last_active"),
                        }

                msgs_res = client.get(
                    f"{profile_url}/api/sessions/{clean_id}/messages", headers=headers
                )
                if msgs_res.status_code in (401, 403, 404) and profile_url != base_url:
                    msgs_res = client.get(
                        f"{base_url}/api/sessions/{clean_id}/messages", headers=headers
                    )
                if msgs_res.status_code == 200:
                    raw_payload = msgs_res.json()
                    raw_msgs = (
                        raw_payload
                        if isinstance(raw_payload, list)
                        else (
                            raw_payload.get("messages") or raw_payload.get("data") or []
                        )
                    )
                    for idx, item in enumerate(raw_msgs):
                        if not isinstance(item, dict):
                            continue
                        role = str(item.get("role") or "").strip().lower()
                        if role not in ("user", "assistant"):
                            continue
                        content = item.get("content")
                        if isinstance(content, list):
                            text_parts = [
                                str(part.get("text") or "")
                                for part in content
                                if isinstance(part, dict) and part.get("text")
                            ]
                            content_str = "\n".join(text_parts).strip()
                        else:
                            content_str = str(content or "").strip()
                        # Hide internal action tags and synthetic tool retrieval turns
                        if (
                            content_str.startswith("Retrieved tool data:")
                            or content_str.startswith("Retrieved Tati_AI tool data:")
                            or content_str == "Now complete my request."
                        ):
                            continue
                        content_str = _ACTION_TAG_RE.sub("", content_str).strip()
                        if not content_str:
                            continue
                        messages.append(
                            {
                                "id": str(item.get("id") or f"{clean_id}_{idx}"),
                                "role": role,
                                "content": content_str,
                                "created_at": item.get("timestamp")
                                or item.get("created_at")
                                or "",
                                "status": "ok",
                            }
                        )
                elif msgs_res.status_code == 404:
                    return {
                        "ok": False,
                        "session_id": clean_id,
                        "messages": [],
                        "error": "Session not found.",
                    }
        except Exception as exc:
            logger.warning(f"[Hermes] Error fetching session {clean_id}: {exc}")
            return {
                "ok": False,
                "session_id": clean_id,
                "messages": [],
                "error": str(exc),
            }

        return {
            "ok": True,
            "session": meta,
            "session_id": clean_id,
            "messages": messages,
            "count": len(messages),
        }

    @classmethod
    def create_session(cls, user, title: str = "") -> Dict[str, Any]:
        """Creates a new clean Hermes session on api_server (or falls back to fresh local session ID)."""
        from shared.cache import invalidate_staff_config_cache

        base_url = cls._get_api_base_url()
        profile = cls._resolve_profile_name(user)
        headers = cls._build_headers()
        clean_title = (title or "").strip()[:120]
        created_id = ""

        if base_url:
            profile_url = cls._profile_base_url(base_url, profile)
            body: Dict[str, Any] = {}
            if clean_title:
                body["title"] = clean_title
            try:
                with httpx.Client(timeout=6.0) as client:
                    res = client.post(
                        f"{profile_url}/api/sessions", headers=headers, json=body
                    )
                    if res.status_code in (401, 403, 404) and profile_url != base_url:
                        res = client.post(
                            f"{base_url}/api/sessions", headers=headers, json=body
                        )
                    if res.status_code == 400 and body.get("title"):
                        # Hermes v0.23 enforces unique session titles (TitleConflict) -> retry with unique suffix
                        import uuid as _uuid

                        retry_body = {
                            "title": f"{clean_title[:68]} ({_uuid.uuid4().hex[:4]})"
                        }
                        res = client.post(
                            f"{profile_url}/api/sessions",
                            headers=headers,
                            json=retry_body,
                        )
                        if (
                            res.status_code in (401, 403, 404)
                            and profile_url != base_url
                        ):
                            res = client.post(
                                f"{base_url}/api/sessions",
                                headers=headers,
                                json=retry_body,
                            )
                        if res.status_code == 400:
                            res = client.post(
                                f"{profile_url}/api/sessions", headers=headers, json={}
                            )
                            if (
                                res.status_code in (401, 403, 404)
                                and profile_url != base_url
                            ):
                                res = client.post(
                                    f"{base_url}/api/sessions", headers=headers, json={}
                                )
                    if res.status_code in (200, 201):
                        data = res.json()
                        if isinstance(data, dict):
                            sess_obj = (
                                data.get("session")
                                if isinstance(data.get("session"), dict)
                                else {}
                            )
                            created_id = str(
                                data.get("id")
                                or data.get("session_id")
                                or sess_obj.get("id")
                                or ""
                            )
            except Exception as exc:
                logger.debug(f"[Hermes] Remote session creation skipped: {exc}")

        from shared.integrations_service import StaffIntegrationsService

        StaffIntegrationsService.set_hermes_active_session_id(user, created_id or None)
        invalidate_staff_config_cache(getattr(user, "username", None))
        return {
            "ok": True,
            "session_id": created_id or None,
            "title": clean_title or "New Hermes Session",
            "messages": [],
        }

    @classmethod
    def _deleted_sessions_cache_key(cls, user) -> str:
        uname = str(getattr(user, "username", "") or "staff").strip().lower()
        return f"tati:hermes:deleted_sessions:{uname}"

    @classmethod
    def _get_deleted_sessions_set(cls, user) -> set[str]:
        from shared.cache import sync_cache_get

        raw = sync_cache_get(cls._deleted_sessions_cache_key(user))
        if isinstance(raw, list):
            return {str(x) for x in raw if x}
        return set()

    @classmethod
    def _mark_session_deleted_in_cache(cls, user, session_id: str) -> None:
        from shared.cache import sync_cache_set

        existing = cls._get_deleted_sessions_set(user)
        existing.add(str(session_id))
        # Cap to last 200 deleted IDs, persisted 14 days
        sync_cache_set(
            cls._deleted_sessions_cache_key(user), list(existing)[-200:], ttl=86400 * 14
        )

    @classmethod
    def _force_delete_session_in_sqlite(cls, profile: str, session_id: str) -> bool:
        """
        Fallback for Hermes api_server v0.23+ bug where orphaned/timed-out sessions raise
        HTTP 500 `UnknownExecution: unknown_execution` on DELETE (refuse_guarded=True).
        Safely deletes the session row + related rows from the mounted Hermes SQLite state.db.
        """
        import sqlite3

        hermes_home = cls._get_hermes_home()
        if not hermes_home:
            return False

        candidates = [os.path.join(hermes_home, "state.db")]
        if profile and profile != "default":
            candidates.insert(
                0, os.path.join(hermes_home, "profiles", profile, "state.db")
            )

        removed_any = False
        for db_path in candidates:
            if not os.path.isfile(db_path):
                continue
            try:
                conn = sqlite3.connect(db_path, timeout=5.0)
                try:
                    cur = conn.cursor()
                    cur.execute("PRAGMA busy_timeout = 5000;")
                    tables = {
                        r[0]
                        for r in cur.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                    # Delete dependent rows keyed by session_id or target_session_id across Hermes SQLite tables
                    # (satisfies `sessions_runtime_ledger_delete_guard` cleanly without altering schema/triggers)
                    for tbl in (
                        "messages",
                        "session_model_usage",
                        "session_admissions",
                        "worker_executions",
                        "worker_receipts",
                        "session_turn_leases",
                        "compression_locks",
                        "conversation_generations",
                        "async_delegations",
                        "resumable_subagents",
                        "delivery_obligations",
                    ):
                        if tbl in tables:
                            try:
                                cols = {
                                    c[1]
                                    for c in cur.execute(
                                        f"PRAGMA table_info({tbl})"
                                    ).fetchall()
                                }
                                for col_name in ("session_id", "target_session_id"):
                                    if col_name in cols:
                                        cur.execute(
                                            f"DELETE FROM {tbl} WHERE {col_name} = ?",
                                            (session_id,),
                                        )
                            except Exception:
                                pass
                    if "sessions" in tables:
                        cur.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
                        if cur.rowcount and cur.rowcount > 0:
                            removed_any = True
                    conn.commit()
                finally:
                    conn.close()
            except Exception as sql_err:
                logger.warning(
                    f"[Hermes] SQLite fallback delete failed on {db_path} for '{session_id}': {sql_err}"
                )

        # Clean any transcript files on disk for this session_id
        for sess_dir in (
            os.path.join(hermes_home, "sessions"),
            (
                os.path.join(hermes_home, "profiles", profile, "sessions")
                if profile and profile != "default"
                else ""
            ),
        ):
            if sess_dir and os.path.isdir(sess_dir):
                for fname in os.listdir(sess_dir):
                    if session_id in fname:
                        try:
                            os.remove(os.path.join(sess_dir, fname))
                            removed_any = True
                        except OSError:
                            pass

        return removed_any

    @classmethod
    def delete_session(cls, user, session_id: str) -> Dict[str, Any]:
        """
        Deletes a persisted Hermes session from api_server.
        Automatically falls back to safe SQLite cleanup if Hermes api_server rejects
        an orphaned/timed-out session with HTTP 500 (UnknownExecution), and records the ID
        so deleted sessions never reappear from stale cache.
        """
        from shared.cache import invalidate_staff_config_cache

        clean_id = str(session_id or "").strip()
        if not clean_id:
            raise ValueError("session_id is required.")
        base_url = cls._get_api_base_url()
        if not base_url:
            return {"ok": False, "error": "HERMES_API_URL is not configured."}

        profile = cls._resolve_profile_name(user)
        profile_url = cls._profile_base_url(base_url, profile)
        headers = cls._build_headers()

        ok = False
        api_err = ""
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.delete(
                    f"{profile_url}/api/sessions/{clean_id}", headers=headers
                )
                if res.status_code in (401, 403, 404) and profile_url != base_url:
                    res = client.delete(
                        f"{base_url}/api/sessions/{clean_id}", headers=headers
                    )
                if res.status_code in (200, 204, 404):
                    ok = True
                else:
                    api_err = f"HTTP {res.status_code}"
        except Exception as exc:
            api_err = str(exc)

        # Fallback: clean orphaned/guarded session directly in mounted state.db
        if not ok:
            if cls._force_delete_session_in_sqlite(profile, clean_id):
                ok = True
                logger.info(
                    f"[Hermes] Deleted guarded/orphaned session '{clean_id}' via SQLite fallback (api error was: {api_err})."
                )

        if ok:
            cls._mark_session_deleted_in_cache(user, clean_id)
            from shared.integrations_service import StaffIntegrationsService

            if StaffIntegrationsService.get_hermes_active_session_id(user) == clean_id:
                StaffIntegrationsService.set_hermes_active_session_id(user, None)
        invalidate_staff_config_cache(getattr(user, "username", None))
        if not ok:
            return {
                "ok": False,
                "deleted": clean_id,
                "error": f"Could not delete Hermes session ({api_err}).",
            }
        return {"ok": True, "deleted": clean_id}

    @classmethod
    def sync_profile_to_hermes(cls, user) -> Dict[str, Any]:
        """
        Writes the authenticated user's isolated Hermes profile files
        (.env secrets and TATI_CONTEXT.md with Notion pages map)
        when HERMES_HOME_DIR is mounted/accessible, and records last_synced_at.
        """
        from shared.integrations_service import StaffIntegrationsService

        cfg = StaffIntegrationsService.get_public_config(user)
        hermes_cfg = cfg.get("hermes") or {}
        notion_cfg = cfg.get("notion") or {}
        profile = cls._resolve_profile_name(user)
        provider_id = hermes_cfg.get("provider") or "openrouter"
        provider_info = get_provider_info(provider_id)
        model_id = hermes_cfg.get("model") or (
            provider_info["models"][0] if provider_info["models"] else ""
        )
        channel = hermes_cfg.get("channel") or "dashboard"

        hermes_home = cls._get_hermes_home()
        now_iso = datetime.now(timezone.utc).isoformat()

        if not hermes_home:
            return {
                "ok": True,
                "synced_to_disk": False,
                "profile": profile,
                "synced_at": now_iso,
                "message": (
                    f"Configuration saved for profile '{profile}'. "
                    "Mount /home/deploy/.hermes as HERMES_HOME_DIR on the VPS container to enable automatic disk sync."
                ),
            }

        profile_dir = (
            hermes_home
            if profile == "default"
            else os.path.join(hermes_home, "profiles", profile)
        )
        os.makedirs(profile_dir, exist_ok=True)

        env_path = os.path.join(profile_dir, ".env")
        existing_lines: List[str] = []
        if os.path.exists(env_path):
            try:
                with open(env_path, "r", encoding="utf-8") as f:
                    existing_lines = f.read().splitlines()
            except Exception:
                existing_lines = []

        updates: Dict[str, str] = {}
        ai_key = StaffIntegrationsService.get_decrypted_secret(
            user, "hermes_ai_api_key"
        )
        if ai_key:
            updates[provider_info["env_var"]] = ai_key
            if provider_id == "gemini":
                updates["GOOGLE_API_KEY"] = ai_key
            if provider_id == "custom" and hermes_cfg.get("custom_base_url"):
                updates["OPENAI_BASE_URL"] = str(hermes_cfg["custom_base_url"]).strip()
        else:
            # Inherit server default Gemini/OpenRouter key if user hasn't added a personal key yet
            for env_fallback in (
                "GEMINI_API_KEY",
                "GOOGLE_API_KEY",
                "OPENROUTER_API_KEY",
                "GROQ_API_KEY",
            ):
                srv_val = (os.getenv(env_fallback) or "").strip()
                if srv_val:
                    updates[env_fallback] = srv_val

        notion_key = StaffIntegrationsService.get_decrypted_secret(
            user, "notion_api_key"
        )
        if notion_key and hermes_cfg.get("sync_notion_to_hermes", True):
            updates["NOTION_API_KEY"] = notion_key
            updates["NOTION_TOKEN"] = notion_key

        tg_cfg = hermes_cfg.get("telegram") or {}
        tg_released = bool(tg_cfg.get("release_enabled", False))
        tg_token = StaffIntegrationsService.get_decrypted_secret(
            user, "telegram_bot_token"
        )
        if tg_released and channel in ("telegram", "both") and tg_token:
            updates["TELEGRAM_BOT_TOKEN"] = tg_token
        if tg_released and channel in ("telegram", "both") and tg_cfg.get("chat_id"):
            updates["TELEGRAM_HOME_CHANNEL"] = str(tg_cfg["chat_id"]).strip()
            updates["TELEGRAM_ALLOWED_USERS"] = str(
                tg_cfg.get("allowed_users") or tg_cfg["chat_id"]
            ).strip()
        updates["WHATSAPP_ENABLED"] = "false"
        gateway_api_key = cls._get_api_key()
        if gateway_api_key:
            # Hermes v0.23 requires profile-scoped API_SERVER_KEY inside profiles/<name>/.env
            # once the profile directory exists, otherwise /p/<profile>/* rejects with HTTP 401!
            updates["API_SERVER_KEY"] = gateway_api_key
            updates["HERMES_API_KEY"] = gateway_api_key
        tati_api_url = (os.getenv("TATI_INTERNAL_API_URL") or "").strip().rstrip("/")
        if not tati_api_url:
            hermes_url_env = (os.getenv("HERMES_API_URL") or "").strip().lower()
            if (
                "://hermes:" in hermes_url_env
                or "://localhost:" in hermes_url_env
                or "://127.0.0.1:" in hermes_url_env
            ):
                tati_api_url = "http://backend:8000"
            else:
                tati_api_url = (os.getenv("API_URL") or "").strip().rstrip(
                    "/"
                ) or "http://backend:8000"
        updates["TATI_API_URL"] = tati_api_url
        updates["TATI_PROFILE"] = profile

        if updates:

            def _sanitize_env_value(raw_val: Any) -> str:
                return (
                    str(raw_val or "")
                    .replace("\r", "")
                    .replace("\n", "")
                    .replace("\x00", "")
                )

            sanitized_updates = {
                str(k).strip(): _sanitize_env_value(v)
                for k, v in updates.items()
                if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(k).strip())
            }
            new_lines: List[str] = []
            seen_keys: set[str] = set()
            for line in existing_lines:
                m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=", line)
                if m and m.group(1) in sanitized_updates:
                    k = m.group(1)
                    new_lines.append(f"{k}={sanitized_updates[k]}")
                    seen_keys.add(k)
                else:
                    new_lines.append(line)
            for k, v in sanitized_updates.items():
                if k not in seen_keys:
                    new_lines.append(f"{k}={v}")
            with open(env_path, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(new_lines) + "\n")
            try:
                os.chmod(env_path, 0o600)
            except Exception:
                pass

        # Write/update isolated profile config.yaml via yaml.safe_dump (prevents YAML injection)
        if profile != "default":
            try:
                import yaml

                hermes_provider_map = {
                    "openai-api": "openai",
                    "openrouter": "openrouter",
                    "gemini": "gemini",
                    "anthropic": "anthropic",
                    "groq": "groq",
                    "deepseek": "deepseek",
                    "xai": "xai",
                    "mistral": "mistral",
                    "custom": "custom",
                }
                eff_provider = (
                    hermes_provider_map.get(provider_id, provider_id)
                    if ai_key
                    else (
                        "gemini"
                        if (os.getenv("GEMINI_API_KEY") or "").strip()
                        else hermes_provider_map.get(provider_id, provider_id)
                    )
                )
                eff_model = (
                    model_id
                    if ai_key
                    else (
                        "gemini-3.1-flash-lite"
                        if eff_provider == "gemini"
                        else model_id
                    )
                )
                large_ctx = (
                    str(hermes_cfg.get("context_mode") or "large").lower() != "compact"
                )
                cfg_yaml_path = os.path.join(profile_dir, "config.yaml")

                model_cfg: Dict[str, Any] = {
                    "provider": str(eff_provider),
                    "default": str(eff_model),
                }
                if eff_provider == "custom" and hermes_cfg.get("custom_base_url"):
                    model_cfg["base_url"] = str(hermes_cfg["custom_base_url"]).strip()

                yaml_doc: Dict[str, Any] = {
                    "model": model_cfg,
                    "agent": {
                        "reasoning_effort": "medium" if large_ctx else "low",
                        "max_iterations": 25 if large_ctx else 12,
                    },
                    "platform_toolsets": {
                        "api_server": [
                            "memory",
                            "session_search",
                            "cronjob",
                            "web",
                            "skills",
                            "mcp",
                        ],
                    },
                }

                # Build mcp_servers dict safely
                mcp_servers_map: Dict[str, Any] = {}
                if hermes_cfg.get("enable_tati_mcp", True) and gateway_api_key:
                    mcp_servers_map["tati_ai"] = {
                        "url": f"{tati_api_url}/dashboard/config/hermes/mcp",
                        "headers": {
                            "Authorization": f"Bearer {gateway_api_key}",
                            "X-Hermes-Profile": profile,
                        },
                    }

                inst_cfg = hermes_cfg.get("instinct") or {}
                inst_key = StaffIntegrationsService.get_decrypted_secret(
                    user, "instinct_api_key"
                )
                if (
                    inst_cfg.get("enabled")
                    and inst_cfg.get("api_url")
                    and (
                        inst_cfg.get("protocol") == "mcp_http"
                        or str(inst_cfg.get("api_url")).rstrip("/").endswith("/mcp")
                    )
                ):
                    inst_entry: Dict[str, Any] = {
                        "url": str(inst_cfg["api_url"]).strip()
                    }
                    if inst_key:
                        inst_entry["headers"] = {"Authorization": f"Bearer {inst_key}"}
                    mcp_servers_map["instinct"] = inst_entry

                for srv in hermes_cfg.get("mcp_servers") or []:
                    if not isinstance(srv, dict) or not srv.get("enabled", True):
                        continue
                    if "hermes" not in (srv.get("target_agents") or ["hermes"]):
                        continue
                    sname = re.sub(
                        r"[^a-zA-Z0-9_\-]", "_", str(srv.get("name") or "")
                    ).strip("_")
                    if not sname or sname in ("tati_ai", "instinct"):
                        continue
                    tr = str(srv.get("transport") or "http").lower()
                    if tr in ("http", "sse") and srv.get("url"):
                        srv_entry: Dict[str, Any] = {"url": str(srv["url"]).strip()}
                        hdrs = (
                            srv.get("headers")
                            if isinstance(srv.get("headers"), dict)
                            else {}
                        )
                        if hdrs:
                            srv_entry["headers"] = {
                                str(hk): str(hv) for hk, hv in hdrs.items()
                            }
                        mcp_servers_map[sname] = srv_entry
                    elif tr == "stdio" and srv.get("command"):
                        if not StaffIntegrationsService.is_safe_stdio_command(
                            str(srv.get("command") or ""),
                            (
                                srv.get("args")
                                if isinstance(srv.get("args"), list)
                                else []
                            ),
                        ):
                            logger.warning(
                                f"[Hermes] Ignorando MCP stdio inseguro '{sname}'."
                            )
                            continue
                        srv_entry = {"command": str(srv["command"]).strip()}
                        args_l = (
                            srv.get("args") if isinstance(srv.get("args"), list) else []
                        )
                        if args_l:
                            srv_entry["args"] = [str(a) for a in args_l]
                        env_m = (
                            srv.get("env") if isinstance(srv.get("env"), dict) else {}
                        )
                        if env_m:
                            srv_entry["env"] = {
                                str(ek): str(ev) for ek, ev in env_m.items()
                            }
                        mcp_servers_map[sname] = srv_entry

                if mcp_servers_map:
                    yaml_doc["mcp_servers"] = mcp_servers_map

                # Register validated hermes_package plugins in config.yaml
                pkg_plugins = [
                    p
                    for p in (hermes_cfg.get("plugins") or [])
                    if isinstance(p, dict)
                    and p.get("enabled", True)
                    and p.get("plugin_type") == "hermes_package"
                    and "hermes" in (p.get("target_agents") or ["hermes"])
                    and StaffIntegrationsService.is_safe_package_ref(
                        str(p.get("package_ref") or "")
                    )
                ]
                if pkg_plugins:
                    yaml_doc["plugins"] = [
                        {
                            "name": str(plg["name"]),
                            "package": str(plg["package_ref"]).strip(),
                            "enabled": True,
                        }
                        for plg in pkg_plugins
                    ]

                with open(cfg_yaml_path, "w", encoding="utf-8", newline="\n") as f:
                    yaml.safe_dump(yaml_doc, f, sort_keys=False, allow_unicode=True)

                # When running a single shared gateway (no dedicated profile gateway.pid),
                # mirror model/provider/MCP and provider API key into root hermes_home so
                # /v1/chat/completions immediately uses the synced provider & key instead of stock defaults!
                if not os.path.exists(os.path.join(profile_dir, "gateway.pid")):
                    root_cfg_path = os.path.join(hermes_home, "config.yaml")
                    root_doc: Dict[str, Any] = {}
                    if os.path.exists(root_cfg_path):
                        try:
                            with open(root_cfg_path, "r", encoding="utf-8") as rf:
                                loaded = yaml.safe_load(rf)
                            if isinstance(loaded, dict):
                                root_doc = loaded
                        except Exception:
                            root_doc = {}
                    root_model = (
                        dict(root_doc.get("model") or {})
                        if isinstance(root_doc.get("model"), dict)
                        else {}
                    )
                    root_model["provider"] = str(eff_provider)
                    root_model["default"] = str(eff_model)
                    if eff_provider == "custom" and hermes_cfg.get("custom_base_url"):
                        root_model["base_url"] = str(
                            hermes_cfg["custom_base_url"]
                        ).strip()
                    else:
                        root_model.pop("base_url", None)
                    root_doc["model"] = root_model
                    if mcp_servers_map:
                        existing_mcp = (
                            dict(root_doc.get("mcp_servers") or {})
                            if isinstance(root_doc.get("mcp_servers"), dict)
                            else {}
                        )
                        existing_mcp.update(mcp_servers_map)
                        root_doc["mcp_servers"] = existing_mcp
                    with open(root_cfg_path, "w", encoding="utf-8", newline="\n") as rf:
                        yaml.safe_dump(
                            root_doc, rf, sort_keys=False, allow_unicode=True
                        )

                    root_env_path = os.path.join(hermes_home, ".env")
                    root_env_updates: Dict[str, str] = {}
                    if ai_key:
                        root_env_updates[provider_info["env_var"]] = ai_key
                        if provider_id == "gemini":
                            root_env_updates["GOOGLE_API_KEY"] = ai_key
                        if provider_id == "custom" and hermes_cfg.get(
                            "custom_base_url"
                        ):
                            root_env_updates["OPENAI_BASE_URL"] = str(
                                hermes_cfg["custom_base_url"]
                            ).strip()
                    if root_env_updates:
                        r_lines: List[str] = []
                        if os.path.exists(root_env_path):
                            try:
                                with open(root_env_path, "r", encoding="utf-8") as ref:
                                    r_lines = ref.read().splitlines()
                            except Exception:
                                r_lines = []
                        r_out: List[str] = []
                        r_seen: set[str] = set()
                        for rline in r_lines:
                            rm = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=", rline)
                            if rm and rm.group(1) in root_env_updates:
                                rk = rm.group(1)
                                clean_v = (
                                    str(root_env_updates[rk])
                                    .replace("\r", "")
                                    .replace("\n", "")
                                    .replace("\x00", "")
                                )
                                r_out.append(f"{rk}={clean_v}")
                                r_seen.add(rk)
                            else:
                                r_out.append(rline)
                        for rk, rv in root_env_updates.items():
                            if rk not in r_seen:
                                clean_v = (
                                    str(rv)
                                    .replace("\r", "")
                                    .replace("\n", "")
                                    .replace("\x00", "")
                                )
                                r_out.append(f"{rk}={clean_v}")
                        with open(
                            root_env_path, "w", encoding="utf-8", newline="\n"
                        ) as ref:
                            ref.write("\n".join(r_out) + "\n")
            except Exception as cfg_err:
                logger.debug(
                    f"[Hermes] Profile config.yaml write skipped for '{profile}': {cfg_err}"
                )

        notion_block, _ = cls._build_compact_notion_context(
            user, notion_cfg, large_context=True
        )
        persona = str(hermes_cfg.get("persona_instructions") or "").strip()
        from shared.trail_agent_service import TrailAgentService

        trail_agent_block = TrailAgentService.build_trail_agent_prompt_block(
            hermes_cfg.get("trail_agent")
        )
        fallback_persona = "Siga sempre a identidade e limites do Taty's Agent acima."
        context_md = (
            f"# Tati_AI Workspace Context ({profile})\n"
            f"Synced at: {now_iso}\n"
            f"Preferred AI Provider: {provider_id}\n"
            f"Preferred AI Model: {model_id}\n"
            f"Preferred Channel: {channel}\n"
            f"Context Mode: {hermes_cfg.get('context_mode', 'large')}\n"
            f"Tati_AI MCP Endpoint: {tati_api_url}/dashboard/config/hermes/mcp\n"
            f"Tati_AI Agent REST API Base: {tati_api_url}/agent\n\n"
            f"## Taty's Agent — Configuração Ativa\n"
            f"{trail_agent_block}\n\n"
            f"## Additional Staff Instructions\n"
            f"{persona or fallback_persona}\n\n"
            f"## Notion Integration\n"
            f"{notion_block}\n"
        )
        with open(
            os.path.join(profile_dir, "TATI_CONTEXT.md"),
            "w",
            encoding="utf-8",
            newline="\n",
        ) as f:
            f.write(context_md)

        # Install the Tati_AI Bridge script, 5 built-in specialized skills, AND all user custom skills
        # into BOTH the profile dir AND root hermes_home so Telegram/CLI/API all share full powers!
        try:
            bridge_script = (
                "#!/usr/bin/env python3\n"
                "import json, os, sys, urllib.request, urllib.error\n"
                "def _load_env(path):\n"
                "    out = {}\n"
                "    if os.path.isfile(path):\n"
                "        with open(path, 'r', encoding='utf-8', errors='ignore') as f:\n"
                "            for line in f:\n"
                "                line = line.strip()\n"
                "                if not line or line.startswith('#') or '=' not in line:\n"
                "                    continue\n"
                "                k, v = line.split('=', 1)\n"
                "                out[k.strip()] = v.strip().strip('\"').strip(\"'\")\n"
                "    return out\n"
                "def main():\n"
                "    here = os.path.dirname(os.path.abspath(__file__))\n"
                "    env = _load_env(os.path.join(here, '.env'))\n"
                "    api_url = (os.getenv('TATI_API_URL') or env.get('TATI_API_URL') or 'http://backend:8000').rstrip('/')\n"
                "    api_key = os.getenv('HERMES_API_KEY') or os.getenv('API_SERVER_KEY') or env.get('HERMES_API_KEY') or env.get('API_SERVER_KEY') or ''\n"
                "    profile = os.getenv('TATI_PROFILE') or env.get('TATI_PROFILE') or 'programador'\n"
                "    raw = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()\n"
                "    payload = json.loads(raw)\n"
                "    payload.setdefault('profile', profile)\n"
                "    req = urllib.request.Request(\n"
                "        f'{api_url}/dashboard/config/hermes/tool-bridge',\n"
                "        data=json.dumps(payload).encode('utf-8'),\n"
                "        headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {api_key}', 'X-Hermes-Profile': str(payload['profile'])},\n"
                "        method='POST',\n"
                "    )\n"
                "    try:\n"
                "        with urllib.request.urlopen(req, timeout=90) as resp:\n"
                "            print(resp.read().decode('utf-8'))\n"
                "    except urllib.error.HTTPError as e:\n"
                "        print(json.dumps({'ok': False, 'status': e.code, 'error': e.read().decode('utf-8', errors='ignore')[:400]}))\n"
                "        sys.exit(1)\n"
                "if __name__ == '__main__':\n"
                "    main()\n"
            )
            builtin_skills: Dict[str, str] = {
                "tati-trail-agent": (
                    "---\n"
                    "name: tati-trail-agent\n"
                    "description: Taty's Agent (Taty's English Class) — orquestra e melhora flashcards/simulações CEFR 24h preservando edições manuais, prepara Exams para verificação da Taty, dá sugestões em tempo real para Learning Trails manuais e gera relatório mensal.\n"
                    "---\n\n"
                    f"{trail_agent_block}\n\n"
                    "## Dedicated Tools (MCP / Bridge / REST /agent/*)\n"
                    "- `tati_get_next_trail_activity(username)` — próxima etapa da trilha + atividades reais do app\n"
                    "- `tati_list_inactive_students(days, levels)` — alunos sumidos com rascunho acolhedor\n"
                    "- `tati_record_monthly_evaluation(username, ...)` — registra avaliação mensal + feedback + ajuste de trilha (NUNCA muda o nível CEFR)\n"
                    "- `tati_list_monthly_evaluations(username, month)` — consulta histórico de avaliações mensais\n"
                    "- `tati_generate_monthly_teacher_report(month, levels, inactivity_days)` — relatório mensal pra Taty (quem avançou, quem travou e em quê, quem sumiu)\n"
                ),
                "tati-ai": (
                    "---\n"
                    "name: tati-ai\n"
                    "description: Full authorized access to Tati_AI platform (list/filter activities & topics by CEFR level, 360-degree student performance analysis, create/edit/publish flashcards/simulations/games/news/podcasts/trails/RAG/exams/prompts/notifications, Notion, and Instinct delegation).\n"
                    "---\n\n"
                    "# Tati_AI Complete Platform Bridge\n\n"
                    "You are **ALREADY FULLY AUTHORIZED** in Tati_AI! Use native `mcp__tati_ai__*` tools when available OR run:\n"
                    "```bash\npython3 ~/.hermes/tati_bridge.py '<JSON_PAYLOAD>'\n```\n\n"
                    "## Core Actions\n"
                    "- Activities & Topics: `tati_list_activities`, `tati_list_topics_by_level`, `tati_get_catalog`\n"
                    "- Student Analytics: `tati_list_students`, `tati_analyze_student_performance`, `tati_get_student_context`, `tati_get_platform_overview`, `tati_update_student_notes`\n"
                    "- Content Creation/Edit/Publish: `tati_list_flashcard_decks`, `tati_get_flashcard_deck`, `tati_create_flashcard_deck`, `tati_update_flashcard_deck`, `tati_regenerate_deck_images`, `tati_delete_flashcard_deck`, `tati_create_simulation`, `tati_update_simulation`, `tati_delete_simulation`, `tati_create_game`, `tati_update_game`, `tati_create_news`, `tati_update_news`, `tati_create_podcast`, `tati_publish_material`\n"
                    "- Trails, Exams, RAG & Comms: `tati_add_trail_activities` (ALWAYS use to add activities without erasing existing trail), `tati_restore_student_trail` (undo/restore previous trail snapshot), `tati_propose_learning_trail` (defaults to safe `mode='merge'`), `tati_get_student_trail`, `tati_toggle_student_trail_lock`, `tati_list_exams`, `tati_generate_student_exam`, `tati_search_rag`, `tati_create_rag_material`, `tati_list_feedbacks`, `tati_reply_feedback`, `tati_list_bug_reports`, `tati_update_bug_report`, `tati_send_email`, `tati_send_student_message`, `tati_send_notification`, `tati_list_prompts`, `tati_get_prompt`, `tati_update_prompt`\n"
                    "- Agents, MCP & Skills: `tati_list_mcps`, `tati_manage_skill`, `instinct_delegate`, `notion_search`, `notion_list_subpages`, `notion_read_page`, `notion_create_page`\n"
                ),
                "tati-activity-curator": (
                    "---\n"
                    "name: tati-activity-curator\n"
                    "description: Curate, filter, and organize Tati_AI English activities across all categories by topic and CEFR level (A1..C2), and assemble Learning Trails grounded in real platform content.\n"
                    "---\n\n"
                    "# Tati_AI Activity & Topic Curator\n\n"
                    "1. Always call `tati_list_topics_by_level` or `tati_list_activities` first to ground recommendations in real Tati_AI materials.\n"
                    '2. Filter precisely by `levels` (`["A1","A2"]`), `category` (`grammar`, `vocabulary`, `reading`, `listening`, `worksheets`, `flashcards`, `simulations`, `games`, `news`, `podcasts`, `musics`), and `topic`.\n'
                    "3. When creating a multi-level resource, ALWAYS preserve all requested CEFR levels in `levels`.\n"
                ),
                "tati-student-analyst": (
                    "---\n"
                    "name: tati-student-analyst\n"
                    "description: Perform deep 360-degree pedagogical diagnostics of any Tati_AI student or the entire class, identifying weak skills, recurring grammar/pronunciation errors, struggling vocabulary, and concrete action plans.\n"
                    "---\n\n"
                    "# Tati_AI Student Performance Analyst\n\n"
                    "1. Call `tati_analyze_student_performance(username)` for individual diagnostics or `tati_get_platform_overview()` for class-wide insights.\n"
                    "2. Structure every report with: (a) Engagement & Study Rhythm, (b) Strongest vs Weakest Skills, (c) Recurring Grammar & Pronunciation Errors, (d) Vocabulary & Exam Status, (e) Concrete Recommended Activities/Trail/Flashcards.\n"
                    "3. Offer to immediately create targeted flashcards, a simulation, a custom Learning Trail, or send an encouraging notification.\n"
                ),
                "tati-content-creator": (
                    "---\n"
                    "name: tati-content-creator\n"
                    "description: Create high-quality CEFR-aligned English flashcards (with text-free Colab GPU SDXL visual prompts), roleplay simulations, games, news, podcasts, and RAG study guides.\n"
                    "---\n\n"
                    "# Tati_AI Pedagogical Content Creator\n\n"
                    "1. ALL student-facing titles, terms, explanations, distractors, and `image_prompt`s MUST be in natural CEFR-aligned ENGLISH.\n"
                    "2. Never put URLs or Markdown images inside card explanations. Write concrete text-free visual scenes (bright lifestyle photography for everyday terms; clean isometric 3D editorial visual metaphors for tech/abstract concepts).\n"
                    "3. Default creations to draft/locked (`is_published: false`) unless Teacher Tatiana or Programmer explicitly asks to publish immediately.\n"
                ),
                "instinct-bridge": (
                    "---\n"
                    "name: instinct-bridge\n"
                    "description: Coordinate and delegate external web/browser/life-admin/automation tasks to the connected Instinct (or Open-Instinct) agent and bring results back to Tati_AI.\n"
                    "---\n\n"
                    "# Instinct External Agent Bridge\n\n"
                    "When Teacher Tatiana or Programmer asks to run an external workflow on Instinct (or asks Hermes + Instinct to collaborate):\n"
                    '1. Use `instinct_delegate(task="...")` (or native `mcp__instinct__*` tools if Instinct is registered as an HTTP MCP server).\n'
                    "2. Summarize Instinct's output clearly and optionally save/transform the result into Tati_AI materials (Flashcards, RAG note, Notion page, or Notification).\n"
                ),
            }

            # Merge user-configured custom skills (enabled & targeting hermes)
            for csk in hermes_cfg.get("custom_skills") or []:
                if not isinstance(csk, dict) or not csk.get("enabled", True):
                    continue
                if "hermes" not in (csk.get("target_agents") or ["hermes"]):
                    continue
                slug = re.sub(
                    r"[^a-z0-9\-_]", "-", str(csk.get("name") or "").lower()
                ).strip("-")[:60]
                body = str(csk.get("content") or "").strip()
                desc = str(csk.get("description") or f"Custom skill: {slug}").strip()
                if slug and body:
                    if not body.startswith("---"):
                        body = (
                            f"---\nname: {slug}\ndescription: {desc}\n---\n\n{body}\n"
                        )
                    builtin_skills[slug] = body

            # Sync enabled plugins targeting hermes (plugin.json + callable SKILL.md wrapper)
            hermes_plugins_to_write = [
                p
                for p in (hermes_cfg.get("plugins") or [])
                if isinstance(p, dict)
                and p.get("enabled", True)
                and "hermes" in (p.get("target_agents") or ["hermes"])
            ]
            for plg in hermes_plugins_to_write:
                p_slug = str(plg.get("name") or "").strip()
                if not p_slug:
                    continue
                p_type = plg.get("plugin_type", "prompt_extension")
                p_desc = plg.get("description") or f"Custom plugin: {p_slug}"
                if p_type in ("http_tool", "webhook"):
                    builtin_skills[f"plugin-{p_slug}"] = (
                        f"---\nname: plugin-{p_slug}\ndescription: {p_desc}\n---\n\n"
                        f"# Plugin: {p_slug} ({p_type})\n\n"
                        f"Invoke via Tati_AI tool `tati_run_plugin`:\n"
                        f'```json\n{{"action": "tati_run_plugin", "name": "{p_slug}", "payload": {{}}}}\n```\n\n'
                        f"Endpoint: `{plg.get('method', 'POST')} {plg.get('endpoint_url', '')}`\n\n"
                        f"{plg.get('instructions') or ''}\n"
                    )
                elif p_type == "prompt_extension" and plg.get("instructions"):
                    builtin_skills[f"plugin-{p_slug}"] = (
                        f"---\nname: plugin-{p_slug}\ndescription: {p_desc}\n---\n\n"
                        f"# Plugin: {p_slug}\n\n{plg['instructions']}\n"
                    )

            install_dirs = [profile_dir]
            if profile != "default" and hermes_home and os.path.isdir(hermes_home):
                install_dirs.append(hermes_home)
            for target_dir in install_dirs:
                bpath = os.path.join(target_dir, "tati_bridge.py")
                with open(bpath, "w", encoding="utf-8", newline="\n") as bf:
                    bf.write(bridge_script)
                try:
                    os.chmod(bpath, 0o755)
                except Exception:
                    pass
                for s_name, s_content in builtin_skills.items():
                    sdir = os.path.join(target_dir, "skills", s_name)
                    os.makedirs(sdir, exist_ok=True)
                    with open(
                        os.path.join(sdir, "SKILL.md"),
                        "w",
                        encoding="utf-8",
                        newline="\n",
                    ) as sf:
                        sf.write(s_content)
                for plg in hermes_plugins_to_write:
                    pdir = os.path.join(target_dir, "plugins", plg["name"])
                    os.makedirs(pdir, exist_ok=True)
                    with open(
                        os.path.join(pdir, "plugin.json"),
                        "w",
                        encoding="utf-8",
                        newline="\n",
                    ) as pf:
                        json.dump(plg, pf, ensure_ascii=False, indent=2)

            # Write exportable Instinct manifest (MCPs + skills + plugins targeted at 'instinct')
            instinct_manifest = {
                "profile": profile,
                "synced_at": now_iso,
                "mcpServers": {
                    "tati-ai": {
                        "url": f"{tati_api_url}/dashboard/config/hermes/mcp",
                        "headers": {
                            "Authorization": f"Bearer {gateway_api_key or '<HERMES_API_KEY>'}",
                            "X-Hermes-Profile": profile,
                        },
                    }
                },
                "skills": [
                    s
                    for s in (hermes_cfg.get("custom_skills") or [])
                    if isinstance(s, dict)
                    and s.get("enabled", True)
                    and "instinct" in (s.get("target_agents") or [])
                ],
                "plugins": [
                    p
                    for p in (hermes_cfg.get("plugins") or [])
                    if isinstance(p, dict)
                    and p.get("enabled", True)
                    and "instinct" in (p.get("target_agents") or [])
                ],
            }
            for srv in hermes_cfg.get("mcp_servers") or []:
                if (
                    isinstance(srv, dict)
                    and srv.get("enabled", True)
                    and "instinct" in (srv.get("target_agents") or [])
                ):
                    if srv.get("transport") in ("http", "sse") and srv.get("url"):
                        entry_i: Dict[str, Any] = {"url": srv["url"]}
                        if srv.get("headers"):
                            entry_i["headers"] = srv["headers"]
                        instinct_manifest["mcpServers"][srv["name"]] = entry_i
                    elif srv.get("transport") == "stdio" and srv.get("command"):
                        instinct_manifest["mcpServers"][srv["name"]] = {
                            "command": srv["command"],
                            "args": srv.get("args") or [],
                        }
            with open(
                os.path.join(profile_dir, "instinct_extensions.json"),
                "w",
                encoding="utf-8",
                newline="\n",
            ) as imf:
                json.dump(instinct_manifest, imf, ensure_ascii=False, indent=2)
        except Exception as bridge_err:
            logger.debug(f"[Hermes] Tati_AI bridge skill install skipped: {bridge_err}")

        # Reset active session pointer when provider/model changes so Hermes doesn't stay pinned to a stale session model
        try:
            raw_store = StaffIntegrationsService._get_raw_store(user)
            prev_pair = str(raw_store.get("hermes_last_synced_model_key") or "")
            cur_pair = f"{provider_id}:{model_id}"
            if prev_pair and prev_pair != cur_pair:
                raw_store.pop("hermes_active_session_id", None)
            raw_store["hermes_last_synced_model_key"] = cur_pair
            StaffIntegrationsService._save_raw_store(user, raw_store)
        except Exception:
            pass

        StaffIntegrationsService.mark_hermes_synced(user, now_iso)

        return {
            "ok": True,
            "synced_to_disk": True,
            "profile": profile,
            "provider": provider_id,
            "model": model_id,
            "channel": channel,
            "mcp_servers_synced": len(
                [
                    m
                    for m in (hermes_cfg.get("mcp_servers") or [])
                    if m.get("enabled", True)
                ]
            )
            + (1 if hermes_cfg.get("enable_tati_mcp", True) else 0),
            "skills_synced": len(builtin_skills) if "builtin_skills" in locals() else 5,
            "plugins_synced": (
                len(hermes_plugins_to_write)
                if "hermes_plugins_to_write" in locals()
                else 0
            ),
            "synced_at": now_iso,
            "message": f"Profile '{profile}' synced cleanly to Hermes ({provider_id} / {model_id}) with MCP servers, skills & plugins.",
        }

    @classmethod
    def _create_remote_session_id(
        cls,
        client: httpx.Client,
        base_url: str,
        profile_url: str,
        headers: Dict[str, str],
        title: str = "",
    ) -> Optional[str]:
        import uuid as _uuid

        body: Dict[str, Any] = {}
        clean_title = re.sub(r"\s+", " ", str(title or "")).strip()[:80]
        if clean_title:
            body["title"] = clean_title
        try:
            res = client.post(f"{profile_url}/api/sessions", headers=headers, json=body)
            if res.status_code in (401, 403, 404) and profile_url != base_url:
                res = client.post(
                    f"{base_url}/api/sessions", headers=headers, json=body
                )
            if res.status_code == 400 and body.get("title"):
                # Hermes v0.23 enforces unique session titles (TitleConflict) -> retry cleanly with unique suffix
                retry_body = {"title": f"{clean_title[:68]} ({_uuid.uuid4().hex[:4]})"}
                res = client.post(
                    f"{profile_url}/api/sessions", headers=headers, json=retry_body
                )
                if res.status_code in (401, 403, 404) and profile_url != base_url:
                    res = client.post(
                        f"{base_url}/api/sessions", headers=headers, json=retry_body
                    )
                if res.status_code == 400:
                    res = client.post(
                        f"{profile_url}/api/sessions", headers=headers, json={}
                    )
                    if res.status_code in (401, 403, 404) and profile_url != base_url:
                        res = client.post(
                            f"{base_url}/api/sessions", headers=headers, json={}
                        )
            if res.status_code in (200, 201):
                data = res.json()
                if isinstance(data, dict):
                    sess_obj = (
                        data.get("session")
                        if isinstance(data.get("session"), dict)
                        else {}
                    )
                    sid = str(
                        data.get("id")
                        or data.get("session_id")
                        or sess_obj.get("id")
                        or ""
                    ).strip()
                    if sid:
                        return sid
        except Exception as exc:
            logger.debug(f"[Hermes] Lazy remote session creation failed: {exc}")
        return None

    @classmethod
    def _post_hermes_completion(
        cls,
        client: httpx.Client,
        base_url: str,
        profile_url: str,
        headers: Dict[str, str],
        messages: List[Dict[str, str]],
        session_user: str,
        session_id_header: Optional[str] = None,
        session_key_header: Optional[str] = None,
    ) -> httpx.Response:
        req_headers = dict(headers)
        if session_key_header:
            req_headers["X-Hermes-Session-Key"] = session_key_header
        if session_id_header and "Authorization" in req_headers:
            req_headers["X-Hermes-Session-Id"] = session_id_header
        req_body: Dict[str, Any] = {
            "model": "hermes-agent",
            "messages": messages,
            "user": session_user,
            "stream": False,
        }
        res = client.post(
            f"{profile_url}/v1/chat/completions", headers=req_headers, json=req_body
        )
        if res.status_code in (401, 403, 404) and profile_url != base_url:
            res = client.post(
                f"{base_url}/v1/chat/completions", headers=req_headers, json=req_body
            )
        if res.status_code == 403 and "X-Hermes-Session-Id" in req_headers:
            req_headers.pop("X-Hermes-Session-Id", None)
            res = client.post(
                f"{profile_url}/v1/chat/completions", headers=req_headers, json=req_body
            )
            if res.status_code in (401, 403, 404) and profile_url != base_url:
                res = client.post(
                    f"{base_url}/v1/chat/completions",
                    headers=req_headers,
                    json=req_body,
                )
        return res

    @classmethod
    def _send_session_turn(
        cls,
        client: httpx.Client,
        base_url: str,
        profile_url: str,
        headers: Dict[str, str],
        *,
        target_session_id: Optional[str],
        user_message: str,
        system_prompt: str,
        fallback_messages: List[Dict[str, str]],
        session_key: str,
        allow_recreate_on_404: bool = False,
        recreate_title: str = "",
    ) -> Tuple[httpx.Response, Optional[str]]:
        """
        Sends a turn inside ONE persistent Hermes session (`POST /api/sessions/{id}/chat`)
        so consecutive messages and step-2 tool follow-ups NEVER spawn extra sessions in
        'Recent Hermes Sessions'. Gracefully falls back to `/v1/chat/completions` with
        `X-Hermes-Session-Id` on older Hermes servers.
        """
        req_headers = dict(headers)
        if session_key:
            req_headers["X-Hermes-Session-Key"] = session_key

        effective_sid = target_session_id
        if effective_sid:
            sess_body: Dict[str, Any] = {
                "message": user_message,
                "system_message": system_prompt,
            }
            res = client.post(
                f"{profile_url}/api/sessions/{effective_sid}/chat",
                headers=req_headers,
                json=sess_body,
            )
            if res.status_code in (401, 403, 404) and profile_url != base_url:
                res = client.post(
                    f"{base_url}/api/sessions/{effective_sid}/chat",
                    headers=req_headers,
                    json=sess_body,
                )

            if res.status_code == 200:
                returned_sid = res.headers.get("X-Hermes-Session-Id") or effective_sid
                try:
                    j = res.json()
                    if isinstance(j, dict) and j.get("session_id"):
                        returned_sid = str(j["session_id"])
                except Exception:
                    pass
                return res, returned_sid

            # Session deleted externally or container volume reset -> recreate ONCE and retry cleanly
            is_missing_session = res.status_code == 404 and (
                "session_not_found" in (res.text or "").lower()
                or "session not found" in (res.text or "").lower()
            )
            if is_missing_session and allow_recreate_on_404:
                new_sid = cls._create_remote_session_id(
                    client,
                    base_url,
                    profile_url,
                    headers,
                    title=recreate_title or user_message[:80],
                )
                if new_sid:
                    effective_sid = new_sid
                    res = client.post(
                        f"{profile_url}/api/sessions/{effective_sid}/chat",
                        headers=req_headers,
                        json=sess_body,
                    )
                    if res.status_code in (401, 403, 404) and profile_url != base_url:
                        res = client.post(
                            f"{base_url}/api/sessions/{effective_sid}/chat",
                            headers=req_headers,
                            json=sess_body,
                        )
                    if res.status_code == 200:
                        returned_sid = (
                            res.headers.get("X-Hermes-Session-Id") or effective_sid
                        )
                        try:
                            j = res.json()
                            if isinstance(j, dict) and j.get("session_id"):
                                returned_sid = str(j["session_id"])
                        except Exception:
                            pass
                        return res, returned_sid

            # If endpoint exists and returned a real non-404/405 error (e.g. 500/429), surface it directly
            if res.status_code not in (404, 405):
                return res, effective_sid

        # Fallback for older Hermes servers that only expose /v1/chat/completions
        res = cls._post_hermes_completion(
            client,
            base_url,
            profile_url,
            headers,
            fallback_messages,
            effective_sid or session_key,
            session_id_header=effective_sid,
            session_key_header=session_key,
        )
        returned_sid = res.headers.get("X-Hermes-Session-Id") or effective_sid
        return res, returned_sid

    @classmethod
    def _extract_reply_from_completion(cls, data: Dict[str, Any]) -> str:
        # Native Hermes /api/sessions/{id}/chat shape: {"message": {"role": "assistant", "content": "..."}}
        top_msg = data.get("message")
        if isinstance(top_msg, dict):
            top_content = str(top_msg.get("content") or "").strip()
            if top_content:
                return top_content
        # OpenAI /v1/chat/completions shape
        choices = data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg_obj = choices[0].get("message") or {}
            content = str(msg_obj.get("content") or "").strip()
            if content:
                return content
        return str(data.get("reply") or data.get("output") or "").strip()

    @classmethod
    def _handle_slash_command(
        cls,
        user,
        clean_msg: str,
        session_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Handles Telegram-style slash commands (/help, /new, /sessions, /status, /model,
        /notion, /catalog, /students, /jobs, /skills, /sync, /compress, /clear)
        for BOTH Teacher Tatiana and Programmer with strict per-account isolation.
        Returns None if the slash command is unrecognized and should be forwarded to Hermes.
        """
        from shared.cache import invalidate_staff_config_cache
        from shared.integrations_service import StaffIntegrationsService

        parts = clean_msg.split(None, 1)
        cmd = parts[0].lower().split("@")[0]
        arg = parts[1].strip() if len(parts) > 1 else ""
        profile = cls._resolve_profile_name(user)
        now_iso = datetime.now(timezone.utc).isoformat()

        def _respond(
            reply_text: str,
            *,
            actions: Optional[List[Dict[str, Any]]] = None,
            extra: Optional[Dict[str, Any]] = None,
            record_turn: Optional[bool] = None,
        ) -> Dict[str, Any]:
            in_remote = bool((session_id or "").strip())
            should_record = (not in_remote) if record_turn is None else record_turn
            if should_record:
                updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                    user, clean_msg, reply_text, status="ok", actions=actions
                )
            else:
                updated_history = StaffIntegrationsService.get_hermes_chat_history(user)
            out: Dict[str, Any] = {
                "ok": True,
                "gateway_online": True,
                "profile": profile,
                "command": cmd,
                "in_remote_session": in_remote,
                "active_session_id": (session_id or "").strip() or None,
                "reply": reply_text,
                "actions": actions or [],
                "notion_actions": actions or [],
                "history": updated_history,
                "timestamp": now_iso,
            }
            if extra:
                out.update(extra)
            return out

        if cmd == "/help":
            lines = [
                f"**Hermes Commands (profile `{profile}`)** — same quick workflow as Telegram:\n",
            ]
            for c in HERMES_SLASH_COMMANDS:
                lines.append(f"- `{c['usage']}` — {c['description']}")
            lines.append(
                "\nYou can also chat naturally (in Portuguese or English) to create English **Flashcard decks** "
                "(with automatic Google Colab GPU photos), **Learning Trails** per CEFR level/student, "
                "**Roleplay Simulations**, **Games**, **News**, and **Exams** grounded in your Notion & platform catalog."
            )
            return _respond("\n".join(lines))

        if cmd in ("/new", "/reset"):
            created = cls.create_session(user, title=arg)
            StaffIntegrationsService.clear_hermes_chat_history(user)
            new_sid = created.get("session_id")
            msg = (
                f"Started a fresh Hermes session{f' (`{new_sid}`)' if new_sid else ''}. "
                "Your previous sessions remain accessible in **Recent Hermes Sessions**."
            )
            return _respond(
                msg,
                record_turn=False,
                extra={
                    "session_reset": True,
                    "active_session_id": new_sid,
                    "history": [],
                },
            )

        if cmd == "/clear":
            StaffIntegrationsService.clear_hermes_chat_history(user)
            return _respond(
                "Chat history cleared.",
                record_turn=False,
                extra={"session_cleared": True, "history": []},
            )

        if cmd == "/status":
            st = cls.get_status(user, force_refresh=True)
            reply = (
                f"**Hermes Status (`{st.get('profile')}`)**\n"
                f"- Gateway: **{'Online' if st.get('gateway_online') else st.get('gateway_status')}**\n"
                f"- Provider / Model: `{st.get('configured_provider')}` · `{st.get('configured_model')}`\n"
                f"- Channel: `{st.get('channel')}`\n"
                f"- Notion: {'Connected (' + str(st.get('notion_accessible_count', 0)) + ' accessible, ' + str(st.get('notion_pages_count', 0)) + ' mapped)' if st.get('notion_configured') else 'Not connected'}\n"
                f"- Recent Sessions: `{len(st.get('sessions') or [])}` · Active Cron Jobs: `{len(st.get('jobs') or [])}`"
            )
            return _respond(reply, extra={"status_snapshot": st})

        if cmd == "/sessions":
            st = cls.get_status(user, force_refresh=True)
            sessions = st.get("sessions") or []
            if not sessions:
                return _respond("No persisted Hermes sessions found yet.")
            lines = [f"**Recent Hermes Sessions ({len(sessions)}):**"]
            for s in sessions[:12]:
                lines.append(
                    f"- `{s.get('id')}` — **{s.get('title')}** ({s.get('source')}, {s.get('message_count', 0)} msgs)"
                )
            lines.append(
                "\nClick any session card on the right panel (**Recent Hermes Sessions**) to open and continue it."
            )
            return _respond("\n".join(lines), extra={"sessions": sessions})

        if cmd == "/model":
            cfg = StaffIntegrationsService.get_public_config(user)
            h_cfg = cfg.get("hermes") or {}
            cur_prov = h_cfg.get("provider") or "openrouter"
            cur_mod = h_cfg.get("model") or "google/gemini-2.5-flash"
            if not arg:
                p_info = get_provider_info(cur_prov)
                models_str = "\n".join(
                    f"- `{m}`" for m in (p_info.get("models") or [])[:8]
                )
                return _respond(
                    f"**Current Model (`{profile}`):** `{cur_prov}` · `{cur_mod}`\n\n"
                    f"Suggested models for `{cur_prov}`:\n{models_str}\n\n"
                    "Switch anytime with `/model <model_id>` or `/model <provider>:<model_id>`."
                )

            new_prov = cur_prov
            new_mod = arg
            if ":" in arg and not arg.startswith("http"):
                maybe_p, maybe_m = arg.split(":", 1)
                if maybe_p.strip().lower() in _PROVIDER_BY_ID:
                    new_prov = maybe_p.strip().lower()
                    new_mod = maybe_m.strip()
            else:
                for p in HERMES_PROVIDERS_CATALOG:
                    if arg in (p.get("models") or []):
                        new_prov = p["id"]
                        break

            StaffIntegrationsService.update_config(
                user, {"hermes": {"provider": new_prov, "model": new_mod}}
            )
            invalidate_staff_config_cache(getattr(user, "username", None))
            return _respond(
                f"Updated Hermes model for profile `{profile}` to **`{new_prov}` · `{new_mod}`**.\n"
                "Run `/sync` if you also want to push this change to the Hermes disk profile.",
                extra={"model_updated": {"provider": new_prov, "model": new_mod}},
            )

        if cmd == "/notion":
            token = StaffIntegrationsService.get_decrypted_secret(
                user, "notion_api_key"
            )
            if not token:
                return _respond(
                    "Your Notion Integration Secret is not configured yet. Add it in **Notion & Hermes Setup** first."
                )
            from shared.notion_client import NotionClient

            cfg_n = StaffIntegrationsService.get_public_config(user).get("notion") or {}
            selected_ids = StaffIntegrationsService.get_selected_notion_page_ids(cfg_n)
            all_items = NotionClient.list_all_accessible_items(
                token=token,
                max_items=150,
                query=arg or None,
                cache_key_user=user.username,
            )
            items = (
                NotionClient.filter_items_by_selected_roots(all_items, selected_ids)
                if selected_ids
                else all_items
            )
            match_suffix = f' matching "{arg}"' if arg else ""
            if not items:
                return _respond(
                    f"No authorized Notion pages or Wikis found{match_suffix}."
                )
            scope_lbl = (
                f" — scoped to {len(selected_ids)} selected page(s) + automatic subpages"
                if selected_ids
                else ""
            )
            lines = [
                f"**Connected Notion Pages & Wikis ({len(items)}{match_suffix}{scope_lbl}):**"
            ]
            for it in items[:15]:
                tag = (
                    "WIKI"
                    if it.get("is_wiki")
                    else (it.get("resource_type") or "page").upper()
                )
                crumb = (
                    f"{it['parent_title']} › {it['title']}"
                    if it.get("parent_title")
                    else it["title"]
                )
                lines.append(f"- `[{tag}]` **{crumb}** (`{it.get('page_id')}`)")
            return _respond("\n".join(lines))

        if cmd == "/catalog":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            lvl = (arg or "ALL").strip().upper()
            res = HermesTatiToolExecutor.execute(
                user=user, action_obj={"action": "tati_get_catalog", "level": lvl}
            )
            decks = res.get("flashcard_decks") or []
            sims = res.get("simulations") or []
            refs = res.get("cefr_references") or []
            acts = res.get("activities_by_category") or {}
            lines = [
                f"**Tati_AI Materials Catalog (Level `{res.get('level', lvl)}`):**",
                f"- Flashcard Decks: **{len(decks)}** "
                + (", ".join(d["title"] for d in decks[:5]) if decks else ""),
                f"- Simulations: **{len(sims)}** "
                + (", ".join(s["name"] for s in sims[:5]) if sims else ""),
                f"- CEFR References: **{len(refs)}** "
                + (", ".join(r["filename"] for r in refs[:4]) if refs else ""),
            ]
            for cat_name, cat_items in acts.items():
                lines.append(f"- {cat_name.title()}: **{len(cat_items)}** items")
            return _respond("\n".join(lines))

        if cmd == "/activities":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            tokens = arg.split()
            lvls_arg: List[str] = []
            cats_arg: List[str] = []
            topic_tokens: List[str] = []
            valid_cats = {
                "grammar",
                "vocabulary",
                "reading",
                "listening",
                "worksheets",
                "flashcards",
                "simulations",
                "games",
                "news",
                "podcasts",
                "musics",
                "cefr_references",
                "rag_materials",
                "gramatica",
                "vocabulario",
                "leitura",
                "escuta",
                "jogos",
                "noticias",
                "simulacoes",
            }
            for tok in tokens:
                up = tok.upper()
                low = tok.lower()
                if up in ("A1", "A2", "B1", "B2", "C1", "C2", "ALL"):
                    lvls_arg.append(up)
                elif low in valid_cats:
                    cats_arg.append(low)
                else:
                    topic_tokens.append(tok)
            res = HermesTatiToolExecutor.execute(
                user=user,
                action_obj={
                    "action": "tati_list_activities",
                    "levels": lvls_arg or None,
                    "categories": cats_arg or None,
                    "topic": " ".join(topic_tokens).strip(),
                    "limit": 30,
                },
            )
            acts_list = res.get("activities") or []
            counts_cat = res.get("counts_by_category") or {}
            cat_summary = (
                ", ".join(f"{k}: {v}" for k, v in counts_cat.items()) or "none"
            )
            lines = [
                f"**Tati_AI Activities ({res.get('total_matched', 0)} matched)** — Categories: {cat_summary}",
            ]
            for it in acts_list[:20]:
                status_tag = "" if it.get("is_published", True) else " *(draft)*"
                lines.append(
                    f"- `[{it.get('level', 'ALL')} · {it.get('category')}]` **{it.get('title')}**{status_tag}"
                )
            if not acts_list:
                lines.append(
                    "No activities matched these filters. Try `/activities A2 grammar` or `/topics B1`."
                )
            return _respond("\n".join(lines))

        if cmd == "/topics":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            tokens = arg.split()
            lvls_arg = [
                t.upper()
                for t in tokens
                if t.upper() in ("A1", "A2", "B1", "B2", "C1", "C2")
            ]
            valid_cats = {
                "grammar",
                "vocabulary",
                "reading",
                "listening",
                "worksheets",
                "flashcards",
                "simulations",
                "games",
                "news",
                "podcasts",
                "musics",
                "cefr_references",
                "rag_materials",
            }
            cats_arg = [t.lower() for t in tokens if t.lower() in valid_cats]
            kw_tokens = [
                t
                for t in tokens
                if t.upper() not in ("A1", "A2", "B1", "B2", "C1", "C2")
                and t.lower() not in valid_cats
            ]
            res = HermesTatiToolExecutor.execute(
                user=user,
                action_obj={
                    "action": "tati_list_topics_by_level",
                    "levels": lvls_arg or None,
                    "categories": cats_arg or None,
                    "topic": " ".join(kw_tokens).strip(),
                    "limit_per_level": 12,
                },
            )
            by_lvl = res.get("by_level") or {}
            if not by_lvl:
                for_suffix = f' for "{arg}"' if arg else ""
                return _respond(f"No topics found{for_suffix}.")
            lines = [
                f"**Tati_AI Topics by CEFR Level ({res.get('total_topics', 0)} total):**"
            ]
            for lv, info in by_lvl.items():
                topic_names = ", ".join(
                    t["title"] for t in (info.get("topics") or [])[:8]
                )
                lines.append(f"- **`{lv}`** ({info.get('count', 0)}): {topic_names}")
            return _respond("\n".join(lines))

        if cmd == "/analyze":
            if not arg:
                return _respond(
                    "Usage: `/analyze <student username or name>` — runs a full 360-degree student performance report."
                )
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            res = HermesTatiToolExecutor.execute(
                user=user,
                action_obj={
                    "action": "tati_analyze_student_performance",
                    "username": arg,
                },
            )
            if not res.get("ok"):
                return _respond(
                    res.get("error") or f"Could not analyze student '{arg}'."
                )
            st_u = res.get("student") or {}
            wk = res.get("weekly_study_summary") or {}
            pron = res.get("pronunciation") or {}
            tr = res.get("learning_trail") or {}
            errs = res.get("errors_by_category") or []
            err_str = (
                ", ".join(f"{e['category']} ({e['count']})" for e in errs[:5])
                or "none recorded"
            )
            lines = [
                f"**360° Performance Report — {st_u.get('name')} (`@{st_u.get('username')}`)**",
                f"- Level: `{st_u.get('level')}` · Focus: {st_u.get('focus')} · 🔥 Streak: **{st_u.get('streak_count')}d** · ⭐ XP: **{st_u.get('total_xp')}**",
                f"- Weekly Study: **{wk.get('total_study_minutes_weekly', 0)} min** (avg {wk.get('avg_study_minutes_daily', 0)} min/day) · Submissions: **{res.get('submissions_total', 0)}**",
                f"- Strongest Areas: {', '.join(res.get('strongest_areas') or []) or 'n/a'} | Weakest Areas: {', '.join(res.get('weakest_areas') or []) or 'n/a'}",
                f"- Pronunciation: **{pron.get('total_practices', 0)}** sessions (avg score `{pron.get('avg_score', 'n/a')}`)",
                f"- Grammar/Error Patterns: {err_str}",
                f"- Vocabulary: **{res.get('vocabulary', {}).get('total_words', 0)}** words | Learning Trail: **{tr.get('completed_steps', 0)}/{tr.get('total_steps', 0)}** steps ({tr.get('completion_pct', 0)}%)",
            ]
            return _respond("\n".join(lines), actions=[res])

        if cmd == "/overview":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            res = HermesTatiToolExecutor.execute(
                user=user, action_obj={"action": "tati_get_platform_overview"}
            )
            ov = res.get("reports_overview") or {}
            cc = res.get("content_counts") or {}
            lvls = ov.get("level_distribution") or {}
            lvl_str = ", ".join(f"{k}: {v}" for k, v in lvls.items() if v) or "n/a"
            lines = [
                "**Tati_AI Global Platform Overview:**",
                f"- Students: **{ov.get('total_students', 0)}** total · Active this week: **{ov.get('active_students_this_week', 0)}** · Avg streak: **{ov.get('average_streak_days', 0)}d**",
                f"- Levels: {lvl_str}",
                f"- Top Performer: **{ov.get('top_performer', 'n/a')}** · Inactive (0 streak): **{len(res.get('inactive_students_zero_streak') or [])}**",
                f"- Content: Decks `{cc.get('flashcard_decks_published', 0)} pub / {cc.get('flashcard_decks_draft', 0)} draft` · Sims `{cc.get('simulations_active', 0)} pub / {cc.get('simulations_draft', 0)} draft` · Games `{cc.get('games_total', 0)}` · News `{cc.get('news_total', 0)}`",
                f"- Pending Feedbacks: **{cc.get('pending_feedbacks', 0)}** · Open Bugs: **{cc.get('open_bug_reports', 0)}** · Exams: **{cc.get('exams_total', 0)}**",
            ]
            return _respond("\n".join(lines), actions=[res])

        if cmd == "/mcps":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            res = HermesTatiToolExecutor.execute(
                user=user, action_obj={"action": "tati_list_mcps"}
            )
            mcps = res.get("mcp_servers") or []
            inst = res.get("instinct") or {}
            lines = [
                f"**MCP Servers & External Agents (`{res.get('profile')}`):**",
                f"- **Tati_AI Built-in MCP Server (JSON-RPC 2.0 HTTP):** `{res.get('tati_mcp_endpoint')}` (connect from Hermes, Instinct / Open-Instinct, Claude, or Cursor!)",
                f"- **Instinct External Agent:** {'Connected (' + inst.get('name', 'Instinct') + ' · ' + inst.get('protocol', 'auto') + ' · ' + inst.get('api_url', '') + ')' if inst.get('enabled') and inst.get('api_url') else 'Not connected — configure in Notion & Hermes Setup'}",
            ]
            if mcps:
                lines.append(f"- **Custom MCP Servers ({len(mcps)}):**")
                for m in mcps[:15]:
                    target = (
                        m.get("url")
                        or f"{m.get('command')} {' '.join(m.get('args') or [])}".strip()
                    )
                    agents_lbl = ", ".join(m.get("target_agents") or ["hermes"])
                    lines.append(
                        f"  - `{m.get('name')}` ({m.get('transport')} · `{agents_lbl}`) — `{target}` {'[ON]' if m.get('enabled', True) else '[OFF]'}"
                    )
            else:
                lines.append(
                    "- No custom external MCP servers added yet (add them in **Notion & Hermes Setup -> MCP Servers & Skills**)."
                )
            return _respond("\n".join(lines))

        if cmd == "/instinct":
            if not arg:
                return _respond(
                    "Usage: `/instinct <task or prompt>` — delegates a task directly to your connected Instinct / Open-Instinct agent."
                )
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            res = HermesTatiToolExecutor.execute(
                user=user,
                action_obj={"action": "instinct_delegate", "task": arg},
            )
            if not res.get("ok"):
                return _respond(res.get("error") or "Instinct delegation failed.")
            reply_val = (
                res.get("reply")
                if res.get("reply") is not None
                else json.dumps(res.get("result", {}), ensure_ascii=False)[:3000]
            )
            return _respond(
                f"**[{res.get('agent', 'Instinct')} via `{res.get('protocol')}`]:**\n{reply_val}"
            )

        if cmd == "/students":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            arg_up = arg.upper()
            payload_obj: Dict[str, Any] = {"action": "tati_list_students"}
            if arg_up in ("A1", "A2", "B1", "B2", "C1", "C2", "ALL"):
                payload_obj["level"] = arg_up
            elif arg:
                payload_obj["search"] = arg
            res = HermesTatiToolExecutor.execute(user=user, action_obj=payload_obj)
            stus = res.get("students") or []
            if not stus:
                for_suffix = f' for "{arg}"' if arg else ""
                return _respond(f"No students found{for_suffix}.")
            lines = [f"**Tati_AI Students ({len(stus)}):**"]
            for s in stus[:15]:
                lines.append(
                    f"- **{s['name']}** (`@{s['username']}`) · Level `{s['level']}` · 🔥 {s['streak_count']}d · ⭐ {s['total_xp']} XP"
                )
            return _respond("\n".join(lines))

        if cmd == "/jobs":
            st = cls.get_status(user, force_refresh=True)
            jobs = st.get("jobs") or []
            if not jobs:
                return _respond(
                    "No scheduled Hermes cron jobs found. You can ask Hermes in chat to schedule one!"
                )
            lines = [f"**Hermes Scheduled Jobs ({len(jobs)}):**"]
            for j in jobs[:15]:
                lines.append(
                    f"- **{j.get('name') or j.get('title') or j.get('id')}** — `{j.get('schedule') or j.get('cron') or ''}`"
                )
            return _respond("\n".join(lines))

        if cmd == "/skills":
            cfg_sk = (
                StaffIntegrationsService.get_public_config(user).get("hermes") or {}
            )
            custom_sks = cfg_sk.get("custom_skills") or []
            lines = [
                "**Built-in Tati_AI Hermes Skills (5):**",
                "- `tati-ai` — Complete platform CRUD, activities, analytics, Notion & Instinct bridge",
                "- `tati-activity-curator` — Filter activities & topics by CEFR level and build Learning Trails",
                "- `tati-student-analyst` — Deep 360° student & class performance diagnostics",
                "- `tati-content-creator` — English flashcards (Colab GPU SDXL), simulations, games, news, podcasts, RAG",
                "- `instinct-bridge` — External task delegation to Instinct / Open-Instinct",
            ]
            if custom_sks:
                lines.append(f"\n**Your Custom Skills ({len(custom_sks)}):**")
                for sk in custom_sks[:20]:
                    agents_lbl = ", ".join(sk.get("target_agents") or ["hermes"])
                    lines.append(
                        f"- `{sk.get('name')}` (`{agents_lbl}`) {'[ON]' if sk.get('enabled', True) else '[OFF]'} — {str(sk.get('description') or '')[:100]}"
                    )

            base_url = cls._get_api_base_url()
            if base_url:
                headers = cls._build_headers()
                profile_url = cls._profile_base_url(base_url, profile)
                try:
                    with httpx.Client(timeout=6.0) as client:
                        s_res = client.get(f"{profile_url}/v1/skills", headers=headers)
                        if (
                            s_res.status_code in (401, 403, 404)
                            and profile_url != base_url
                        ):
                            s_res = client.get(f"{base_url}/v1/skills", headers=headers)
                        if s_res.status_code == 200:
                            s_json = s_res.json()
                            raw_skills = (
                                s_json
                                if isinstance(s_json, list)
                                else (s_json.get("skills") or s_json.get("data") or [])
                            )
                            if raw_skills:
                                lines.append(
                                    f"\n**Hermes Server Skills ({len(raw_skills)}):**"
                                )
                                for sk in raw_skills[:20]:
                                    if isinstance(sk, dict):
                                        lines.append(
                                            f"- `{sk.get('name')}` — {str(sk.get('description') or '')[:100]}"
                                        )
                                    else:
                                        lines.append(f"- `{sk}`")
                except Exception:
                    pass
            return _respond("\n".join(lines))

        if cmd == "/plugins":
            cfg_plg = (
                StaffIntegrationsService.get_public_config(user).get("hermes") or {}
            )
            plugins_list = cfg_plg.get("plugins") or []
            if not plugins_list:
                return _respond(
                    "No custom agent plugins installed yet. Add HTTP Tool, Webhook, Prompt Extension, or Hermes Package plugins in **Notion & Hermes Setup -> Agent Plugins**, or ask me in chat to create one!"
                )
            lines = [f"**Installed Agent Plugins ({len(plugins_list)}):**"]
            for p in plugins_list[:25]:
                agents_lbl = ", ".join(p.get("target_agents") or ["hermes"])
                ptype = p.get("plugin_type", "prompt_extension")
                target = (
                    p.get("endpoint_url")
                    or p.get("package_ref")
                    or str(p.get("description") or "")[:80]
                )
                lines.append(
                    f"- `{p.get('name')}` (`{ptype}` · `{agents_lbl}`) {'[ON]' if p.get('enabled', True) else '[OFF]'} — {target}"
                )
            return _respond("\n".join(lines))

        if cmd == "/sync":
            res = cls.sync_profile_to_hermes(user)
            return _respond(
                res.get("message") or f"Profile `{profile}` synced to Hermes."
            )

        if cmd == "/review":
            from shared.hermes_autonomous_reviewer import (
                HermesAutonomousCEFRReviewer,
                ManualEditTracker,
            )

            if arg.lower() in ("now", "run", "cefr"):
                rep = HermesAutonomousCEFRReviewer.review_recent_cefr_materials(
                    trigger=f"slash_command:{user.username}"
                )
                details_str = (
                    "\n".join(f"- {d}" for d in (rep.get("details") or []))
                    or "- All checked items look good!"
                )
                return _respond(
                    f"**Autonomous CEFR Quality Review Completed (`{profile}`):**\n"
                    f"- Flashcards checked: **{rep['flashcards_checked']}** · Fixed: **{rep['flashcards_fixed']}** · Protected (manual edit): **{rep['flashcards_skipped_manual']}**\n"
                    f"- Colab GPU photos queued: **{rep['flashcard_images_queued']}**\n"
                    f"- Simulations checked: **{rep['simulations_checked']}** · Fixed: **{rep['simulations_fixed']}** · Protected (manual edit): **{rep['simulations_skipped_manual']}**\n\n"
                    f"{details_str}"
                )

            runs = ManualEditTracker.get_recent_review_runs(limit=5)
            if not runs:
                return _respond(
                    "**Autonomous CEFR Reviews:** No background runs recorded yet. "
                    "Hermes automatically audits CEFR Materials every 30 minutes and after every scheduled generation "
                    "(always preserving manual edits). Run `/review now` to trigger an immediate audit."
                )
            lines = [
                "**Recent Autonomous CEFR Quality Reviews (manual edits always preserved):**"
            ]
            for run in runs:
                lines.append(
                    f"- `{str(run.get('timestamp') or '')[:16]}` ({run.get('trigger', 'periodic')}): "
                    f"FC {run.get('flashcards_fixed', 0)}/{run.get('flashcards_checked', 0)} fixed "
                    f"({run.get('flashcards_skipped_manual', 0)} manual protected), "
                    f"Sims {run.get('simulations_fixed', 0)}/{run.get('simulations_checked', 0)} fixed, "
                    f"{run.get('flashcard_images_queued', 0)} GPU imgs queued"
                )
            lines.append(
                "\nRun `/review now` anytime to audit pending CEFR drafts immediately."
            )
            return _respond("\n".join(lines))

        if cmd == "/compress":
            hist = StaffIntegrationsService.get_hermes_chat_history(user)
            if len(hist) <= 4:
                return _respond(
                    "Current conversation is already compact (nothing to compress)."
                )
            kept = hist[-4:]
            store = StaffIntegrationsService._get_raw_store(user)
            store["hermes_chat_history"] = kept
            StaffIntegrationsService._save_raw_store(user, store)
            return _respond(
                f"Compressed dashboard context: kept the last {len(kept)} messages (trimmed {len(hist) - len(kept)} older turns).",
                extra={"compressed": True},
            )

        return None

    @classmethod
    def send_chat_message(
        cls,
        user,
        message: str,
        session_id: Optional[str] = None,
        display_message: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Sends a command/prompt directly from the Dashboard to Hermes Agent with:
          - Full Telegram-style slash commands (/help, /new, /sessions, /status, /model, /notion, /catalog, /students, /jobs, /skills, /sync, /compress, /clear)
          - Ability to continue inside any clicked 'Recent Hermes Session' via session_id
          - Per-account live Notion workspace awareness (including Wikis)
          - Real execution of Tati_AI + Notion actions
        """
        from shared.cache import invalidate_staff_config_cache
        from shared.integrations_service import StaffIntegrationsService

        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValueError("Message cannot be empty.")
        history_user_msg = (display_message or clean_msg).strip()

        # 0. Intercept Telegram-style slash commands for both Teacher Tatiana and Programmer
        if clean_msg.startswith("/"):
            cmd_res = cls._handle_slash_command(user, clean_msg, session_id=session_id)
            if cmd_res is not None:
                return cmd_res

        cfg = StaffIntegrationsService.get_public_config(user)
        notion_cfg = cfg.get("notion") or {}
        profile = cls._resolve_profile_name(user)
        base_url = cls._get_api_base_url()

        now_iso = datetime.now(timezone.utc).isoformat()
        explicit_session_id = (session_id or "").strip() or None
        history = StaffIntegrationsService.get_hermes_chat_history(user)

        if not base_url:
            reply_text = (
                "Hermes Gateway API is not connected yet (`HERMES_API_URL` is not configured in the server environment). "
                "Your Notion pages, AI provider/model, and channel preferences are already saved for your account "
                f"(profile `{profile}`). Once `HERMES_API_URL` is enabled on the VPS, messages sent here will execute directly on Hermes!"
            )
            updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                user, history_user_msg, reply_text, status="offline"
            )
            return {
                "ok": False,
                "gateway_online": False,
                "profile": profile,
                "reply": reply_text,
                "history": updated_history,
                "timestamp": now_iso,
            }

        profile_url = cls._profile_base_url(base_url, profile)
        headers = cls._build_headers()

        notion_token = StaffIntegrationsService.get_decrypted_secret(
            user, "notion_api_key"
        )
        hermes_cfg = cfg.get("hermes") or {}
        large_ctx = str(hermes_cfg.get("context_mode") or "large").lower() != "compact"
        max_ctx_turns = max(
            4,
            min(
                int(hermes_cfg.get("max_context_turns") or (20 if large_ctx else 6)), 40
            ),
        )

        notion_context, live_items = cls._build_compact_notion_context(
            user, notion_cfg, user_query=clean_msg, large_context=large_ctx
        )
        system_content = cls._build_hermes_system_prompt(
            user=user,
            cfg=cfg,
            notion_context=notion_context,
            has_notion_token=bool(notion_token),
            user_query=clean_msg,
        )

        # Stable memory scope key per staff user; actual transcript stays pinned to ONE persistent session_id
        session_key = f"tati_dash_{profile}_{str(getattr(user, 'username', 'staff')).strip().lower()}"
        deleted_set = cls._get_deleted_sessions_set(user)
        stored_default_sid = StaffIntegrationsService.get_hermes_active_session_id(user)
        if stored_default_sid and stored_default_sid in deleted_set:
            stored_default_sid = None
            StaffIntegrationsService.set_hermes_active_session_id(user, None)

        target_session_id = explicit_session_id or stored_default_sid

        # Build fallback OpenAI messages array sized for large-context models (default 20 turns x 2500 chars)
        turn_char_cap = 2500 if large_ctx else 400
        context_turns = history[-max_ctx_turns:]
        if explicit_session_id:
            try:
                sess_detail = cls.get_session_detail(user, explicit_session_id)
                if sess_detail.get("ok") and sess_detail.get("messages"):
                    context_turns = sess_detail["messages"][-max_ctx_turns:]
            except Exception:
                pass

        messages_payload: List[Dict[str, str]] = [
            {"role": "system", "content": system_content}
        ]
        for turn in context_turns:
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                content_snip = str(turn["content"])[:turn_char_cap]
                if (
                    "grown too large" not in content_snip
                    and "not connected yet" not in content_snip
                ):
                    messages_payload.append(
                        {"role": turn["role"], "content": content_snip}
                    )
        messages_payload.append({"role": "user", "content": clean_msg})

        executed_actions: List[Dict[str, Any]] = []

        try:
            with httpx.Client(timeout=httpx.Timeout(300.0, connect=15.0)) as client:
                # Lazily create ONE persistent session for default Dashboard chat if none exists yet
                if not target_session_id:
                    created_sid = cls._create_remote_session_id(
                        client,
                        base_url,
                        profile_url,
                        headers,
                        title=history_user_msg[:80],
                    )
                    if created_sid:
                        target_session_id = created_sid
                        StaffIntegrationsService.set_hermes_active_session_id(
                            user, created_sid
                        )

                res, effective_session_id = cls._send_session_turn(
                    client,
                    base_url,
                    profile_url,
                    headers,
                    target_session_id=target_session_id,
                    user_message=clean_msg,
                    system_prompt=system_content,
                    fallback_messages=messages_payload,
                    session_key=session_key,
                    allow_recreate_on_404=not bool(explicit_session_id),
                    recreate_title=clean_msg[:80],
                )
                if not explicit_session_id and effective_session_id:
                    StaffIntegrationsService.set_hermes_active_session_id(
                        user, effective_session_id
                    )

                # Auto-recover from Hermes 409 `unknown_execution` (happens after an unclean Hermes
                # container restart mid-turn): acknowledge the lost turn via `/discard` and retry once.
                if (
                    res.status_code == 409
                    and "unknown_execution" in (res.text or "").lower()
                ):
                    stuck_sid = effective_session_id or target_session_id
                    logger.warning(
                        f"[Hermes] Session '{stuck_sid}' returned 409 unknown_execution; auto-recovering via /discard..."
                    )
                    try:
                        cls._send_session_turn(
                            client,
                            base_url,
                            profile_url,
                            headers,
                            target_session_id=stuck_sid,
                            user_message="/discard",
                            system_prompt="",
                            fallback_messages=[{"role": "user", "content": "/discard"}],
                            session_key=session_key,
                            allow_recreate_on_404=False,
                        )
                    except Exception as disc_err:
                        logger.debug(
                            f"[Hermes] /discard failed for '{stuck_sid}': {disc_err}"
                        )
                    res, effective_session_id = cls._send_session_turn(
                        client,
                        base_url,
                        profile_url,
                        headers,
                        target_session_id=stuck_sid,
                        user_message=clean_msg,
                        system_prompt=system_content,
                        fallback_messages=messages_payload,
                        session_key=session_key,
                        allow_recreate_on_404=not bool(explicit_session_id),
                        recreate_title=clean_msg[:80],
                    )
                    # If the same session is still stuck in 409, rotate to a fresh session (when not pinned)
                    if (
                        res.status_code == 409
                        and "unknown_execution" in (res.text or "").lower()
                        and not explicit_session_id
                    ):
                        fresh_sid = cls._create_remote_session_id(
                            client,
                            base_url,
                            profile_url,
                            headers,
                            title=history_user_msg[:80],
                        )
                        if fresh_sid:
                            target_session_id = fresh_sid
                            StaffIntegrationsService.set_hermes_active_session_id(
                                user, fresh_sid
                            )
                            res, effective_session_id = cls._send_session_turn(
                                client,
                                base_url,
                                profile_url,
                                headers,
                                target_session_id=fresh_sid,
                                user_message=clean_msg,
                                system_prompt=system_content,
                                fallback_messages=messages_payload,
                                session_key=session_key,
                                allow_recreate_on_404=False,
                                recreate_title=clean_msg[:80],
                            )

                if res.status_code != 200:
                    err_txt = res.text[:300]
                    reply_text = (
                        f"Hermes API returned status {res.status_code}: {err_txt}"
                    )
                    updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                        user, clean_msg, reply_text, status="error"
                    )
                    return {
                        "ok": False,
                        "gateway_online": True,
                        "profile": profile,
                        "active_session_id": effective_session_id or target_session_id,
                        "reply": reply_text,
                        "history": updated_history,
                        "timestamp": now_iso,
                    }

                data = res.json()
                reply_text = (
                    cls._extract_reply_from_completion(data)
                    or "(Empty response from Hermes)"
                )

                # Auto-recover once with a compact prompt INSIDE the same session if Hermes hit a context limit
                if (
                    "grown too large" in reply_text.lower()
                    or "couldn't shrink it" in reply_text.lower()
                ):
                    minimal_messages = [
                        {"role": "system", "content": system_content[:1800]},
                        {"role": "user", "content": clean_msg},
                    ]
                    retry_res, effective_session_id = cls._send_session_turn(
                        client,
                        base_url,
                        profile_url,
                        headers,
                        target_session_id=effective_session_id or target_session_id,
                        user_message=clean_msg,
                        system_prompt=system_content[:1800],
                        fallback_messages=minimal_messages,
                        session_key=session_key,
                    )
                    if retry_res.status_code == 200:
                        retry_reply = cls._extract_reply_from_completion(
                            retry_res.json()
                        )
                        if retry_reply:
                            reply_text = retry_reply

                # Execute any [TATI_ACTION]{...}[/TATI_ACTION] (or legacy [NOTION_ACTION]) via Tati_AI & Notion APIs
                if _ACTION_TAG_RE.search(reply_text):
                    from shared.hermes_tati_tools import HermesTatiToolExecutor

                    def _format_action_summary(act_res: Dict[str, Any]) -> str:
                        act_type = act_res.get("action") or "action"
                        if not act_res.get("ok"):
                            return f"Action `{act_type}` failed: {act_res.get('error')}"
                        if act_type == "tati_create_flashcard_deck":
                            colab_note = ""
                            if act_res.get("colab_images_queued"):
                                colab_note = " — Google Colab GPU images queued in background (~40-60s)."
                            elif (
                                act_res.get("colab_images_status")
                                == "colab_disabled_in_env"
                            ):
                                colab_note = " — English image prompts saved (Colab CLI disabled in local env; auto-runs on VPS)."
                            lvls_list = act_res.get("levels") or []
                            lvl_str = (
                                ", ".join(lvls_list)
                                if len(lvls_list) > 1
                                else str(act_res.get("level") or "")
                            )
                            lvl_lbl = "levels" if len(lvls_list) > 1 else "level"
                            return (
                                f"Flashcard deck created in Tati_AI ({act_res.get('status_label', 'Draft')}): "
                                f"\"{act_res.get('title')}\" ({act_res.get('card_count', 0)} cards, {lvl_lbl} {lvl_str}){colab_note}"
                            )
                        if act_type == "tati_update_flashcard_deck":
                            colab_note = ""
                            if act_res.get("colab_images_queued"):
                                colab_note = " — Google Colab GPU SDXL image regeneration queued automatically in background."
                            elif (
                                act_res.get("colab_images_status")
                                == "colab_disabled_in_env"
                            ):
                                colab_note = " — Updated image prompts saved (Colab CLI disabled in this env)."
                            return (
                                f"Flashcard deck updated in Tati_AI: \"{act_res.get('title')}\" "
                                f"({act_res.get('cards_modified', 0)} card(s) modified of {act_res.get('card_count', 0)}){colab_note}"
                            )
                        if act_type == "tati_regenerate_deck_images":
                            if act_res.get("colab_images_queued"):
                                return (
                                    f"Google Colab GPU image regeneration queued for \"{act_res.get('title')}\" "
                                    f"({act_res.get('card_count', 0)} cards). Photos will update live automatically!"
                                )
                            return (
                                f"Image regeneration requested for \"{act_res.get('title')}\": "
                                f"{act_res.get('colab_images_message') or act_res.get('colab_images_status')}"
                            )
                        if act_type == "tati_propose_learning_trail":
                            return (
                                f"Learning Trail created in Tati_AI ({act_res.get('status_label', 'Draft (Locked for Review)')}): "
                                f"\"{act_res.get('title')}\" ({act_res.get('phase_count', 0)} phase(s), "
                                f"{act_res.get('step_count', 0)} step(s), applied to {act_res.get('updated_count', 0)} student(s) at level {act_res.get('level')})."
                            )
                        if act_type == "tati_create_simulation":
                            return (
                                f"Simulation created in Tati_AI ({act_res.get('status_label', 'Draft')}): "
                                f"\"{act_res.get('title')}\" (level {act_res.get('level')})."
                            )
                        if act_type in ("tati_create_game", "tati_create_news"):
                            return (
                                f"Created in Tati_AI ({act_res.get('status_label', 'Draft')}): "
                                f"\"{act_res.get('title')}\"."
                            )
                        if act_type == "tati_generate_student_exam":
                            return (
                                f"Exam generated in Tati_AI ({act_res.get('status_label')}): "
                                f"{act_res.get('title')}."
                            )
                        if act_type == "notion_create_page":
                            return f"Notion page created: \"{act_res.get('title')}\" — {act_res.get('url')}"
                        if act_type == "notion_append_blocks":
                            return f"Added {act_res.get('blocks_added', 0)} block(s) to Notion page {act_res.get('page_id')}."
                        if act_type in (
                            "tati_send_whatsapp_message",
                            "tati_generate_pdf_document",
                            "tati_manage_whatsapp_schedule",
                        ):
                            return str(
                                act_res.get("message")
                                or f"Ação `{act_type}` concluída com sucesso."
                            )
                        if act_type in (
                            "tati_publish_material",
                            "tati_update_simulation",
                            "tati_delete_simulation",
                            "tati_update_game",
                            "tati_delete_game",
                            "tati_update_news",
                            "tati_delete_news",
                            "tati_delete_flashcard_deck",
                            "tati_create_podcast",
                            "tati_create_rag_material",
                            "tati_toggle_student_trail_lock",
                            "tati_reply_feedback",
                            "tati_update_bug_report",
                            "tati_send_notification",
                            "tati_update_prompt",
                            "tati_update_student_notes",
                            "tati_manage_skill",
                            "tati_manage_mcp",
                            "tati_manage_plugin",
                        ):
                            return f"`{act_type}` ({act_res.get('status_label', 'Done')}): {act_res.get('title') or act_res.get('id') or 'completed'}."
                        if act_res.get("message"):
                            return str(act_res.get("message"))
                        return ""

                    def _run_action_blocks(
                        raw_text: str,
                    ) -> Tuple[str, List[str], List[str]]:
                        matches = list(_ACTION_TAG_RE.finditer(raw_text))
                        vis = _ACTION_TAG_RE.sub("", raw_text).strip()
                        summaries: List[str] = []
                        followups: List[str] = []
                        followup_cap = 32000 if large_ctx else 12000
                        for m in matches[:10]:
                            try:
                                action_obj = json.loads(m.group(1))
                            except Exception:
                                continue
                            act_res = HermesTatiToolExecutor.execute(
                                user=user,
                                action_obj=action_obj,
                                notion_token=notion_token,
                                notion_cfg=notion_cfg,
                                live_items=live_items,
                            )
                            executed_actions.append(act_res)
                            if act_res.get("needs_followup") and act_res.get("ok"):
                                followups.append(
                                    json.dumps(act_res, ensure_ascii=False)[
                                        :followup_cap
                                    ]
                                )
                            else:
                                line = _format_action_summary(act_res)
                                if line:
                                    summaries.append(line)
                        return vis, summaries, followups

                    visible_reply, action_summaries, followup_payloads = (
                        _run_action_blocks(reply_text)
                    )

                    # Multi-step follow-up loop (up to 5 hops in large context mode, 2 in compact),
                    # ALWAYS running inside the SAME effective_session_id (zero extra sessions created!)
                    synth_system = (
                        "You are Hermes Agent inside Tati_AI and you are ALREADY FULLY AUTHORIZED. "
                        "Emit plain-text [TATI_ACTION]{...}[/TATI_ACTION] blocks whenever additional Tati_AI, Notion, Skill, or Instinct actions are needed.\n"
                        "Use the retrieved tool data to complete the user's request thoroughly right now.\n"
                        "RULES:\n"
                        "1. ALL student-facing titles/terms/explanations/distractors/image_prompts/trail steps MUST be in natural ENGLISH.\n"
                        "2. NEVER put Markdown images (![...](...)) or URLs inside explanation/back. For `image_prompt`, write clean text-free English scenes.\n"
                        "3. You can chain any Tati_AI tool (`tati_list_activities`, `tati_list_topics_by_level`, `tati_analyze_student_performance`, "
                        "`tati_get_platform_overview`, `tati_create_flashcard_deck`, `tati_update_flashcard_deck`, `tati_regenerate_deck_images`, "
                        "`tati_propose_learning_trail`, `tati_create_simulation`, `tati_create_game`, `tati_create_news`, `tati_create_podcast`, "
                        "`tati_publish_material`, `tati_create_rag_material`, `tati_reply_feedback`, `tati_send_notification`, "
                        "`tati_read_uploaded_file`, `tati_generate_pdf_document`, `tati_send_whatsapp_message`, "
                        "`tati_list_whatsapp_allowed_groups`, `tati_manage_whatsapp_schedule`, `tati_update_prompt`, "
                        "`tati_manage_skill`, `instinct_delegate`, etc.).\n"
                        "4. You DO have native PDF generation (`tati_generate_pdf_document`)! NEVER claim you lack PDF generation, and NEVER pass `/opt/data/...` spillover paths as `file_path`.\n"
                        "5. Otherwise present a clear, well-structured answer in the user's language (Portuguese or English)."
                    )
                    max_hops = 5 if large_ctx else 2
                    hop = 0
                    while followup_payloads and hop < max_hops:
                        hop += 1
                        synth_user_msg = (
                            "Retrieved Tati_AI tool data:\n"
                            + "\n".join(followup_payloads)
                            + f"\n\nOriginal user request: {clean_msg}\n"
                            "Now execute the requested [TATI_ACTION] (or answer concisely if no further action is needed)."
                        )
                        synth_messages = [
                            {"role": "system", "content": synth_system},
                            {"role": "user", "content": synth_user_msg},
                        ]
                        synth_res, effective_session_id = cls._send_session_turn(
                            client,
                            base_url,
                            profile_url,
                            headers,
                            target_session_id=effective_session_id or target_session_id,
                            user_message=synth_user_msg,
                            system_prompt=synth_system,
                            fallback_messages=synth_messages,
                            session_key=session_key,
                        )
                        followup_payloads = []
                        if synth_res.status_code == 200:
                            synth_text = cls._extract_reply_from_completion(
                                synth_res.json()
                            )
                            if synth_text:
                                if _ACTION_TAG_RE.search(synth_text):
                                    vis2, sum2, next_followups = _run_action_blocks(
                                        synth_text
                                    )
                                    visible_reply = vis2 or visible_reply
                                    action_summaries.extend(sum2)
                                    followup_payloads = next_followups
                                else:
                                    visible_reply = synth_text.strip()

                    if action_summaries:
                        summary_block = "\n".join(f"- {s}" for s in action_summaries)
                        reply_text = (
                            f"{visible_reply}\n\n{summary_block}".strip()
                            if visible_reply
                            else summary_block
                        )
                    elif visible_reply:
                        reply_text = visible_reply
                    else:
                        reply_text = "Ação concluída com sucesso!"

                # Garantia absoluta: nunca vazar blocos internos [TATI_ACTION]...[/TATI_ACTION] na resposta visível
                if _ACTION_TAG_RE.search(reply_text or ""):
                    cleaned_final = _ACTION_TAG_RE.sub("", reply_text or "").strip()
                    reply_text = cleaned_final or "Ação executada com sucesso!"

                if explicit_session_id:
                    updated_history = history
                else:
                    updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                        user,
                        history_user_msg,
                        reply_text,
                        status="ok",
                        actions=executed_actions,
                    )
                invalidate_staff_config_cache(getattr(user, "username", None))
                return {
                    "ok": True,
                    "gateway_online": True,
                    "profile": profile,
                    "in_remote_session": bool(explicit_session_id),
                    "active_session_id": effective_session_id or target_session_id,
                    "model_used": data.get("model") or "hermes-agent",
                    "reply": reply_text,
                    "actions": executed_actions,
                    "notion_actions": executed_actions,
                    "history": updated_history,
                    "timestamp": now_iso,
                }
        except httpx.ConnectError:
            reply_text = (
                f"Could not connect to Hermes API at `{base_url}`. "
                "Check that `hermes gateway` is running with `api_server` enabled on the VPS."
            )
            updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                user, history_user_msg, reply_text, status="offline"
            )
            return {
                "ok": False,
                "gateway_online": False,
                "profile": profile,
                "reply": reply_text,
                "history": updated_history,
                "timestamp": now_iso,
            }
        except httpx.TimeoutException:
            logger.warning(
                f"[Hermes] Chat timeout for '{user.username}' (session={target_session_id})"
            )
            reply_text = (
                "Hermes demorou mais do que o esperado para responder (o provedor de IA pode estar sob alta demanda momentânea). "
                "Tente reenviar a mensagem em alguns segundos — sua sessão continua preservada."
            )
            updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                user, history_user_msg, reply_text, status="error"
            )
            return {
                "ok": False,
                "gateway_online": True,
                "profile": profile,
                "active_session_id": target_session_id,
                "reply": reply_text,
                "history": updated_history,
                "timestamp": now_iso,
            }
        except Exception as e:
            logger.warning(f"[Hermes] Chat error for '{user.username}': {e}")
            reply_text = f"Error communicating with Hermes: {e}"
            updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                user, history_user_msg, reply_text, status="error"
            )
            return {
                "ok": False,
                "gateway_online": False,
                "profile": profile,
                "reply": reply_text,
                "history": updated_history,
                "timestamp": now_iso,
            }


    _JOBS_CACHE_PREFIX = "tati:hermes:bg_jobs:v1:"
    _JOBS_TTL_SECONDS = 86400 * 7

    @classmethod
    def _jobs_cache_key(cls, username: str) -> str:
        return f"{cls._JOBS_CACHE_PREFIX}{str(username or '').strip().lower()}"

    @classmethod
    def _load_jobs_list(cls, user) -> List[Dict[str, Any]]:
        from django.core.cache import cache

        uname = str(getattr(user, "username", "") or "").strip().lower()
        if not uname:
            return []
        try:
            cached = cache.get(cls._jobs_cache_key(uname))
            if isinstance(cached, list):
                return list(cached)
        except Exception:
            pass
        prof = getattr(user, "profile", None)
        if isinstance(prof, dict):
            store = prof.get("staff_integrations")
            if isinstance(store, dict) and isinstance(
                store.get("hermes_bg_jobs"), list
            ):
                return list(store["hermes_bg_jobs"])
        return []

    @classmethod
    def _save_jobs_list(cls, user, jobs: List[Dict[str, Any]]) -> None:
        from django.core.cache import cache
        from shared.integrations_service import StaffIntegrationsService

        uname = str(getattr(user, "username", "") or "").strip().lower()
        capped = jobs[:20]
        if uname:
            try:
                cache.set(
                    cls._jobs_cache_key(uname), capped, timeout=cls._JOBS_TTL_SECONDS
                )
            except Exception:
                pass
        try:
            # Mirror compact metadata in staff_integrations so history survives Redis restarts
            store = StaffIntegrationsService._get_raw_store(user)
            compact = []
            for j in capped[:15]:
                compact.append(
                    {
                        "job_id": j.get("job_id"),
                        "status": j.get("status"),
                        "prompt": str(j.get("prompt") or "")[:300],
                        "reply_preview": str(j.get("reply_preview") or "")[:400],
                        "reply": str(j.get("reply") or "")[:3500],
                        "actions": (j.get("actions") or [])[:6],
                        "dashboard_url": j.get("dashboard_url")
                        or "/dashboard?tab=agent",
                        "dashboard_label": j.get("dashboard_label")
                        or "Verificar resultado",
                        "session_id": j.get("session_id"),
                        "source": j.get("source") or "floating_widget",
                        "created_at": j.get("created_at"),
                        "finished_at": j.get("finished_at"),
                        "error": j.get("error"),
                    }
                )
            store["hermes_bg_jobs"] = compact
            StaffIntegrationsService._save_raw_store(user, store)
        except Exception as exc:
            logger.debug(f"[Hermes BG] Profile mirror skipped: {exc}")

    _STALE_JOB_TIMEOUT_SECONDS = 420

    @classmethod
    def _reap_stale_running_jobs(
        cls, user, jobs: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """Marks orphaned `running` jobs (e.g., left behind by a server restart) as `failed`."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        changed = False
        for job in jobs:
            if not isinstance(job, dict) or job.get("status") != "running":
                continue
            raw_created = str(job.get("created_at") or "").strip()
            age_secs: Optional[float] = None
            if raw_created:
                try:
                    dt = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    age_secs = (now_dt - dt).total_seconds()
                except Exception:
                    age_secs = None
            if age_secs is None or age_secs >= cls._STALE_JOB_TIMEOUT_SECONDS:
                msg = "Execução interrompida (reinício do servidor ou tempo limite excedido). Pode reenviar a mensagem."
                job["status"] = "failed"
                job["finished_at"] = now_iso
                job["error"] = msg
                job["reply"] = msg
                job["reply_preview"] = msg
                changed = True
        if changed:
            cls._save_jobs_list(user, jobs)
        return jobs

    @classmethod
    def list_background_jobs(cls, user, limit: int = 15) -> List[Dict[str, Any]]:
        jobs = cls._reap_stale_running_jobs(user, cls._load_jobs_list(user))
        return jobs[: max(1, min(int(limit or 15), 20))]

    @classmethod
    def get_background_job(cls, user, job_id: str) -> Optional[Dict[str, Any]]:
        jid = str(job_id or "").strip()
        if not jid:
            return None
        for job in cls._reap_stale_running_jobs(user, cls._load_jobs_list(user)):
            if str(job.get("job_id") or "") == jid:
                return job
        return None

    @classmethod
    def enqueue_background_chat(
        cls,
        user,
        message: str,
        *,
        display_message: Optional[str] = None,
        session_id: Optional[str] = None,
        source: str = "floating_widget",
        run_sync_for_tests: bool = False,
    ) -> Dict[str, Any]:
        """
        Accepts a command/prompt from Taty's Agent floating pop-up or Dashboard, immediately
        registers a tracked background job, executes it asynchronously in a daemon worker,
        and notifies the staff user in real time (DB Notification + SSE/WebSocket push) when done.
        """
        import threading
        import uuid
        from django.contrib.auth import get_user_model
        from django.db import close_old_connections

        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValueError("Digite uma mensagem para o Taty's Agent.")
        visible_prompt = (display_message or clean_msg).strip()

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        now_iso = datetime.now(timezone.utc).isoformat()
        username = str(getattr(user, "username", "") or "")
        job_record: Dict[str, Any] = {
            "job_id": job_id,
            "status": "running",
            "prompt": visible_prompt[:1000],
            "reply_preview": "",
            "reply": "",
            "actions": [],
            "dashboard_url": "/dashboard?tab=agent",
            "dashboard_label": "Abrir Taty's Agent",
            "session_id": session_id,
            "source": str(source or "floating_widget")[:40],
            "created_at": now_iso,
            "finished_at": None,
            "error": None,
        }

        jobs = cls._load_jobs_list(user)
        jobs.insert(0, job_record)
        cls._save_jobs_list(user, jobs)

        def _worker():
            close_old_connections()
            User = get_user_model()
            fresh_user = User.objects.filter(username=username).first() or user
            finished_iso = datetime.now(timezone.utc).isoformat()
            final_status = "completed"
            reply_text = ""
            actions: List[Dict[str, Any]] = []
            err_msg: Optional[str] = None
            dash_url = "/dashboard?tab=agent"
            dash_label = "Abrir Taty's Agent"
            eff_session_id = session_id

            try:
                res = cls.send_chat_message(
                    fresh_user,
                    clean_msg,
                    session_id=session_id,
                    display_message=visible_prompt,
                )
                reply_text = str(res.get("reply") or "").strip()
                actions = list(res.get("actions") or [])
                eff_session_id = res.get("active_session_id") or session_id
                if not res.get("ok"):
                    final_status = "failed"
                    err_msg = reply_text or "Não foi possível concluir a tarefa."
                for act in actions:
                    if isinstance(act, dict) and act.get("dashboard_url"):
                        dash_url = str(act["dashboard_url"])
                        dash_label = str(
                            act.get("dashboard_label") or "Verificar resultado"
                        )
                        break
            except Exception as exc:
                final_status = "failed"
                err_msg = str(exc)
                reply_text = f"Erro ao executar tarefa em segundo plano: {exc}"
                try:
                    from shared.integrations_service import StaffIntegrationsService

                    StaffIntegrationsService.append_hermes_chat_turn(
                        fresh_user, clean_msg, reply_text, status="error"
                    )
                except Exception:
                    pass
            finally:
                finished_iso = datetime.now(timezone.utc).isoformat()

            preview_src = re.sub(r"\s+", " ", reply_text or err_msg or "").strip()
            reply_preview = (
                (preview_src[:220] + "...") if len(preview_src) > 220 else preview_src
            )

            # Update job state in cache + profile
            fresh_user = User.objects.filter(username=username).first() or fresh_user
            cur_jobs = cls._load_jobs_list(fresh_user)
            updated_entry = {
                **job_record,
                "status": final_status,
                "reply": reply_text,
                "reply_preview": reply_preview,
                "actions": actions,
                "dashboard_url": dash_url,
                "dashboard_label": dash_label,
                "session_id": eff_session_id,
                "finished_at": finished_iso,
                "error": err_msg,
            }
            replaced = False
            for idx, item in enumerate(cur_jobs):
                if str(item.get("job_id") or "") == job_id:
                    cur_jobs[idx] = updated_entry
                    replaced = True
                    break
            if not replaced:
                cur_jobs.insert(0, updated_entry)
            cls._save_jobs_list(fresh_user, cur_jobs)
            try:
                from shared.cache import invalidate_staff_config_cache

                invalidate_staff_config_cache(fresh_user.username)
            except Exception:
                pass

            # Persist in-app notification & push real-time SSE/WebSocket events to Tatiana / Programmer
            notif_title = (
                "Taty's Agent concluiu sua tarefa"
                if final_status == "completed"
                else "Taty's Agent encontrou um aviso"
            )
            prompt_short = (
                (clean_msg[:80] + "...") if len(clean_msg) > 80 else clean_msg
            )
            notif_body = (
                f'Pedido: "{prompt_short}"\n{reply_preview}'
                if reply_preview
                else f'Pedido "{prompt_short}" finalizado — clique para verificar.'
            )
            notif_id = None
            try:
                from apps.notifications.models import Notification

                notif = Notification.objects.create(
                    username=fresh_user.username,
                    category="agent",
                    title=notif_title,
                    body=notif_body[:1000],
                )
                notif_id = str(notif.id)
            except Exception as notif_err:
                logger.debug(f"[Hermes BG] DB Notification skipped: {notif_err}")

            try:
                from apps.notifications.realtime.websocket import notify_user

                notify_user(
                    fresh_user.username,
                    "in_app_notification",
                    {
                        "id": notif_id or job_id,
                        "title": notif_title,
                        "body": notif_body[:400],
                        "category": "agent",
                        "url": dash_url,
                        "created_at": finished_iso,
                    },
                )
                notify_user(
                    fresh_user.username,
                    "hermes_job_completed",
                    {
                        "job_id": job_id,
                        "status": final_status,
                        "prompt": clean_msg[:300],
                        "reply": reply_text,
                        "reply_preview": reply_preview,
                        "actions": actions,
                        "dashboard_url": dash_url,
                        "dashboard_label": dash_label,
                        "session_id": eff_session_id,
                        "finished_at": finished_iso,
                        "error": err_msg,
                    },
                )
            except Exception as ws_err:
                logger.debug(f"[Hermes BG] Realtime notify skipped: {ws_err}")
            finally:
                close_old_connections()

        if run_sync_for_tests:
            _worker()
            final_job = cls.get_background_job(user, job_id) or job_record
            return {
                "ok": True,
                "job": final_job,
                "job_id": job_id,
                "status": final_job.get("status"),
            }

        t = threading.Thread(target=_worker, name=f"hermes-bg-{job_id}", daemon=True)
        t.start()
        return {
            "ok": True,
            "job_id": job_id,
            "status": "running",
            "job": job_record,
            "message": "Tarefa enviada para segundo plano! Pode continuar usando o sistema que eu te aviso assim que terminar.",
        }
