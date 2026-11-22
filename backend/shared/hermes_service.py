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
        "command": "/students",
        "usage": "/students [level or name]",
        "description": "List active Tati_AI students with CEFR level, streak and XP.",
        "category": "tati",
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
        "description": "List installed skills on the Hermes Agent server.",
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
    return _PROVIDER_BY_ID.get((provider_id or "").strip().lower(), _PROVIDER_BY_ID["openrouter"])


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
        return cls._read_env_fallback("HERMES_API_URL").rstrip("/")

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
        explicit = re.sub(r"[^a-z0-9_\-]", "", str(hermes_cfg.get("profile_name") or "").lower().strip())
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
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """
        Builds a compact, high-signal Notion directory using the user's OWN saved
        Notion API key (combining mapped pages + live accessible Notion items including Wikis)
        while staying strictly under ~1,400 chars so small-context models never overflow.
        """
        from shared.integrations_service import StaffIntegrationsService
        from shared.notion_client import NotionClient

        token = StaffIntegrationsService.get_decrypted_secret(user, "notion_api_key")
        mapped_pages = [
            p for p in (notion_cfg.get("pages") or [])
            if isinstance(p, dict) and p.get("enabled", True)
        ]

        if not token:
            return "NOTION STATUS: NOT CONNECTED (user has not saved a Notion Integration Secret yet).", []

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
            mapped_pages[0].get("page_id") if mapped_pages else (live_items[0].get("page_id") if live_items else "")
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

        if mapped_pages:
            lines.append("Selected Pages (subpages inside these are automatically authorized):")
            for p in mapped_pages[:10]:
                pid = p.get("page_id") or ""
                lines.append(f"- [{p.get('category', 'general')}] {p.get('title', 'Untitled')} ({pid})")

        # Pick top 8 most relevant live items (query matches + Wikis first) to keep tokens tiny
        query_words = [w for w in re.findall(r"[a-zA-Z0-9À-ÿ]{3,}", (user_query or "").lower())]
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
            if len(ranked) >= 8:
                break
        for it in live_items:
            if len(ranked) >= 8:
                break
            pid = it.get("page_id", "")
            if pid in seen:
                continue
            if it.get("is_wiki") or len(ranked) < 8:
                ranked.append(it)
                seen.add(pid)

        if ranked:
            lines.append("Top Accessible Pages/Wikis:")
            for it in ranked[:8]:
                crumb = f"{it['parent_title']} > {it['title']}" if it.get("parent_title") else it["title"]
                tag = "wiki" if it.get("is_wiki") else it.get("resource_type", "page")
                lines.append(f"- [{tag}] {crumb} ({it['page_id']})")

        # Smart pre-read: if user's message directly mentions a Notion page title (e.g. "IA Wiki"),
        # pre-fetch a compact excerpt so Hermes can create Tati_AI activities from it in 1 single fast turn!
        q_lower = (user_query or "").lower()
        if q_lower and live_items:
            matched_item = None
            # Prefer longest matching title (>= 4 chars) to avoid accidental matches
            candidates = [
                it for it in live_items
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
                        max_blocks=30,
                        include_subpages=True,
                        max_subpages=3,
                    )
                    if page_data.get("ok"):
                        excerpt = str(page_data.get("text") or "")[:1300]
                        child_pages = page_data.get("child_pages") or []
                        sub_hint = ""
                        if child_pages:
                            sub_list = ", ".join(
                                f"{cp.get('title')} ({cp.get('id')})" for cp in child_pages[:8]
                            )
                            sub_hint = f"\nSubpages inside '{page_data.get('title')}': {sub_list}"
                        lines.append(
                            f"\nPRE-LOADED CONTENT OF REFERENCED NOTION PAGE '{page_data.get('title')}' "
                            f"(id: {matched_item['page_id']}):{sub_hint}\n{excerpt}"
                        )
                except Exception as pre_err:
                    logger.debug(f"[Hermes] Pre-read referenced Notion page skipped: {pre_err}")

        return "\n".join(lines), live_items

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
        owner_name = cfg.get("account", {}).get("name") or user.username
        persona = str(hermes_cfg.get("persona_instructions") or "").strip()

        parts = [
            f"You are Hermes Agent inside the Tati_AI Dashboard assisting {owner_name} "
            f"(profile={cls._resolve_profile_name(user)}, provider={hermes_cfg.get('provider')}, "
            f"model={hermes_cfg.get('model')}, channel={hermes_cfg.get('channel')}).",
            "CRITICAL AUTHORIZATION & TOOL FORMAT FACT: You are ALREADY FULLY CONNECTED and AUTHORIZED to Tati_AI! "
            "NEVER call native function-calling tools (`tool_call`, `tool_search`, `manage_connections`, `terminal`, `browser`) "
            "for Tati_AI or Notion tasks — Tati_AI actions (`tati_*`, `notion_*`) are NOT native MCP/function tools! "
            "Instead, output a plain-text [TATI_ACTION]{...}[/TATI_ACTION] block directly in your normal text reply and the Tati_AI Dashboard executes it immediately. "
            "NEVER ask the user to authorize/connect Tati_AI or run `manage_connections`.",
            notion_context,
        ]
        # Give Hermes immediate visibility of recent existing Tati_AI flashcard decks AND pre-load full cards
        # if the user's message references a specific deck (turns a 2-step inspect+edit into 1 ultra-fast turn!)
        try:
            from apps.activities.models import Module

            recent_mods = list(
                Module.objects.all()
                .order_by("-created_at")
                .only("id", "title", "level", "flashcards", "is_published")[:15]
            )
            if recent_mods:
                deck_lines = [
                    "EXISTING TATI_AI FLASHCARD DECKS (editable directly via plain-text [TATI_ACTION] tati_update_flashcard_deck):"
                ]
                for m in recent_mods:
                    cnt = len(m.flashcards or [])
                    deck_lines.append(
                        f"- \"{m.title}\" (deck_id={m.id}, level={m.level}, cards={cnt}, {'published' if m.is_published else 'draft'})"
                    )
                parts.append("\n".join(deck_lines))

                # Smart deck pre-load when user mentions a specific deck by title or strong keyword overlap
                q_low = (user_query or "").strip().lower()
                if q_low:
                    q_tokens = set(re.findall(r"[a-zA-Z0-9]{3,}", q_low))
                    matched_mod = None
                    best_score = 0
                    for m in recent_mods:
                        t_low = (m.title or "").strip().lower()
                        if not t_low:
                            continue
                        if t_low in q_low or (len(t_low) >= 6 and t_low.split(":")[0].strip() in q_low):
                            matched_mod = m
                            best_score = 999
                            break
                        t_tokens = set(re.findall(r"[a-zA-Z0-9]{3,}", t_low)) - {"the", "and", "for", "english", "technical", "system"}
                        overlap = len(q_tokens & t_tokens)
                        if overlap >= 2 and overlap > best_score:
                            best_score = overlap
                            matched_mod = m
                    if matched_mod and isinstance(matched_mod.flashcards, list) and matched_mod.flashcards:
                        card_lines = [
                            f"PRE-LOADED CARDS OF REFERENCED DECK \"{matched_mod.title}\" (deck_id={matched_mod.id}, level={matched_mod.level}):",
                            "You ALREADY HAVE every card below! DO NOT call `tati_get_flashcard_deck`, `tool_call`, or `tool_search`. "
                            "If the user asked to edit/improve this deck, emit ONE plain-text [TATI_ACTION]{\"action\":\"tati_update_flashcard_deck\",\"deck_id\":\""
                            f"{matched_mod.id}\",\"regenerate_images\":true,\"overwrite_images\":true,\"card_updates\":[...]}}[/TATI_ACTION] block RIGHT NOW in this reply!",
                        ]
                        for c_idx, c in enumerate(matched_mod.flashcards[:25]):
                            if not isinstance(c, dict):
                                continue
                            f_txt = str(c.get("front") or "")[:60]
                            e_txt = str(c.get("explanation") or c.get("back") or "")[:120]
                            p_txt = str(c.get("image_prompt") or "")[:140]
                            card_lines.append(f"- [{c_idx}] {f_txt} | exp: {e_txt} | prompt: {p_txt}")
                        parts.append("\n".join(card_lines))
        except Exception:
            pass
        if persona:
            parts.append(f"Preferences: {persona[:180]}")

        parts.append(
            "CRITICAL PEDAGOGICAL & PLATFORM RULES:\n"
            "1. NOTION SUBPAGES & CONFIRMATION: Notion is the teacher's CONTENT SOURCE / KNOWLEDGE BASE. You CAN list and read nested subpages inside any page or Wiki using `notion_list_subpages(page_id)` and `notion_read_page(page_id, include_subpages=true)`. If a requested page has multiple subpages or the user's request is ambiguous about which page/subpage to use or what scope you may access, briefly list the candidate pages/subpages and ASK the user to confirm which page(s)/subpage(s) to use before generating content (unless they already named the exact subpage or asked to include all).\n"
            "2. ENGLISH-ONLY STUDENT CONTENT: ALL student-facing titles, descriptions, flashcard `front`, `explanation`, `distractors`, `image_prompt`, simulation `name`/`description`/`system_prompt`/`initial_message`, and learning trail `title`/`phases`/`steps` MUST be written strictly in natural ENGLISH (CEFR-aligned), even when the user writes in Portuguese!\n"
            "3. HIGH-QUALITY VISUAL `image_prompt` FOR COLAB GPU (SDXL 1.0): NEVER put Markdown images (`![...](...)`), HTML `<img>`, or URLs in `explanation`/`back`/`image_url`. ALWAYS set `\"generate_images\": true` (or `\"regenerate_images\": true, \"overwrite_images\": true` when updating existing cards so Colab GPU regenerates the photos automatically in background!). Write concrete, text-free English visual scenes in `image_prompt`: NEVER ask for scoreboards, ranking lists, tables, charts, terminals, consoles, labels, or icons with words. For physical/daily vocabulary use clean bright studio/lifestyle photography; for abstract/technical terms (e.g. RAG, Chunking, Top-K, Reranker) use clean modern isometric 3D editorial visual metaphors (e.g. glowing translucent glass document cards splitting neatly into ordered tiles, soft studio lighting, light minimalist background, zero text).\n"
            "4. SAFETY & AUTONOMY: Default new creations to draft/locked (`\"is_published\": false`, `\"is_unlocked_for_student\": false`) for teacher approval. Never alter student CEFR levels, never touch payments, and NEVER overwrite content that a human manually edited unless explicitly asked by the user right now. Only use `notion_create_page` if explicitly asked to create a page in Notion.\n"
            "5. MULTI-LEVEL & EDITING EXISTING DECKS: When the user requests ONE deck/simulation/game/news/trail for multiple CEFR levels (e.g. 'níveis A1, A2 e B1'), ALWAYS pass ALL levels in `\"levels\":[\"A1\",\"A2\",\"B1\"]` (NEVER collapse to a single level!). If the user explicitly asks for SEPARATE level-specific decks (e.g. 'um baralho separado para A1, outro para A2 e outro para B1'), you may emit multiple `[TATI_ACTION]{...}[/TATI_ACTION]` blocks (up to 6) in the same reply. To inspect/edit any existing Tati_AI flashcard deck, use `tati_get_flashcard_deck` / `tati_update_flashcard_deck` with `card_updates` + `\"regenerate_images\": true, \"overwrite_images\": true`.\n"
            "Emit action block(s) using EXACTLY [TATI_ACTION]{...}[/TATI_ACTION]:\n"
            '- Inspect Existing Flashcards: [TATI_ACTION]{"action":"tati_get_flashcard_deck","deck_id":"<id>","title":"Deck Title"}[/TATI_ACTION]\n'
            '- Edit Existing Flashcard Deck & Regenerate Colab GPU Images: [TATI_ACTION]{"action":"tati_update_flashcard_deck","deck_id":"<id>","levels":["A1","A2","B1"],"regenerate_images":true,"overwrite_images":true,"card_updates":[{"index":0,"image_prompt":"Isometric 3D editorial illustration of ..., soft studio lighting, light minimalist background, no text, no letters, no numbers"}]}[/TATI_ACTION]\n'
            '- Regenerate Images Only: [TATI_ACTION]{"action":"tati_regenerate_deck_images","deck_id":"<id>","overwrite":true}[/TATI_ACTION]\n'
            '- Create Flashcards (supports single OR multiple CEFR levels in `levels`): [TATI_ACTION]{"action":"tati_create_flashcard_deck","title":"English Deck Title","levels":["A1","A2","B1"],"description":"Short English description","is_published":false,"generate_images":true,"cards":[{"front":"English Term","explanation":"Concise English definition","distractors":["EnglishWrong1","EnglishWrong2","EnglishWrong3"],"image_prompt":"Concrete text-free English visual scene or isometric 3D studio metaphor, no text, no letters, no numbers"}]}[/TATI_ACTION]\n'
            '- Learning Trail (by CEFR level or username, grounded in platform materials + Notion): [TATI_ACTION]{"action":"tati_propose_learning_trail","level":"A2","title":"A2 Core Communication Trail","teacher_notes":"Summary for teacher","is_unlocked_for_student":false,"phases":[{"title":"Module 1: Everyday Routines","description":"...","duration_days":14,"steps":[{"category":"grammar","title":"Present Simple Review","description":"...","route":"/activities?tab=grammar"},{"category":"flashcards","title":"Daily Routines Vocabulary","description":"...","route":"/activities?tab=flashcards"},{"category":"simulations","title":"Coffee Shop Small Talk","description":"...","route":"/voice"}]}]}[/TATI_ACTION]\n'
            "- Notion Tools: notion_search(query) | notion_list_subpages(page_id) | notion_read_page(page_id, include_subpages) | notion_create_page(parent_page_id,title,markdown)\n"
            "- Tati_AI Tools: tati_list_flashcard_decks(level,search) | tati_get_flashcard_deck(deck_id,title) | tati_update_flashcard_deck(deck_id,title,card_updates,cards,regenerate_images,overwrite_images) | tati_regenerate_deck_images(deck_id,title,overwrite) | tati_get_catalog(level) | tati_create_simulation(name,description,level,system_prompt,initial_message,emoji,is_published) | tati_create_game(title,wordwall_url,description,levels,is_published) | tati_create_news(title,url,description,levels,is_published) | tati_list_students(level,search) | tati_get_student_context(username) | tati_generate_student_exam(username)\n"
            "Keep your conversational reply concise and in the user's language (Portuguese or English)."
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
                mapped = [p for p in (notion_cfg.get("pages") or []) if isinstance(p, dict) and p.get("page_id")]
                if mapped:
                    parent_id = str(mapped[0]["page_id"])
                    parent_type = "database_id" if mapped[0].get("resource_type") == "database" else "page_id"
                elif live_items:
                    parent_id = str(live_items[0]["page_id"])
                    parent_type = "database_id" if live_items[0].get("resource_type") == "database" else "page_id"
            return NotionClient.create_page(
                token=token,
                parent_page_id=parent_id,
                title=str(action_obj.get("title") or "Untitled from Hermes"),
                markdown_content=str(action_obj.get("markdown") or action_obj.get("content") or ""),
                parent_type=parent_type,
                cache_key_user=user.username,
            )

        if act == "append_blocks":
            return NotionClient.append_blocks(
                token=token,
                page_id=str(action_obj.get("page_id") or ""),
                markdown_content=str(action_obj.get("markdown") or action_obj.get("content") or ""),
            )

        if act == "read_page":
            return NotionClient.read_page_content(
                token=token,
                page_id=str(action_obj.get("page_id") or ""),
            )

        if act == "search_pages":
            q = str(action_obj.get("query") or "").strip()
            found = NotionClient.list_all_accessible_items(token=token, max_items=50, query=q)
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
                sel_ids = StaffIntegrationsService.get_selected_notion_page_ids(notion_cfg)
                scoped_items = (
                    NotionClient.filter_items_by_selected_roots(all_live_items, sel_ids)
                    if sel_ids
                    else all_live_items
                )
                notion_live_count = len(scoped_items)
            except Exception:
                pass

        result: Dict[str, Any] = {
            "profile": profile,
            "account_scope": cfg.get("account", {}).get("scope"),
            "configured_provider": hermes_cfg.get("provider") or "openrouter",
            "configured_model": hermes_cfg.get("model") or "google/gemini-2.5-flash",
            "channel": hermes_cfg.get("channel") or "dashboard",
            "ai_key_configured": bool(hermes_cfg.get("ai_api_key_configured")),
            "notion_configured": bool(notion_cfg.get("api_key_configured")),
            "notion_pages_count": len(notion_cfg.get("pages") or []),
            "notion_accessible_count": notion_live_count,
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
                health_res = client.get(f"{profile_url}/health/detailed", headers=headers)
                if health_res.status_code in (401, 403, 404) and profile_url != base_url:
                    health_res = client.get(f"{base_url}/health/detailed", headers=headers)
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
                    result["detail"] = f"Hermes API responded with status {health_res.status_code}."

                if result["gateway_online"]:
                    try:
                        s_res = client.get(f"{profile_url}/api/sessions", headers=headers)
                        if s_res.status_code in (401, 403, 404) and profile_url != base_url:
                            s_res = client.get(f"{base_url}/api/sessions", headers=headers)
                        if s_res.status_code == 200:
                            s_json = s_res.json()
                            raw_sessions = (
                                s_json
                                if isinstance(s_json, list)
                                else (s_json.get("sessions") or s_json.get("data") or [])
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
                                        "title": str(s.get("title") or s.get("preview") or sid_str or "Session")[:120],
                                        "preview": str(s.get("preview") or "")[:140],
                                        "source": str(s.get("source") or s.get("platform") or "api_server"),
                                        "platform": str(s.get("platform") or s.get("source") or "api_server"),
                                        "model": str(s.get("model") or ""),
                                        "message_count": int(s.get("message_count") or 0),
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
                        if j_res.status_code in (401, 403, 404) and profile_url != base_url:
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
            result["detail"] = f"Could not reach Hermes API at {base_url}. Make sure hermes gateway is running."
        except httpx.TimeoutException:
            result["gateway_status"] = "timeout"
            result["detail"] = f"Timed out contacting Hermes API at {base_url}."
        except Exception as e:
            result["gateway_status"] = "error"
            result["detail"] = str(e)

        if cache_key:
            sync_cache_set(cache_key, result, ttl=45 if result["gateway_online"] else 15)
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
            return {"ok": False, "session_id": clean_id, "messages": [], "error": "HERMES_API_URL is not configured."}

        profile = cls._resolve_profile_name(user)
        profile_url = cls._profile_base_url(base_url, profile)
        headers = cls._build_headers()

        meta: Dict[str, Any] = {"id": clean_id, "title": clean_id}
        messages: List[Dict[str, Any]] = []

        try:
            with httpx.Client(timeout=10.0) as client:
                m_res = client.get(f"{profile_url}/api/sessions/{clean_id}", headers=headers)
                if m_res.status_code in (401, 403, 404) and profile_url != base_url:
                    m_res = client.get(f"{base_url}/api/sessions/{clean_id}", headers=headers)
                if m_res.status_code == 200:
                    m_data = m_res.json()
                    if isinstance(m_data, dict):
                        raw_meta = m_data.get("session") if isinstance(m_data.get("session"), dict) else m_data
                        meta = {
                            "id": str(raw_meta.get("id") or clean_id),
                            "title": str(raw_meta.get("title") or raw_meta.get("preview") or clean_id)[:140],
                            "source": str(raw_meta.get("source") or raw_meta.get("platform") or "api_server"),
                            "model": str(raw_meta.get("model") or ""),
                            "message_count": int(raw_meta.get("message_count") or 0),
                            "started_at": raw_meta.get("started_at"),
                            "last_active": raw_meta.get("last_active"),
                        }

                msgs_res = client.get(f"{profile_url}/api/sessions/{clean_id}/messages", headers=headers)
                if msgs_res.status_code in (401, 403, 404) and profile_url != base_url:
                    msgs_res = client.get(f"{base_url}/api/sessions/{clean_id}/messages", headers=headers)
                if msgs_res.status_code == 200:
                    raw_payload = msgs_res.json()
                    raw_msgs = (
                        raw_payload
                        if isinstance(raw_payload, list)
                        else (raw_payload.get("messages") or raw_payload.get("data") or [])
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
                                "created_at": item.get("timestamp") or item.get("created_at") or "",
                                "status": "ok",
                            }
                        )
                elif msgs_res.status_code == 404:
                    return {"ok": False, "session_id": clean_id, "messages": [], "error": "Session not found."}
        except Exception as exc:
            logger.warning(f"[Hermes] Error fetching session {clean_id}: {exc}")
            return {"ok": False, "session_id": clean_id, "messages": [], "error": str(exc)}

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
                    res = client.post(f"{profile_url}/api/sessions", headers=headers, json=body)
                    if res.status_code in (401, 403, 404) and profile_url != base_url:
                        res = client.post(f"{base_url}/api/sessions", headers=headers, json=body)
                    if res.status_code == 400 and body.get("title"):
                        # Hermes v0.23 enforces unique session titles (TitleConflict) -> retry with unique suffix
                        import uuid as _uuid

                        retry_body = {"title": f"{clean_title[:68]} ({_uuid.uuid4().hex[:4]})"}
                        res = client.post(f"{profile_url}/api/sessions", headers=headers, json=retry_body)
                        if res.status_code in (401, 403, 404) and profile_url != base_url:
                            res = client.post(f"{base_url}/api/sessions", headers=headers, json=retry_body)
                        if res.status_code == 400:
                            res = client.post(f"{profile_url}/api/sessions", headers=headers, json={})
                            if res.status_code in (401, 403, 404) and profile_url != base_url:
                                res = client.post(f"{base_url}/api/sessions", headers=headers, json={})
                    if res.status_code in (200, 201):
                        data = res.json()
                        if isinstance(data, dict):
                            sess_obj = data.get("session") if isinstance(data.get("session"), dict) else {}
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
        sync_cache_set(cls._deleted_sessions_cache_key(user), list(existing)[-200:], ttl=86400 * 14)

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
            candidates.insert(0, os.path.join(hermes_home, "profiles", profile, "state.db"))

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
                        for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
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
                                cols = {c[1] for c in cur.execute(f"PRAGMA table_info({tbl})").fetchall()}
                                for col_name in ("session_id", "target_session_id"):
                                    if col_name in cols:
                                        cur.execute(f"DELETE FROM {tbl} WHERE {col_name} = ?", (session_id,))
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
                logger.warning(f"[Hermes] SQLite fallback delete failed on {db_path} for '{session_id}': {sql_err}")

        # Clean any transcript files on disk for this session_id
        for sess_dir in (
            os.path.join(hermes_home, "sessions"),
            os.path.join(hermes_home, "profiles", profile, "sessions") if profile and profile != "default" else "",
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
                res = client.delete(f"{profile_url}/api/sessions/{clean_id}", headers=headers)
                if res.status_code in (401, 403, 404) and profile_url != base_url:
                    res = client.delete(f"{base_url}/api/sessions/{clean_id}", headers=headers)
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
            return {"ok": False, "deleted": clean_id, "error": f"Could not delete Hermes session ({api_err})."}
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
        model_id = hermes_cfg.get("model") or (provider_info["models"][0] if provider_info["models"] else "")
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
        ai_key = StaffIntegrationsService.get_decrypted_secret(user, "hermes_ai_api_key")
        if ai_key:
            updates[provider_info["env_var"]] = ai_key
            if provider_id == "gemini":
                updates["GOOGLE_API_KEY"] = ai_key
            if provider_id == "custom" and hermes_cfg.get("custom_base_url"):
                updates["OPENAI_BASE_URL"] = str(hermes_cfg["custom_base_url"]).strip()
        else:
            # Inherit server default Gemini/OpenRouter key if user hasn't added a personal key yet
            for env_fallback in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY"):
                srv_val = (os.getenv(env_fallback) or "").strip()
                if srv_val:
                    updates[env_fallback] = srv_val

        notion_key = StaffIntegrationsService.get_decrypted_secret(user, "notion_api_key")
        if notion_key and hermes_cfg.get("sync_notion_to_hermes", True):
            updates["NOTION_API_KEY"] = notion_key
            updates["NOTION_TOKEN"] = notion_key

        tg_cfg = hermes_cfg.get("telegram") or {}
        tg_token = StaffIntegrationsService.get_decrypted_secret(user, "telegram_bot_token")
        if channel in ("telegram", "both") and tg_token:
            updates["TELEGRAM_BOT_TOKEN"] = tg_token
        if channel in ("telegram", "both") and tg_cfg.get("chat_id"):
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
        tati_api_url = (os.getenv("API_URL") or "").strip().rstrip("/")
        if not tati_api_url:
            tati_api_url = "http://backend:8000"
        updates["TATI_API_URL"] = tati_api_url
        updates["TATI_PROFILE"] = profile

        if updates:
            new_lines: List[str] = []
            seen_keys: set[str] = set()
            for line in existing_lines:
                m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=", line)
                if m and m.group(1) in updates:
                    k = m.group(1)
                    new_lines.append(f"{k}={updates[k]}")
                    seen_keys.add(k)
                else:
                    new_lines.append(line)
            for k, v in updates.items():
                if k not in seen_keys:
                    new_lines.append(f"{k}={v}")
            with open(env_path, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(new_lines) + "\n")
            try:
                os.chmod(env_path, 0o600)
            except Exception:
                pass

        # Write/update isolated profile config.yaml so Hermes v0.23 uses the user's chosen model/provider
        # AND disables noisy native tools (manage_connections, browser, terminal) on api_server
        if profile != "default":
            try:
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
                eff_provider = hermes_provider_map.get(provider_id, provider_id) if ai_key else (
                    "gemini" if (os.getenv("GEMINI_API_KEY") or "").strip() else hermes_provider_map.get(provider_id, provider_id)
                )
                eff_model = model_id if ai_key else (
                    "gemini-3.1-flash-lite" if eff_provider == "gemini" else model_id
                )
                cfg_yaml_path = os.path.join(profile_dir, "config.yaml")
                yaml_lines = [
                    "model:",
                    f'  provider: "{eff_provider}"',
                    f'  default: "{eff_model}"',
                ]
                if eff_provider == "custom" and hermes_cfg.get("custom_base_url"):
                    yaml_lines.append(f'  base_url: "{str(hermes_cfg["custom_base_url"]).strip()}"')
                yaml_lines.extend(
                    [
                        "agent:",
                        '  reasoning_effort: "low"',
                        "platform_toolsets:",
                        "  api_server: [memory, session_search, cronjob, web, skills]",
                    ]
                )
                with open(cfg_yaml_path, "w", encoding="utf-8", newline="\n") as f:
                    f.write("\n".join(yaml_lines) + "\n")
            except Exception as cfg_err:
                logger.debug(f"[Hermes] Profile config.yaml write skipped for '{profile}': {cfg_err}")

        notion_block, _ = cls._build_compact_notion_context(user, notion_cfg)
        persona = str(hermes_cfg.get("persona_instructions") or "").strip()
        context_md = (
            f"# Tati_AI Workspace Context ({profile})\n"
            f"Synced at: {now_iso}\n"
            f"Preferred AI Provider: {provider_id}\n"
            f"Preferred AI Model: {model_id}\n"
            f"Preferred Channel: {channel}\n\n"
            f"## Instructions\n"
            f"{persona or 'You assist Teacher Tatiana with English lesson planning, student materials, and Notion organization.'}\n\n"
            f"## Notion Integration\n"
            f"{notion_block}\n"
        )
        with open(os.path.join(profile_dir, "TATI_CONTEXT.md"), "w", encoding="utf-8", newline="\n") as f:
            f.write(context_md)

        # Install the Tati_AI Telegram Bridge script & Hermes skill into BOTH the profile dir
        # AND root hermes_home so Telegram conversations can directly read/create/edit flashcards,
        # regenerate Colab GPU images, inspect students, and read selected Notion pages!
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
                "        with urllib.request.urlopen(req, timeout=60) as resp:\n"
                "            print(resp.read().decode('utf-8'))\n"
                "    except urllib.error.HTTPError as e:\n"
                "        print(json.dumps({'ok': False, 'status': e.code, 'error': e.read().decode('utf-8', errors='ignore')[:400]}))\n"
                "        sys.exit(1)\n"
                "if __name__ == '__main__':\n"
                "    main()\n"
            )
            skill_md = (
                "---\n"
                "name: tati-ai\n"
                "description: Direct authorized access to Tati_AI platform (list/inspect/create/edit flashcards with Colab GPU SDXL 1.0 images, multi-level CEFR decks, Learning Trails, Simulations, Students, and selected Notion pages). Use this ALWAYS when the user asks to work with Tati_AI from Telegram or CLI.\n"
                "---\n\n"
                "# Tati_AI Platform Direct Bridge\n\n"
                "You are **ALREADY FULLY AUTHORIZED** in Tati_AI! NEVER mention `manage_connections` or ask for external authorization.\n"
                "To execute ANY Tati_AI or Notion action from Telegram/CLI, run `tati_bridge.py` via terminal:\n\n"
                "```bash\n"
                "python3 ~/.hermes/tati_bridge.py '<JSON_PAYLOAD>'\n"
                "```\n\n"
                "## Available Actions\n"
                "- List flashcard decks: `{\"action\":\"tati_list_flashcard_decks\",\"search\":\"RAG\"}`\n"
                "- Inspect existing deck cards & image_prompts: `{\"action\":\"tati_get_flashcard_deck\",\"title\":\"RAG System for Student Support\"}`\n"
                "- Edit existing deck & regenerate Colab GPU SDXL images: `{\"action\":\"tati_update_flashcard_deck\",\"deck_id\":\"<id>\",\"levels\":[\"A1\",\"A2\",\"B1\"],\"regenerate_images\":true,\"overwrite_images\":true,\"card_updates\":[{\"index\":0,\"image_prompt\":\"Isometric 3D editorial illustration of ..., soft studio lighting, light minimalist background, no text, no letters, no numbers\"}]}`\n"
                "- Regenerate images only: `{\"action\":\"tati_regenerate_deck_images\",\"title\":\"<title>\",\"overwrite\":true}`\n"
                "- Create flashcard deck (single OR multi-level `levels:[\"A1\",\"A2\",\"B1\"]`): `{\"action\":\"tati_create_flashcard_deck\",\"title\":\"English Title\",\"levels\":[\"A1\",\"A2\",\"B1\"],\"is_published\":false,\"generate_images\":true,\"cards\":[...]}`\n"
                "- Learning Trail: `{\"action\":\"tati_propose_learning_trail\",\"levels\":[\"A1\",\"A2\",\"B1\"],\"title\":\"...\",\"is_unlocked_for_student\":false,\"phases\":[...]}`\n"
                "- Other Tati_AI tools: `tati_get_catalog`, `tati_list_students`, `tati_get_student_context`, `tati_create_simulation`, `tati_create_game`, `tati_create_news`, `tati_generate_student_exam`\n"
                "- Notion (scoped to selected pages + automatic subpages): `notion_search`, `notion_list_subpages`, `notion_read_page`\n\n"
                "## Pedagogical Rules\n"
                "1. ALL student-facing titles, terms, explanations, distractors, and `image_prompt`s MUST be in natural ENGLISH.\n"
                "2. For tech/programming concepts (RAG, Embeddings, Vector DB, Chunking, Top-K, Reranker), write clean modern **isometric 3D editorial visual metaphors** (glowing glass nodes, pipelines, document tiles, soft studio lighting, ZERO text/letters/numbers/consoles/scoreboards).\n"
                "3. Always default creations to draft/locked (`is_published: false`, `is_unlocked_for_student: false`).\n"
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
                sdir = os.path.join(target_dir, "skills", "tati-ai")
                os.makedirs(sdir, exist_ok=True)
                with open(os.path.join(sdir, "SKILL.md"), "w", encoding="utf-8", newline="\n") as sf:
                    sf.write(skill_md)
            # Also ensure root hermes_home/.env has TATI_API_URL so root-profile Telegram bots can reach Tati_AI
            if profile != "default" and hermes_home and os.path.isdir(hermes_home):
                root_env_path = os.path.join(hermes_home, ".env")
                root_lines = []
                if os.path.isfile(root_env_path):
                    with open(root_env_path, "r", encoding="utf-8", errors="ignore") as rf:
                        root_lines = rf.read().splitlines()
                if not any(l.startswith("TATI_API_URL=") for l in root_lines):
                    root_lines.append(f"TATI_API_URL={tati_api_url}")
                    with open(root_env_path, "w", encoding="utf-8", newline="\n") as rf:
                        rf.write("\n".join(root_lines) + "\n")
        except Exception as bridge_err:
            logger.debug(f"[Hermes] Tati_AI bridge skill install skipped: {bridge_err}")

        StaffIntegrationsService.mark_hermes_synced(user, now_iso)

        return {
            "ok": True,
            "synced_to_disk": True,
            "profile": profile,
            "provider": provider_id,
            "model": model_id,
            "channel": channel,
            "synced_at": now_iso,
            "message": f"Profile '{profile}' synced cleanly to Hermes ({provider_id} / {model_id}).",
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
                res = client.post(f"{base_url}/api/sessions", headers=headers, json=body)
            if res.status_code == 400 and body.get("title"):
                # Hermes v0.23 enforces unique session titles (TitleConflict) -> retry cleanly with unique suffix
                retry_body = {"title": f"{clean_title[:68]} ({_uuid.uuid4().hex[:4]})"}
                res = client.post(f"{profile_url}/api/sessions", headers=headers, json=retry_body)
                if res.status_code in (401, 403, 404) and profile_url != base_url:
                    res = client.post(f"{base_url}/api/sessions", headers=headers, json=retry_body)
                if res.status_code == 400:
                    res = client.post(f"{profile_url}/api/sessions", headers=headers, json={})
                    if res.status_code in (401, 403, 404) and profile_url != base_url:
                        res = client.post(f"{base_url}/api/sessions", headers=headers, json={})
            if res.status_code in (200, 201):
                data = res.json()
                if isinstance(data, dict):
                    sess_obj = data.get("session") if isinstance(data.get("session"), dict) else {}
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
        res = client.post(f"{profile_url}/v1/chat/completions", headers=req_headers, json=req_body)
        if res.status_code in (401, 403, 404) and profile_url != base_url:
            res = client.post(f"{base_url}/v1/chat/completions", headers=req_headers, json=req_body)
        if res.status_code == 403 and "X-Hermes-Session-Id" in req_headers:
            req_headers.pop("X-Hermes-Session-Id", None)
            res = client.post(f"{profile_url}/v1/chat/completions", headers=req_headers, json=req_body)
            if res.status_code in (401, 403, 404) and profile_url != base_url:
                res = client.post(f"{base_url}/v1/chat/completions", headers=req_headers, json=req_body)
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
                    client, base_url, profile_url, headers, title=recreate_title or user_message[:80]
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
                        returned_sid = res.headers.get("X-Hermes-Session-Id") or effective_sid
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
                extra={"session_reset": True, "active_session_id": new_sid, "history": []},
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
            lines.append("\nClick any session card on the right panel (**Recent Hermes Sessions**) to open and continue it.")
            return _respond("\n".join(lines), extra={"sessions": sessions})

        if cmd == "/model":
            cfg = StaffIntegrationsService.get_public_config(user)
            h_cfg = cfg.get("hermes") or {}
            cur_prov = h_cfg.get("provider") or "openrouter"
            cur_mod = h_cfg.get("model") or "google/gemini-2.5-flash"
            if not arg:
                p_info = get_provider_info(cur_prov)
                models_str = "\n".join(f"- `{m}`" for m in (p_info.get("models") or [])[:8])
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
            token = StaffIntegrationsService.get_decrypted_secret(user, "notion_api_key")
            if not token:
                return _respond(
                    "Your Notion Integration Secret is not configured yet. Add it in **Notion & Hermes Setup** first."
                )
            from shared.notion_client import NotionClient

            cfg_n = StaffIntegrationsService.get_public_config(user).get("notion") or {}
            selected_ids = StaffIntegrationsService.get_selected_notion_page_ids(cfg_n)
            all_items = NotionClient.list_all_accessible_items(
                token=token, max_items=150, query=arg or None, cache_key_user=user.username
            )
            items = (
                NotionClient.filter_items_by_selected_roots(all_items, selected_ids)
                if selected_ids
                else all_items
            )
            if not items:
                return _respond(f"No authorized Notion pages or Wikis found{f' matching \"{arg}\"' if arg else ''}.")
            scope_lbl = f" — scoped to {len(selected_ids)} selected page(s) + automatic subpages" if selected_ids else ""
            lines = [f"**Connected Notion Pages & Wikis ({len(items)}{f' matching \"{arg}\"' if arg else ''}{scope_lbl}):**"]
            for it in items[:15]:
                tag = "WIKI" if it.get("is_wiki") else (it.get("resource_type") or "page").upper()
                crumb = f"{it['parent_title']} › {it['title']}" if it.get("parent_title") else it["title"]
                lines.append(f"- `[{tag}]` **{crumb}** (`{it.get('page_id')}`)")
            return _respond("\n".join(lines))

        if cmd == "/catalog":
            from shared.hermes_tati_tools import HermesTatiToolExecutor

            lvl = (arg or "ALL").strip().upper()
            res = HermesTatiToolExecutor.execute(user=user, action_obj={"action": "tati_get_catalog", "level": lvl})
            decks = res.get("flashcard_decks") or []
            sims = res.get("simulations") or []
            refs = res.get("cefr_references") or []
            acts = res.get("activities_by_category") or {}
            lines = [
                f"**Tati_AI Materials Catalog (Level `{res.get('level', lvl)}`):**",
                f"- Flashcard Decks: **{len(decks)}** " + (", ".join(d["title"] for d in decks[:5]) if decks else ""),
                f"- Simulations: **{len(sims)}** " + (", ".join(s["name"] for s in sims[:5]) if sims else ""),
                f"- CEFR References: **{len(refs)}** " + (", ".join(r["filename"] for r in refs[:4]) if refs else ""),
            ]
            for cat_name, cat_items in acts.items():
                lines.append(f"- {cat_name.title()}: **{len(cat_items)}** items")
            return _respond("\n".join(lines))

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
                return _respond(f"No students found{f' for \"{arg}\"' if arg else ''}.")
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
                return _respond("No scheduled Hermes cron jobs found. You can ask Hermes in chat to schedule one!")
            lines = [f"**Hermes Scheduled Jobs ({len(jobs)}):**"]
            for j in jobs[:15]:
                lines.append(f"- **{j.get('name') or j.get('title') or j.get('id')}** — `{j.get('schedule') or j.get('cron') or ''}`")
            return _respond("\n".join(lines))

        if cmd == "/skills":
            base_url = cls._get_api_base_url()
            if not base_url:
                return _respond("Hermes Gateway API is offline (`HERMES_API_URL` not configured).")
            headers = cls._build_headers()
            profile_url = cls._profile_base_url(base_url, profile)
            try:
                with httpx.Client(timeout=8.0) as client:
                    s_res = client.get(f"{profile_url}/v1/skills", headers=headers)
                    if s_res.status_code in (401, 403, 404) and profile_url != base_url:
                        s_res = client.get(f"{base_url}/v1/skills", headers=headers)
                    if s_res.status_code == 200:
                        s_json = s_res.json()
                        raw_skills = (
                            s_json
                            if isinstance(s_json, list)
                            else (s_json.get("skills") or s_json.get("data") or [])
                        )
                        if not raw_skills:
                            return _respond("No Hermes skills installed yet.")
                        lines = [f"**Installed Hermes Skills ({len(raw_skills)}):**"]
                        for sk in raw_skills[:20]:
                            if isinstance(sk, dict):
                                lines.append(f"- `{sk.get('name')}` — {str(sk.get('description') or '')[:100]}")
                            else:
                                lines.append(f"- `{sk}`")
                        return _respond("\n".join(lines))
                    return _respond(f"Hermes `/v1/skills` responded with status {s_res.status_code}.")
            except Exception as exc:
                return _respond(f"Failed fetching Hermes skills: {exc}")

        if cmd == "/sync":
            res = cls.sync_profile_to_hermes(user)
            return _respond(res.get("message") or f"Profile `{profile}` synced to Hermes.")

        if cmd == "/review":
            from shared.hermes_autonomous_reviewer import (
                HermesAutonomousCEFRReviewer,
                ManualEditTracker,
            )

            if arg.lower() in ("now", "run", "cefr"):
                rep = HermesAutonomousCEFRReviewer.review_recent_cefr_materials(
                    trigger=f"slash_command:{user.username}"
                )
                details_str = "\n".join(f"- {d}" for d in (rep.get("details") or [])) or "- All checked items look good!"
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
            lines = ["**Recent Autonomous CEFR Quality Reviews (manual edits always preserved):**"]
            for run in runs:
                lines.append(
                    f"- `{str(run.get('timestamp') or '')[:16]}` ({run.get('trigger', 'periodic')}): "
                    f"FC {run.get('flashcards_fixed', 0)}/{run.get('flashcards_checked', 0)} fixed "
                    f"({run.get('flashcards_skipped_manual', 0)} manual protected), "
                    f"Sims {run.get('simulations_fixed', 0)}/{run.get('simulations_checked', 0)} fixed, "
                    f"{run.get('flashcard_images_queued', 0)} GPU imgs queued"
                )
            lines.append("\nRun `/review now` anytime to audit pending CEFR drafts immediately.")
            return _respond("\n".join(lines))

        if cmd == "/compress":
            hist = StaffIntegrationsService.get_hermes_chat_history(user)
            if len(hist) <= 4:
                return _respond("Current conversation is already compact (nothing to compress).")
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
                user, clean_msg, reply_text, status="offline"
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

        notion_token = StaffIntegrationsService.get_decrypted_secret(user, "notion_api_key")
        notion_context, live_items = cls._build_compact_notion_context(
            user, notion_cfg, user_query=clean_msg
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

        # Build fallback OpenAI messages array (used only if Hermes is an older version without /api/sessions/{id}/chat)
        context_turns = history[-4:]
        if explicit_session_id:
            try:
                sess_detail = cls.get_session_detail(user, explicit_session_id)
                if sess_detail.get("ok") and sess_detail.get("messages"):
                    context_turns = sess_detail["messages"][-6:]
            except Exception:
                pass

        messages_payload: List[Dict[str, str]] = [{"role": "system", "content": system_content}]
        for turn in context_turns:
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                content_snip = str(turn["content"])[:400]
                if "grown too large" not in content_snip and "not connected yet" not in content_snip:
                    messages_payload.append({"role": turn["role"], "content": content_snip})
        messages_payload.append({"role": "user", "content": clean_msg})

        executed_actions: List[Dict[str, Any]] = []

        try:
            with httpx.Client(timeout=150.0) as client:
                # Lazily create ONE persistent session for default Dashboard chat if none exists yet
                if not target_session_id:
                    created_sid = cls._create_remote_session_id(
                        client, base_url, profile_url, headers, title=clean_msg[:80]
                    )
                    if created_sid:
                        target_session_id = created_sid
                        StaffIntegrationsService.set_hermes_active_session_id(user, created_sid)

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
                    StaffIntegrationsService.set_hermes_active_session_id(user, effective_session_id)

                if res.status_code != 200:
                    err_txt = res.text[:300]
                    reply_text = f"Hermes API returned status {res.status_code}: {err_txt}"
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
                reply_text = cls._extract_reply_from_completion(data) or "(Empty response from Hermes)"

                # Auto-recover once with a compact prompt INSIDE the same session if Hermes hit a context limit
                if "grown too large" in reply_text.lower() or "couldn't shrink it" in reply_text.lower():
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
                        retry_reply = cls._extract_reply_from_completion(retry_res.json())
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
                            elif act_res.get("colab_images_status") == "colab_disabled_in_env":
                                colab_note = " — English image prompts saved (Colab CLI disabled in local env; auto-runs on VPS)."
                            lvls_list = act_res.get("levels") or []
                            lvl_str = ", ".join(lvls_list) if len(lvls_list) > 1 else str(act_res.get("level") or "")
                            lvl_lbl = "levels" if len(lvls_list) > 1 else "level"
                            return (
                                f"Flashcard deck created in Tati_AI ({act_res.get('status_label', 'Draft')}): "
                                f"\"{act_res.get('title')}\" ({act_res.get('card_count', 0)} cards, {lvl_lbl} {lvl_str}){colab_note}"
                            )
                        if act_type == "tati_update_flashcard_deck":
                            colab_note = ""
                            if act_res.get("colab_images_queued"):
                                colab_note = " — Google Colab GPU SDXL image regeneration queued automatically in background."
                            elif act_res.get("colab_images_status") == "colab_disabled_in_env":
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
                        return ""

                    def _run_action_blocks(raw_text: str) -> Tuple[str, List[str], List[str]]:
                        matches = list(_ACTION_TAG_RE.finditer(raw_text))
                        vis = _ACTION_TAG_RE.sub("", raw_text).strip()
                        summaries: List[str] = []
                        followups: List[str] = []
                        for m in matches[:6]:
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
                                followups.append(json.dumps(act_res, ensure_ascii=False)[:12000])
                            else:
                                line = _format_action_summary(act_res)
                                if line:
                                    summaries.append(line)
                        return vis, summaries, followups

                    visible_reply, action_summaries, followup_payloads = _run_action_blocks(reply_text)

                    # Multi-step follow-up loop (up to 2 hops: e.g. list -> inspect deck -> update deck & regen GPU photos),
                    # ALWAYS running inside the SAME effective_session_id (zero extra sessions created!)
                    synth_system = (
                        "You are Hermes Agent inside Tati_AI and you are ALREADY FULLY AUTHORIZED. "
                        "NEVER invoke native function-calling tools (`tool_call`, `tool_search`, `manage_connections`, `terminal`)! "
                        "Tati_AI actions are executed ONLY when you write a plain-text [TATI_ACTION]{...}[/TATI_ACTION] block directly in your text reply.\n"
                        "Use the retrieved Tati_AI/Notion tool data to complete the user's request right now.\n"
                        "RULES:\n"
                        "1. ALL student-facing titles/terms/explanations/distractors/image_prompts/trail steps MUST be in natural ENGLISH.\n"
                        "2. NEVER put Markdown images (![...](...)) or URLs inside explanation/back. For `image_prompt`, write clean text-free scenes (modern isometric 3D editorial visual metaphors for tech/abstract topics like RAG/Chunking/Top-K/Reranker, or bright lifestyle photography for physical/everyday vocabulary; NEVER scoreboards, lists, consoles, labels, or text).\n"
                        "3. To EDIT an existing flashcard deck and regenerate its Colab GPU images, emit:\n"
                        '[TATI_ACTION]{"action":"tati_update_flashcard_deck","deck_id":"<id>","regenerate_images":true,"overwrite_images":true,"card_updates":[{"index":0,"image_prompt":"..."}]}[/TATI_ACTION]\n'
                        "4. You may also emit `tati_get_flashcard_deck`, `tati_regenerate_deck_images`, `tati_create_flashcard_deck`, "
                        "`tati_propose_learning_trail`, `tati_create_simulation`, `tati_create_game`, `tati_create_news`, or `tati_generate_student_exam`.\n"
                        "5. Otherwise answer concisely in the user's language (Portuguese or English)."
                    )
                    hop = 0
                    while followup_payloads and hop < 2:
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
                            synth_text = cls._extract_reply_from_completion(synth_res.json())
                            if synth_text:
                                if _ACTION_TAG_RE.search(synth_text):
                                    vis2, sum2, next_followups = _run_action_blocks(synth_text)
                                    visible_reply = vis2 or visible_reply
                                    action_summaries.extend(sum2)
                                    followup_payloads = next_followups
                                else:
                                    visible_reply = synth_text.strip()

                    if action_summaries:
                        summary_block = "\n".join(f"- {s}" for s in action_summaries)
                        reply_text = f"{visible_reply}\n\n{summary_block}".strip() if visible_reply else summary_block
                    elif visible_reply:
                        reply_text = visible_reply

                if explicit_session_id:
                    updated_history = history
                else:
                    updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                        user, clean_msg, reply_text, status="ok", actions=executed_actions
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
                user, clean_msg, reply_text, status="offline"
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
            logger.warning(f"[Hermes] Chat timeout for '{user.username}' (session={target_session_id})")
            reply_text = (
                "Hermes demorou mais do que o esperado para responder (o provedor de IA pode estar sob alta demanda momentânea). "
                "Tente reenviar a mensagem em alguns segundos — sua sessão continua preservada."
            )
            updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                user, clean_msg, reply_text, status="error"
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
                user, clean_msg, reply_text, status="error"
            )
            return {
                "ok": False,
                "gateway_online": False,
                "profile": profile,
                "reply": reply_text,
                "history": updated_history,
                "timestamp": now_iso,
            }
