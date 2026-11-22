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
            "gemini-3.8-flash",
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3.1-pro-preview",
            "gemini-3.1-flash-lite-preview",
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

        live_items: List[Dict[str, Any]] = []
        try:
            live_items = NotionClient.list_all_accessible_items(
                token=token,
                max_items=200,
                cache_key_user=user.username,
            )
        except Exception as e:
            logger.debug(f"[Hermes] Live Notion listing skipped: {e}")

        ws_name = notion_cfg.get("workspace_name") or "Connected Notion Workspace"
        default_parent = notion_cfg.get("default_parent_page_id") or (
            mapped_pages[0].get("page_id") if mapped_pages else (live_items[0].get("page_id") if live_items else "")
        )

        lines: List[str] = [
            f"NOTION STATUS: CONNECTED (Workspace: {ws_name} | Total accessible pages/databases: {len(live_items)} | Manually mapped: {len(mapped_pages)}).",
        ]
        if default_parent:
            lines.append(f"Default Parent Page ID for new pages: {default_parent}")

        if mapped_pages:
            lines.append("Mapped Pages:")
            for p in mapped_pages[:6]:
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
                        token=token, page_id=matched_item["page_id"], max_blocks=25
                    )
                    if page_data.get("ok") and page_data.get("text"):
                        excerpt = str(page_data["text"])[:1100]
                        lines.append(
                            f"\nPRE-LOADED CONTENT OF REFERENCED NOTION PAGE '{page_data.get('title')}' "
                            f"(id: {matched_item['page_id']}):\n{excerpt}"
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
    ) -> str:
        hermes_cfg = cfg.get("hermes") or {}
        owner_name = cfg.get("account", {}).get("name") or user.username
        persona = str(hermes_cfg.get("persona_instructions") or "").strip()

        parts = [
            f"You are Hermes Agent inside the Tati_AI Dashboard assisting {owner_name} "
            f"(profile={cls._resolve_profile_name(user)}, provider={hermes_cfg.get('provider')}, "
            f"model={hermes_cfg.get('model')}, channel={hermes_cfg.get('channel')}).",
            notion_context,
        ]
        if persona:
            parts.append(f"Preferences: {persona[:180]}")

        parts.append(
            "CRITICAL PEDAGOGICAL & PLATFORM RULES:\n"
            "1. Notion is the teacher's CONTENT SOURCE / KNOWLEDGE BASE (read pages/wikis). Tati_AI is the PLATFORM where you create Learning Trails, Flashcards, Simulations, Games, News, and Exams via `tati_*` actions.\n"
            "2. ENGLISH-ONLY STUDENT CONTENT: ALL student-facing titles, descriptions, flashcard `front`, `explanation`, `distractors`, `image_prompt`, simulation `name`/`description`/`system_prompt`/`initial_message`, and learning trail `title`/`phases`/`steps` MUST be written strictly in natural ENGLISH (CEFR-aligned), even when the teacher talks to you in Portuguese!\n"
            "3. FLASHCARD IMAGES VIA GOOGLE COLAB GPU: NEVER put Markdown images (`![...](...)`), HTML `<img>`, or Unsplash/external URLs in `explanation`, `back`, or `image_url`! Put a clean English visual description (no text in scene) in `image_prompt` and set `\"generate_images\": true` — Tati_AI automatically generates the photos in background on Google Colab GPU.\n"
            "4. SAFETY: Default new content to draft/locked (`\"is_published\": false`, `\"is_unlocked_for_student\": false`) for teacher approval. Never alter student CEFR levels or touch payments. Only use `notion_create_page` if explicitly asked to create a page in Notion.\n"
            "Emit ONE action block using EXACTLY [TATI_ACTION]{...}[/TATI_ACTION]:\n"
            '- Flashcards: [TATI_ACTION]{"action":"tati_create_flashcard_deck","title":"English Deck Title","level":"B1","description":"Short English description","is_published":false,"generate_images":true,"cards":[{"front":"English Term","explanation":"Concise English definition","distractors":["EnglishWrong1","EnglishWrong2","EnglishWrong3"],"image_prompt":"Photorealistic English scene of the term, no text"}]}[/TATI_ACTION]\n'
            '- Learning Trail (by CEFR level or username, grounded in platform materials + Notion): [TATI_ACTION]{"action":"tati_propose_learning_trail","level":"A2","title":"A2 Core Communication Trail","teacher_notes":"Summary for teacher","is_unlocked_for_student":false,"phases":[{"title":"Module 1: Everyday Routines","description":"...","duration_days":14,"steps":[{"category":"grammar","title":"Present Simple Review","description":"...","route":"/activities?tab=grammar"},{"category":"flashcards","title":"Daily Routines Vocabulary","description":"...","route":"/activities?tab=flashcards"},{"category":"simulations","title":"Coffee Shop Small Talk","description":"...","route":"/voice"}]}]}[/TATI_ACTION]\n'
            "- Catalog & Materials: tati_get_catalog(level) — call this first when building a Learning Trail from platform materials!\n"
            "- Other actions: tati_create_simulation(name,description,level,system_prompt,initial_message,emoji,is_published) | tati_create_game(title,wordwall_url,description,levels,is_published) | tati_create_news(title,url,description,levels,is_published) | tati_list_students(level,search) | tati_get_student_context(username) | tati_generate_student_exam(username) | notion_read_page(page_id) | notion_search(query) | notion_create_page(parent_page_id,title,markdown)\n"
            "Keep your conversational reply to the teacher concise and in the teacher's language (Portuguese or English)."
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
    def get_status(cls, user) -> Dict[str, Any]:
        from shared.integrations_service import StaffIntegrationsService
        from shared.notion_client import NotionClient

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
                live_items = NotionClient.list_all_accessible_items(
                    token=token, max_items=200, cache_key_user=user.username
                )
                notion_live_count = len(live_items)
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
            "last_synced_at": hermes_cfg.get("last_synced_at"),
            "detail": "",
        }

        if not base_url:
            result["detail"] = (
                "Set HERMES_API_URL (and optional HERMES_API_KEY) in the VPS environment "
                "pointing to Hermes api_server (port 8642) to enable live status and Dashboard chat."
            )
            return result

        headers = cls._build_headers()
        profile_url = cls._profile_base_url(base_url, profile)

        try:
            with httpx.Client(timeout=5.0) as client:
                health_res = client.get(f"{profile_url}/health/detailed", headers=headers)
                if health_res.status_code == 404:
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
                        if s_res.status_code == 404:
                            s_res = client.get(f"{base_url}/api/sessions", headers=headers)
                        if s_res.status_code == 200:
                            s_json = s_res.json()
                            raw_sessions = (
                                s_json
                                if isinstance(s_json, list)
                                else (s_json.get("sessions") or s_json.get("data") or [])
                            )
                            result["sessions"] = raw_sessions[:15]
                    except Exception:
                        pass

                    try:
                        j_res = client.get(f"{profile_url}/api/jobs", headers=headers)
                        if j_res.status_code == 404:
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

        return result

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
            if provider_id == "custom" and hermes_cfg.get("custom_base_url"):
                updates["OPENAI_BASE_URL"] = str(hermes_cfg["custom_base_url"]).strip()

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
    def _post_hermes_completion(
        cls,
        client: httpx.Client,
        base_url: str,
        profile_url: str,
        headers: Dict[str, str],
        messages: List[Dict[str, str]],
        session_user: str,
    ) -> httpx.Response:
        req_body: Dict[str, Any] = {
            "model": "hermes-agent",
            "messages": messages,
            "user": session_user,
            "stream": False,
        }
        res = client.post(f"{profile_url}/v1/chat/completions", headers=headers, json=req_body)
        if res.status_code == 404:
            res = client.post(f"{base_url}/v1/chat/completions", headers=headers, json=req_body)
        return res

    @classmethod
    def _extract_reply_from_completion(cls, data: Dict[str, Any]) -> str:
        choices = data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg_obj = choices[0].get("message") or {}
            content = str(msg_obj.get("content") or "").strip()
            if content:
                return content
        return str(data.get("reply") or data.get("output") or "").strip()

    @classmethod
    def send_chat_message(cls, user, message: str) -> Dict[str, Any]:
        """
        Sends a command/prompt directly from the Dashboard to Hermes Agent with:
          - Per-account live Notion workspace awareness (including Wikis)
          - Real execution of Notion actions (create_page, append_blocks, read_page, search_pages)
            using strictly the authenticated user's own encrypted Notion token
          - Compact context window + automatic fresh-session retry if Hermes hits context limits
        """
        from shared.integrations_service import StaffIntegrationsService

        clean_msg = (message or "").strip()
        if not clean_msg:
            raise ValueError("Message cannot be empty.")

        cfg = StaffIntegrationsService.get_public_config(user)
        notion_cfg = cfg.get("notion") or {}
        profile = cls._resolve_profile_name(user)
        base_url = cls._get_api_base_url()

        now_iso = datetime.now(timezone.utc).isoformat()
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
        )

        # Keep request ultra-compact (last 1 exchange) so even 8K-TPM free tiers stay fast
        turn_session_user = f"tati_dash_{profile}_{user.username}_{int(datetime.now(timezone.utc).timestamp())}"
        messages_payload: List[Dict[str, str]] = [{"role": "system", "content": system_content}]
        for turn in history[-2:]:
            if turn.get("role") in ("user", "assistant") and turn.get("content"):
                content_snip = str(turn["content"])[:300]
                if "grown too large" not in content_snip and "not connected yet" not in content_snip:
                    messages_payload.append({"role": turn["role"], "content": content_snip})
        messages_payload.append({"role": "user", "content": clean_msg})

        executed_actions: List[Dict[str, Any]] = []

        try:
            with httpx.Client(timeout=90.0) as client:
                res = cls._post_hermes_completion(
                    client, base_url, profile_url, headers, messages_payload, turn_session_user
                )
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
                        "reply": reply_text,
                        "history": updated_history,
                        "timestamp": now_iso,
                    }

                data = res.json()
                reply_text = cls._extract_reply_from_completion(data) or "(Empty response from Hermes)"

                # Auto-recover once with an ultra-compact stateless request if Hermes hit a context limit
                if "grown too large" in reply_text.lower() or "couldn't shrink it" in reply_text.lower():
                    minimal_messages = [
                        {"role": "system", "content": system_content[:1800]},
                        {"role": "user", "content": clean_msg},
                    ]
                    retry_res = cls._post_hermes_completion(
                        client,
                        base_url,
                        profile_url,
                        headers,
                        minimal_messages,
                        f"{turn_session_user}_retry",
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
                            return (
                                f"Flashcard deck created in Tati_AI ({act_res.get('status_label', 'Draft')}): "
                                f"\"{act_res.get('title')}\" ({act_res.get('card_count', 0)} cards, level {act_res.get('level')}){colab_note}"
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
                        for m in matches[:3]:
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
                                followups.append(json.dumps(act_res, ensure_ascii=False)[:2200])
                            else:
                                line = _format_action_summary(act_res)
                                if line:
                                    summaries.append(line)
                        return vis, summaries, followups

                    visible_reply, action_summaries, followup_payloads = _run_action_blocks(reply_text)

                    # If step 1 was a read/search/list/catalog tool, let Hermes produce the final answer or step-2 Tati_AI creation!
                    if followup_payloads:
                        synth_messages = [
                            {
                                "role": "system",
                                "content": (
                                    "You are Hermes Agent in Tati_AI. Use the retrieved data below to complete the user's request. "
                                    "RULES: (1) ALL student-facing titles/terms/explanations/distractors/image_prompts/trail steps MUST be in natural ENGLISH. "
                                    "(2) NEVER put Markdown images (![...](...)) or URLs inside explanation/back — put visual description in image_prompt and set generate_images:true. "
                                    "(3) If asked to create flashcards, learning trails, simulations, games, news, or exams in Tati_AI, emit ONE [TATI_ACTION]{...}[/TATI_ACTION] block now (is_published:false / is_unlocked_for_student:false). "
                                    "Otherwise answer concisely in the teacher's language."
                                ),
                            },
                            {"role": "user", "content": clean_msg},
                            {
                                "role": "assistant",
                                "content": "Retrieved tool data:\n" + "\n".join(followup_payloads),
                            },
                            {"role": "user", "content": "Now complete my request."},
                        ]
                        synth_res = cls._post_hermes_completion(
                            client,
                            base_url,
                            profile_url,
                            headers,
                            synth_messages,
                            f"{turn_session_user}_step2",
                        )
                        if synth_res.status_code == 200:
                            synth_text = cls._extract_reply_from_completion(synth_res.json())
                            if synth_text:
                                if _ACTION_TAG_RE.search(synth_text):
                                    vis2, sum2, _ = _run_action_blocks(synth_text)
                                    visible_reply = vis2 or visible_reply
                                    action_summaries.extend(sum2)
                                else:
                                    visible_reply = synth_text.strip()

                    if action_summaries:
                        summary_block = "\n".join(f"- {s}" for s in action_summaries)
                        reply_text = f"{visible_reply}\n\n{summary_block}".strip() if visible_reply else summary_block
                    elif visible_reply:
                        reply_text = visible_reply

                updated_history = StaffIntegrationsService.append_hermes_chat_turn(
                    user, clean_msg, reply_text, status="ok", actions=executed_actions
                )
                return {
                    "ok": True,
                    "gateway_online": True,
                    "profile": profile,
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
