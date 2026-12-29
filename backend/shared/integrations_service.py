import base64
import hashlib
import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

logger = logging.getLogger(__name__)

NOTION_API_VERSION = "2022-06-28"
NOTION_BASE_URL = "https://api.notion.com/v1"

SECRET_FIELDS = (
    "notion_api_key",
    "hermes_ai_api_key",
    "telegram_bot_token",
    "instinct_api_key",
    "google_calendar_ical_url",
    "heygen_api_key",
)

VALID_MCP_TRANSPORTS = ("http", "sse", "stdio")
VALID_INSTINCT_PROTOCOLS = (
    "auto",
    "open_instinct",
    "openai_compatible",
    "mcp_http",
    "webhook",
)
VALID_CONTEXT_MODES = ("large", "compact")
VALID_EXTENSION_AGENTS = ("hermes", "instinct", "teacher_tati")
VALID_PLUGIN_TYPES = ("http_tool", "webhook", "prompt_extension", "hermes_package")
VALID_HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

VALID_NOTION_CATEGORIES = (
    "wiki",
    "lesson_plans",
    "student_notes",
    "materials",
    "vocabulary",
    "prompts",
    "exams",
    "general",
)

VALID_HERMES_CHANNELS = ("dashboard", "telegram", "both")

VALID_FLOATING_WIDGET_MODES = ("both", "dashboard_only", "widget_only", "disabled")

LEGACY_DEFAULT_AGENT_NAME = "Agente de Trilhas"
LEGACY_DEFAULT_OBJECTIVE = (
    "Guiar cada aluno numa trilha de inglês do nível dele, usando os conteúdos do app, "
    "e avaliar o progresso."
)

DEFAULT_TRAIL_AGENT_CONFIG: Dict[str, Any] = {
    "agent_name": "Taty's Agent",
    "brand_name": "Taty's English Class",
    "objective": (
        "Atuar 24h como copiloto pedagógico e operacional da Taty's English Class: "
        "orquestrar e aprimorar proativamente os flashcards e simulações gerados por IA em CEFR Materials "
        "(preservando sempre edições manuais), preparar questões de avaliação no módulo Exams para verificação "
        "e liberação da Taty, oferecer sugestões em tempo real para as Learning Trails gerenciadas manualmente "
        "por ela, acompanhar o engajamento de todos os alunos respeitando as preferências de notificação "
        "(e-mail e app) e consolidar o relatório mensal de evolução."
    ),
    "audience": "",
    "cefr_levels": ["A1", "A2", "B1", "B2", "C1", "C2"],
    "floating_widget_mode": "both",
    "proactive_cefr_review_enabled": True,
    "tone_style": (
        "Bem friendly, leve, próximo e proativo, a cara da Taty's English Class. "
        "Com a Taty, fala em português claro, direto e organizado; com os alunos, adapta o inglês "
        "ao nível CEFR de cada um, comemora avanços e explica em português quando travarem."
    ),
    "celebrate_progress": True,
    "pt_fallback_when_stuck": True,
    "capabilities": {
        "orchestrate_cefr_materials": True,
        "prepare_exams_for_review": True,
        "suggest_learning_trails": True,
        "answer_exercise_doubts": True,
        "monitor_engagement_and_nudges": True,
        "generate_monthly_report": True,
    },
    "guardrails": {
        "never_change_level_autonomously": True,
        "never_discuss_pricing_or_payments": True,
        "require_teacher_review_for_exams": True,
        "preserve_manual_trails_and_edits": True,
        "require_teacher_review_for_new_content": True,
    },
    "knowledge_sources": {
        "app_exercises": True,
        "teacher_tati": True,
        "pronunciation": True,
        "news": True,
        "games": True,
        "cefr_reference": True,
        "notion": True,
        "rag_materials": True,
        "google_drive": True,
    },
    "trail_rules": {
        "evaluation_cadence": "monthly",
        "inactivity_days_threshold": 5,
        "monthly_report_day": 1,
        "custom_rules": (
            "1. CEFR Materials 24h: revisar e melhorar proativamente flashcards e simulações gerados por IA, nunca sobrescrevendo edições manuais da Taty ou do programador.\n"
            "2. Exams: preparar e sugerir questões de avaliação, mas toda prova aguarda obrigatoriamente a verificação e liberação manual da Taty.\n"
            "3. Learning Trails: a Taty edita as trilhas manualmente; oferecer sugestões em tempo real de atividades do app sem sobrescrever trilhas sem pedido explícito.\n"
            "4. Engajamento: incentivos automáticos seguem por e-mail e notificação no app, sempre respeitando alunos que desativaram notificações.\n"
            "5. Limites invioláveis: nunca mudar o nível CEFR do aluno sozinho e nunca falar de valores ou pagamentos."
        ),
    },
    "refinements": [],
}

VALID_CEFR_CODES = ("A1", "A2", "B1", "B2", "C1", "C2")


def _get_fernet() -> Fernet:
    raw_secret = (
        getattr(settings, "SECRET_KEY", "tati-ai-fallback-secret")
        or "tati-ai-fallback-secret"
    )
    digest = hashlib.sha256(
        f"tati-staff-integrations:{raw_secret}".encode("utf-8")
    ).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str) -> str:
    clean = (plaintext or "").strip()
    if not clean:
        return ""
    if clean.startswith("enc::"):
        return clean
    token = _get_fernet().encrypt(clean.encode("utf-8")).decode("ascii")
    return f"enc::{token}"


def decrypt_secret(stored: str) -> str:
    raw = (stored or "").strip()
    if not raw:
        return ""
    if not raw.startswith("enc::"):
        return raw
    try:
        return _get_fernet().decrypt(raw[5:].encode("ascii")).decode("utf-8")
    except (InvalidToken, Exception):
        logger.warning(
            "[Integrations] Failed decrypting stored secret (SECRET_KEY changed or corrupted)."
        )
        return ""


def mask_secret(plaintext: str) -> str:
    clean = (plaintext or "").strip()
    if not clean:
        return ""
    if len(clean) <= 8:
        return "••••" + clean[-2:] if len(clean) > 2 else "••••"
    return f"{clean[:4]}••••{clean[-4:]}"


def extract_notion_id(url_or_id: str) -> str:
    """
    Extracts and normalizes a 32-character hex Notion Page/Database ID (hyphenated UUID format)
    from either a raw ID or any full Notion URL.
    """
    raw = (url_or_id or "").strip()
    if not raw:
        return ""

    uuid_match = re.search(
        r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
        raw,
    )
    if uuid_match:
        return uuid_match.group(1).lower()

    no_query = raw.split("?", 1)[0].split("#", 1)[0]
    hex_matches = re.findall(r"([0-9a-fA-F]{32})", no_query)
    if hex_matches:
        h = hex_matches[-1].lower()
        return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"

    return raw


class StaffIntegrationsService:
    """
    Per-account isolated Notion + Hermes Agent configuration manager stored in
    User.profile['staff_integrations'].

    - Teacher Tatiana ('professor') manages her own Notion pages/keys, her chosen
      Hermes AI provider/model + API key, and her messaging channel (WhatsApp / Telegram / Dashboard).
    - Programmer ('programador') sees the exact same interface bound strictly to
      their own isolated sandbox profile & keys for testing.
    """

    PROFILE_KEY = "staff_integrations"

    @classmethod
    def _get_raw_store(cls, user) -> Dict[str, Any]:
        prof = user.profile if isinstance(getattr(user, "profile", None), dict) else {}
        store = prof.get(cls.PROFILE_KEY)
        return dict(store) if isinstance(store, dict) else {}

    @classmethod
    def _save_raw_store(cls, user, store: Dict[str, Any]) -> None:
        from shared.cache import invalidate_staff_config_cache

        prof = (
            dict(user.profile)
            if isinstance(getattr(user, "profile", None), dict)
            else {}
        )
        prof[cls.PROFILE_KEY] = store
        user.profile = prof
        user.save(update_fields=["profile"])
        invalidate_staff_config_cache(getattr(user, "username", None))
        from shared.cache import sync_cache_delete

        for ag in VALID_EXTENSION_AGENTS:
            sync_cache_delete(f"tati_active_agent_extensions_{ag}_v1")

    @classmethod
    def get_account_scope(cls, user) -> Dict[str, str]:
        is_prog = bool(getattr(user, "is_programmer", False))
        role = str(getattr(user, "role", "") or "").lower().strip()
        return {
            "scope": "programmer_sandbox" if is_prog else "teacher_workspace",
            "label": (
                "Programmer Sandbox (Isolated Test Profile)"
                if is_prog
                else "Teacher Tatiana Workspace"
            ),
            "username": getattr(user, "username", ""),
            "name": getattr(user, "name", "") or getattr(user, "username", ""),
            "role": role,
        }

    @classmethod
    def get_decrypted_secret(cls, user, secret_name: str) -> str:
        if secret_name not in SECRET_FIELDS:
            return ""
        store = cls._get_raw_store(user)
        secrets_map = (
            store.get("secrets") if isinstance(store.get("secrets"), dict) else {}
        )
        return decrypt_secret(secrets_map.get(secret_name, ""))

    @classmethod
    def _normalize_notion_pages(cls, raw_pages: Any) -> List[Dict[str, Any]]:
        if not isinstance(raw_pages, list):
            return []
        cleaned: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_pages[:100]):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            url = str(item.get("url") or "").strip()
            page_id = extract_notion_id(str(item.get("page_id") or "") or url)
            if not title and not page_id and not url:
                continue
            res_type = str(item.get("resource_type") or "page").strip().lower()
            if res_type not in ("page", "database"):
                res_type = "page"
            cat = str(item.get("category") or "general").strip().lower()
            if cat not in VALID_NOTION_CATEGORIES:
                cat = "general"
            level = str(item.get("cefr_level") or "ALL").strip().upper() or "ALL"
            cleaned.append(
                {
                    "id": str(item.get("id") or f"np_{uuid.uuid4().hex[:10]}"),
                    "title": title or f"Notion {res_type.title()} #{idx + 1}",
                    "page_id": page_id,
                    "url": url,
                    "resource_type": res_type,
                    "category": cat,
                    "cefr_level": level,
                    "notes": str(item.get("notes") or "").strip()[:500],
                    "enabled": bool(item.get("enabled", True)),
                }
            )
        return cleaned

    @classmethod
    def get_selected_notion_page_ids(
        cls, notion_cfg: Optional[Dict[str, Any]]
    ) -> List[str]:
        """Returns selected/enabled Notion root page/database IDs chosen by the user."""
        if not isinstance(notion_cfg, dict):
            return []
        ids: List[str] = []
        seen: set[str] = set()
        for p in notion_cfg.get("pages") or []:
            if not isinstance(p, dict):
                continue
            if p.get("enabled") is False:
                continue
            pid = extract_notion_id(str(p.get("page_id") or p.get("url") or ""))
            norm = re.sub(r"[^0-9a-f]", "", pid.lower())
            if pid and norm and norm not in seen:
                seen.add(norm)
                ids.append(pid)
        return ids

    @classmethod
    def _normalize_target_agents(
        cls, raw_agents: Any, default: Optional[List[str]] = None
    ) -> List[str]:
        fallback = list(default or ["hermes"])
        if raw_agents is None:
            return fallback
        if isinstance(raw_agents, str):
            low = raw_agents.strip().lower()
            if low in ("all", "todos", "*"):
                return list(VALID_EXTENSION_AGENTS)
            raw_list = [
                p.strip().lower() for p in re.split(r"[,;/|]+", low) if p.strip()
            ]
        elif isinstance(raw_agents, (list, tuple, set)):
            raw_list = [str(x).strip().lower() for x in raw_agents if x]
        else:
            return fallback
        if any(x in ("all", "todos", "*") for x in raw_list):
            return list(VALID_EXTENSION_AGENTS)
        out = [a for a in VALID_EXTENSION_AGENTS if a in raw_list]
        return out or fallback

    @classmethod
    def _normalize_mcp_servers(cls, raw_servers: Any) -> List[Dict[str, Any]]:
        if not isinstance(raw_servers, list):
            return []
        cleaned: List[Dict[str, Any]] = []
        seen_names: set[str] = set()
        for idx, item in enumerate(raw_servers[:50]):
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or f"mcp_{idx + 1}").strip()
            clean_name = re.sub(r"[^a-zA-Z0-9_\-]", "_", raw_name).strip("_")[:50]
            if not clean_name or clean_name.lower() in seen_names:
                continue
            seen_names.add(clean_name.lower())
            transport = str(item.get("transport") or "http").strip().lower()
            if transport not in VALID_MCP_TRANSPORTS:
                transport = "http"
            url = str(item.get("url") or "").strip()[:500]
            command = str(item.get("command") or "").strip()[:200]
            raw_args = item.get("args")
            if isinstance(raw_args, str):
                args = [a.strip() for a in raw_args.split() if a.strip()][:30]
            elif isinstance(raw_args, list):
                args = [str(a).strip()[:200] for a in raw_args[:30] if str(a).strip()]
            else:
                args = []
            raw_headers = item.get("headers")
            if isinstance(raw_headers, str) and raw_headers.strip():
                try:
                    raw_headers = json.loads(raw_headers)
                except Exception:
                    raw_headers = {}
            headers = (
                {
                    str(k).strip()[:80]: str(v).strip()[:400]
                    for k, v in raw_headers.items()
                    if str(k).strip()
                }
                if isinstance(raw_headers, dict)
                else {}
            )
            raw_env = item.get("env")
            if isinstance(raw_env, str) and raw_env.strip():
                try:
                    raw_env = json.loads(raw_env)
                except Exception:
                    raw_env = {}
            env_map = (
                {
                    str(k).strip()[:80]: str(v).strip()[:400]
                    for k, v in raw_env.items()
                    if str(k).strip()
                }
                if isinstance(raw_env, dict)
                else {}
            )
            if transport in ("http", "sse") and not url:
                continue
            if transport == "stdio":
                if not command or not cls.is_safe_stdio_command(command, args):
                    continue
            cleaned.append(
                {
                    "id": str(item.get("id") or f"mcp_{uuid.uuid4().hex[:8]}"),
                    "name": clean_name,
                    "transport": transport,
                    "url": url,
                    "command": command,
                    "args": args,
                    "headers": headers,
                    "env": env_map,
                    "target_agents": cls._normalize_target_agents(
                        item.get("target_agents"), default=["hermes", "instinct"]
                    ),
                    "notes": str(item.get("notes") or "").strip()[:300],
                    "enabled": bool(item.get("enabled", True)),
                }
            )
        return cleaned

    @classmethod
    def _normalize_custom_skills(cls, raw_skills: Any) -> List[Dict[str, Any]]:
        if not isinstance(raw_skills, list):
            return []
        cleaned: List[Dict[str, Any]] = []
        seen_names: set[str] = set()
        for item in raw_skills[:50]:
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or "").strip()
            slug = re.sub(r"[^a-z0-9\-_]", "-", raw_name.lower()).strip("-")[:60]
            content = str(item.get("content") or "").strip()[:12000]
            if not slug or not content or slug in seen_names:
                continue
            seen_names.add(slug)
            cleaned.append(
                {
                    "id": str(item.get("id") or f"sk_{uuid.uuid4().hex[:8]}"),
                    "name": slug,
                    "description": str(
                        item.get("description") or f"Custom skill: {slug}"
                    ).strip()[:300],
                    "content": content,
                    "target_agents": cls._normalize_target_agents(
                        item.get("target_agents"), default=["hermes"]
                    ),
                    "enabled": bool(item.get("enabled", True)),
                }
            )
        return cleaned

    @classmethod
    def _normalize_plugins(cls, raw_plugins: Any) -> List[Dict[str, Any]]:
        if not isinstance(raw_plugins, list):
            return []
        cleaned: List[Dict[str, Any]] = []
        seen_names: set[str] = set()
        for idx, item in enumerate(raw_plugins[:50]):
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or f"plugin_{idx + 1}").strip()
            slug = re.sub(r"[^a-z0-9\-_]", "-", raw_name.lower()).strip("-")[:60]
            if not slug or slug in seen_names:
                continue
            ptype = str(item.get("plugin_type") or "prompt_extension").strip().lower()
            if ptype not in VALID_PLUGIN_TYPES:
                ptype = "prompt_extension"
            endpoint_url = str(
                item.get("endpoint_url") or item.get("url") or ""
            ).strip()[:500]
            method = str(item.get("method") or "POST").strip().upper()
            if method not in VALID_HTTP_METHODS:
                method = "POST"
            package_ref = str(item.get("package_ref") or "").strip()[:240]
            instructions = str(
                item.get("instructions") or item.get("content") or ""
            ).strip()[:8000]
            description = str(
                item.get("description") or f"Custom plugin: {slug}"
            ).strip()[:300]

            raw_headers = item.get("headers")
            if isinstance(raw_headers, str) and raw_headers.strip():
                try:
                    raw_headers = json.loads(raw_headers)
                except Exception:
                    raw_headers = {}
            headers = (
                {
                    str(k).strip()[:80]: str(v).strip()[:400]
                    for k, v in raw_headers.items()
                    if str(k).strip()
                }
                if isinstance(raw_headers, dict)
                else {}
            )

            raw_cfg = item.get("config_json")
            if isinstance(raw_cfg, str) and raw_cfg.strip():
                try:
                    raw_cfg = json.loads(raw_cfg)
                except Exception:
                    raw_cfg = {}
            config_json = raw_cfg if isinstance(raw_cfg, dict) else {}

            if ptype in ("http_tool", "webhook") and not endpoint_url:
                continue
            if ptype == "prompt_extension" and not instructions:
                continue
            if ptype == "hermes_package" and not cls.is_safe_package_ref(package_ref):
                continue

            seen_names.add(slug)
            cleaned.append(
                {
                    "id": str(item.get("id") or f"plg_{uuid.uuid4().hex[:8]}"),
                    "name": slug,
                    "plugin_type": ptype,
                    "description": description,
                    "endpoint_url": endpoint_url,
                    "method": method,
                    "headers": headers,
                    "package_ref": package_ref,
                    "config_json": config_json,
                    "instructions": instructions,
                    "target_agents": cls._normalize_target_agents(
                        item.get("target_agents"), default=["hermes"]
                    ),
                    "enabled": bool(item.get("enabled", True)),
                }
            )
        return cleaned

    @classmethod
    def get_active_agent_extensions(
        cls, agent_name: str = "teacher_tati"
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Aggregates enabled custom skills, plugins, and MCP servers assigned to `agent_name`
        (e.g. 'teacher_tati', 'hermes', 'instinct') across staff accounts (cached 60s).
        """
        from shared.cache import sync_cache_get, sync_cache_set

        target = str(agent_name or "teacher_tati").strip().lower()
        cache_key = f"tati_active_agent_extensions_{target}_v1"
        cached = sync_cache_get(cache_key)
        if isinstance(cached, dict):
            return cached

        skills: List[Dict[str, Any]] = []
        plugins: List[Dict[str, Any]] = []
        mcps: List[Dict[str, Any]] = []
        seen_sk: set[str] = set()
        seen_plg: set[str] = set()
        seen_mcp: set[str] = set()
        try:
            from django.contrib.auth import get_user_model

            User = get_user_model()
            staff_users = User.objects.filter(
                role__in=["professor", "teacher", "programador", "admin"]
            ).only("profile")[:10]
            for staff in staff_users:
                prof = staff.profile if isinstance(staff.profile, dict) else {}
                store = (
                    prof.get(cls.PROFILE_KEY)
                    if isinstance(prof.get(cls.PROFILE_KEY), dict)
                    else {}
                )
                h_cfg = (
                    store.get("hermes") if isinstance(store.get("hermes"), dict) else {}
                )

                for sk in cls._normalize_custom_skills(h_cfg.get("custom_skills")):
                    if (
                        sk.get("enabled")
                        and target in (sk.get("target_agents") or [])
                        and sk["name"] not in seen_sk
                    ):
                        seen_sk.add(sk["name"])
                        skills.append(sk)
                for plg in cls._normalize_plugins(h_cfg.get("plugins")):
                    if (
                        plg.get("enabled")
                        and target in (plg.get("target_agents") or [])
                        and plg["name"] not in seen_plg
                    ):
                        seen_plg.add(plg["name"])
                        plugins.append(plg)
                for m in cls._normalize_mcp_servers(h_cfg.get("mcp_servers")):
                    if (
                        m.get("enabled")
                        and target in (m.get("target_agents") or [])
                        and m["name"] not in seen_mcp
                    ):
                        seen_mcp.add(m["name"])
                        mcps.append(m)
        except Exception as exc:
            logger.debug(
                f"[Integrations] get_active_agent_extensions({target}) skipped: {exc}"
            )

        out = {"skills": skills, "plugins": plugins, "mcp_servers": mcps}
        sync_cache_set(cache_key, out, ttl=60)
        return out


    SETUP_VIDEO_CACHE_KEY = "dashboard_setup_tutorial_video_v1"
    ALLOWED_VIDEO_EXTENSIONS = (".mp4", ".webm", ".mov", ".m4v", ".ogg")
    MAX_VIDEO_UPLOAD_BYTES = 150 * 1024 * 1024  # 150 MB

    @staticmethod
    def _setup_video_json_path() -> str:
        media_root = str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
        return os.path.join(media_root, "config", "setup_tutorial_video.json")

    @staticmethod
    def resolve_setup_video_embed(raw_url: str) -> Dict[str, str]:
        """
        Normalizes a video URL (uploaded MP4/WebM/Cloudinary, YouTube, Loom, Vimeo, Google Drive)
        into player_type ('video' or 'iframe'), embed_url, and provider label.
        """
        url = str(raw_url or "").strip()
        if not url:
            return {
                "video_url": "",
                "embed_url": "",
                "player_type": "video",
                "provider": "none",
            }

        low = url.lower()
        # Direct video file or Cloudinary video asset
        path_part = low.split("?", 1)[0].split("#", 1)[0]
        if (
            path_part.endswith((".mp4", ".webm", ".mov", ".m4v", ".ogg"))
            or "/video/upload/" in low
            or "/media/setup_videos/" in low
        ):
            return {
                "video_url": url,
                "embed_url": url,
                "player_type": "video",
                "provider": "direct",
            }

        # YouTube (watch?v=, youtu.be/, shorts/, embed/)
        yt = re.search(
            r"(?:youtube\.com/(?:watch\?v=|embed/|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})",
            url,
        )
        if yt:
            vid = yt.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://www.youtube.com/embed/{vid}?rel=0",
                "player_type": "iframe",
                "provider": "youtube",
            }

        # Loom
        loom = re.search(r"loom\.com/(?:share|embed)/([A-Za-z0-9]+)", url)
        if loom:
            vid = loom.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://www.loom.com/embed/{vid}",
                "player_type": "iframe",
                "provider": "loom",
            }

        # Vimeo
        vimeo = re.search(r"vimeo\.com/(?:video/)?(\d+)", url)
        if vimeo:
            vid = vimeo.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://player.vimeo.com/video/{vid}",
                "player_type": "iframe",
                "provider": "vimeo",
            }

        # Google Drive
        gdrive = re.search(r"drive\.google\.com/file/d/([A-Za-z0-9_-]+)", url)
        if gdrive:
            vid = gdrive.group(1)
            return {
                "video_url": url,
                "embed_url": f"https://drive.google.com/file/d/{vid}/preview",
                "player_type": "iframe",
                "provider": "google_drive",
            }

        return {
            "video_url": url,
            "embed_url": url,
            "player_type": "iframe",
            "provider": "embed",
        }

    ALLOWED_STDIO_COMMANDS = frozenset({"npx", "uvx"})
    FORBIDDEN_STDIO_FLAGS = frozenset(
        {"-e", "--eval", "-c", "--command", "--exec", "-p", "--print"}
    )
    SAFE_PACKAGE_REF_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._/@-]{0,120}$")

    @classmethod
    def is_safe_stdio_command(
        cls, command: str, args: Optional[List[str]] = None
    ) -> bool:
        cmd = (command or "").strip()
        if not cmd or cmd not in cls.ALLOWED_STDIO_COMMANDS:
            return False
        for arg in args or []:
            s = str(arg or "").strip()
            if not s or any(
                ch in s for ch in ("\r", "\n", "\x00", ";", "|", "&", "`", "$")
            ):
                return False
            if s.lower() in cls.FORBIDDEN_STDIO_FLAGS:
                return False
        return True

    @classmethod
    def is_safe_package_ref(cls, package_ref: str) -> bool:
        ref = (package_ref or "").strip()
        if not ref or ".." in ref or "://" in ref:
            return False
        return bool(cls.SAFE_PACKAGE_REF_RE.match(ref))

    @classmethod
    def get_learning_trail_access_policy(cls) -> Dict[str, Any]:
        """
        Política de acesso à Trilha de Aprendizagem:
        - Por padrão (require_payment=False), gratuita no momento até que a Tatiana ative a cobrança.
        - Quando require_payment=True, exige assinatura ativa para o aluno visualizar/interagir com a trilha.
        """
        from shared.cache import sync_cache_get, sync_cache_set
        from shared.app_config import get_staff_roles

        cache_key = "platform_learning_trail_policy_v1"
        cached = sync_cache_get(cache_key)
        if isinstance(cached, dict) and "require_payment" in cached:
            return cached

        policy: Optional[Dict[str, Any]] = None
        try:
            from django.contrib.auth import get_user_model

            User = get_user_model()
            for staff in User.objects.filter(role__in=list(get_staff_roles())).order_by(
                "username"
            )[:10]:
                prof = staff.profile if isinstance(staff.profile, dict) else {}
                saved = prof.get("learning_trail_access_policy")
                if isinstance(saved, dict) and "require_payment" in saved:
                    policy = dict(saved)
                    break
        except Exception:
            pass

        if policy is None:
            env_default = os.getenv(
                "LEARNING_TRAIL_REQUIRES_PAYMENT", "false"
            ).strip().lower() in (
                "true",
                "1",
                "yes",
            )
            policy = {
                "require_payment": env_default,
                "updated_at": None,
                "updated_by": "",
            }

        sync_cache_set(cache_key, policy, ttl=300)
        return policy

    @classmethod
    def set_learning_trail_access_policy(
        cls, staff_user, *, require_payment: bool
    ) -> Dict[str, Any]:
        from shared.cache import sync_cache_delete
        from shared.app_config import get_staff_roles
        from django.contrib.auth import get_user_model

        User = get_user_model()
        now_iso = datetime.now(timezone.utc).isoformat()
        policy = {
            "require_payment": bool(require_payment),
            "updated_at": now_iso,
            "updated_by": getattr(staff_user, "username", "") or "",
        }
        anchor = (
            User.objects.filter(role__in=["teacher", "admin", "programador"])
            .order_by("username")
            .first()
            or User.objects.filter(role__in=list(get_staff_roles()))
            .order_by("username")
            .first()
        )
        if anchor:
            prof = dict(anchor.profile) if isinstance(anchor.profile, dict) else {}
            prof["learning_trail_access_policy"] = policy
            anchor.profile = prof
            anchor.save(update_fields=["profile"])

        sync_cache_delete("platform_learning_trail_policy_v1")
        return policy

    @classmethod
    def _mirror_setup_video_to_db(cls, payload: Optional[Dict[str, Any]]) -> None:
        try:
            from django.contrib.auth import get_user_model
            from shared.app_config import get_staff_roles

            User = get_user_model()
            anchor = (
                User.objects.filter(role__in=["programador", "admin"])
                .order_by("username")
                .first()
                or User.objects.filter(role__in=list(get_staff_roles()))
                .order_by("username")
                .first()
            )
            if not anchor:
                return
            prof = dict(anchor.profile) if isinstance(anchor.profile, dict) else {}
            if payload:
                prof["shared_setup_video"] = payload
            else:
                prof.pop("shared_setup_video", None)
            anchor.profile = prof
            anchor.save(update_fields=["profile"])
        except Exception as exc:
            logger.debug(f"[Integrations] Setup video DB mirror skipped: {exc}")

    @classmethod
    def get_setup_tutorial_video(cls) -> Optional[Dict[str, Any]]:
        """
        Returns the shared onboarding/setup tutorial video pinned at the top of Config
        (configured by Programmer, watched by Teacher Tatiana & staff).
        """
        from shared.cache import sync_cache_get, sync_cache_set

        cached = sync_cache_get(cls.SETUP_VIDEO_CACHE_KEY)
        if isinstance(cached, dict):
            return cached if cached.get("video_url") else None

        data: Optional[Dict[str, Any]] = None
        json_path = cls._setup_video_json_path()
        if os.path.isfile(json_path):
            try:
                with open(json_path, "r", encoding="utf-8") as f:
                    parsed = json.load(f)
                if isinstance(parsed, dict) and parsed.get("video_url"):
                    data = parsed
            except Exception as exc:
                logger.warning(f"[Integrations] Failed reading setup video JSON: {exc}")

        if not data:
            try:
                from django.contrib.auth import get_user_model

                User = get_user_model()
                for staff in User.objects.filter(
                    role__in=["programador", "admin"]
                ).only("profile")[:5]:
                    prof = staff.profile if isinstance(staff.profile, dict) else {}
                    mirrored = prof.get("shared_setup_video")
                    if isinstance(mirrored, dict) and mirrored.get("video_url"):
                        data = dict(mirrored)
                        break
            except Exception:
                pass

        if data and data.get("video_url"):
            resolved = cls.resolve_setup_video_embed(data["video_url"])
            result = {
                "title": str(
                    data.get("title")
                    or "Tutorial: Como configurar Notion & Hermes Agent"
                ).strip(),
                "description": str(
                    data.get("description")
                    or "Assista a este vídeo rápido para conectar sua chave do Notion, escolher suas páginas e ativar o Hermes."
                ).strip(),
                "video_url": resolved["video_url"],
                "embed_url": resolved["embed_url"],
                "player_type": resolved["player_type"],
                "provider": resolved["provider"],
                "source_type": str(data.get("source_type") or "link"),
                "enabled": bool(data.get("enabled", True)),
                "updated_at": data.get("updated_at"),
                "updated_by": data.get("updated_by") or "",
            }
            sync_cache_set(cls.SETUP_VIDEO_CACHE_KEY, result, ttl=600)
            return result

        sync_cache_set(cls.SETUP_VIDEO_CACHE_KEY, {"video_url": ""}, ttl=300)
        return None

    @classmethod
    def save_setup_tutorial_video(
        cls,
        staff_user,
        *,
        video_url: str,
        title: str = "",
        description: str = "",
        enabled: bool = True,
        source_type: str = "link",
    ) -> Dict[str, Any]:
        from shared.cache import sync_cache_delete

        clean_url = str(video_url or "").strip()
        if not clean_url:
            raise ValueError("Video URL is required.")
        if not clean_url.startswith(("http://", "https://", "/media/")):
            raise ValueError("Video URL must start with https://, http://, or /media/.")

        resolved = cls.resolve_setup_video_embed(clean_url)
        now_iso = datetime.now(timezone.utc).isoformat()
        payload = {
            "title": str(title or "").strip()[:160]
            or "Tutorial: Como configurar Notion & Hermes Agent",
            "description": str(description or "").strip()[:500]
            or "Assista a este vídeo rápido para conectar sua chave do Notion, escolher suas páginas e ativar o Hermes.",
            "video_url": resolved["video_url"],
            "embed_url": resolved["embed_url"],
            "player_type": resolved["player_type"],
            "provider": resolved["provider"],
            "source_type": source_type,
            "enabled": bool(enabled),
            "updated_at": now_iso,
            "updated_by": str(getattr(staff_user, "username", "") or "programador"),
        }

        json_path = cls._setup_video_json_path()
        try:
            os.makedirs(os.path.dirname(json_path), exist_ok=True)
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
        except Exception as exc:
            logger.warning(
                f"[Integrations] Failed writing setup video JSON ({json_path}): {exc}"
            )

        cls._mirror_setup_video_to_db(payload)
        sync_cache_delete(cls.SETUP_VIDEO_CACHE_KEY)
        return payload

    @classmethod
    def get_setup_video_upload_signature(cls) -> Dict[str, Any]:
        """
        Generates a short-lived signed Cloudinary direct-upload payload so large recorded
        tutorial videos upload directly from the browser to Cloudinary CDN (0 VPS RAM,
        no proxy body limit, resilient progress bar).
        """
        cloud_name = (os.getenv("CLOUDINARY_CLOUD_NAME") or "").strip()
        api_key = (os.getenv("CLOUDINARY_API_KEY") or "").strip()
        api_secret = (os.getenv("CLOUDINARY_API_SECRET") or "").strip()
        if not (cloud_name and api_key and api_secret):
            return {"ok": True, "direct_upload": False}
        import time as _time

        timestamp = int(_time.time())
        folder = "tati_ai/setup_videos"
        # Official Cloudinary signature: sha1 of sorted params + api_secret
        to_sign = f"folder={folder}&timestamp={timestamp}{api_secret}"
        signature = hashlib.sha1(to_sign.encode("utf-8")).hexdigest()
        return {
            "ok": True,
            "direct_upload": True,
            "cloud_name": cloud_name,
            "api_key": api_key,
            "timestamp": timestamp,
            "folder": folder,
            "signature": signature,
            "upload_url": f"https://api.cloudinary.com/v1_1/{cloud_name}/video/upload",
        }

    @classmethod
    def upload_setup_tutorial_video_streaming(
        cls,
        staff_user,
        *,
        uploaded_file,
        title: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        """
        Streams an uploaded video file directly to disk in 1 MB chunks (constant RAM, safe on 1 GB VPS),
        immediately saves & returns the playable video URL, and offloads Cloudinary CDN persistence
        to a background Celery task so the upload completes even if the user leaves/closes the system!
        """
        filename = getattr(uploaded_file, "name", "tutorial.mp4") or "tutorial.mp4"
        ext = os.path.splitext(filename)[1].lower() or ".mp4"
        if ext not in cls.ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError(
                f"Unsupported video format '{ext}'. Use MP4, WebM, MOV, or M4V."
            )

        media_root = str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
        out_dir = os.path.join(media_root, "setup_videos")
        os.makedirs(out_dir, exist_ok=True)
        safe_name = f"setup_tutorial_{uuid.uuid4().hex[:10]}{ext}"
        out_path = os.path.join(out_dir, safe_name)

        total_bytes = 0
        try:
            with open(out_path, "wb") as dst:
                chunks_fn = getattr(uploaded_file, "chunks", None)
                if callable(chunks_fn):
                    for chunk in chunks_fn(chunk_size=1024 * 1024):
                        total_bytes += len(chunk)
                        if total_bytes > cls.MAX_VIDEO_UPLOAD_BYTES:
                            raise ValueError(
                                "Video file exceeds the 150 MB upload limit. For larger videos, paste a YouTube/Loom/Drive link."
                            )
                        dst.write(chunk)
                else:
                    data = uploaded_file.read()
                    total_bytes = len(data or b"")
                    if total_bytes > cls.MAX_VIDEO_UPLOAD_BYTES:
                        raise ValueError("Video file exceeds the 150 MB upload limit.")
                    dst.write(data)
            if total_bytes == 0:
                raise ValueError("Empty video file.")
        except Exception:
            try:
                if os.path.exists(out_path):
                    os.remove(out_path)
            except OSError:
                pass
            raise

        local_url = f"/media/setup_videos/{safe_name}"
        saved = cls.save_setup_tutorial_video(
            staff_user,
            video_url=local_url,
            title=title,
            description=description,
            enabled=True,
            source_type="upload",
        )

        # Offload Cloudinary CDN persistence asynchronously so the response is instant
        # and finishes safely even if the user closes the browser right away!
        has_cloudinary = bool(
            (os.getenv("CLOUDINARY_CLOUD_NAME") or "").strip()
            and (os.getenv("CLOUDINARY_API_KEY") or "").strip()
            and (os.getenv("CLOUDINARY_API_SECRET") or "").strip()
        )
        if has_cloudinary:
            use_celery = str(os.getenv("USE_CELERY", "false")).strip().lower() in (
                "1",
                "true",
                "yes",
                "on",
            )
            uname = str(getattr(staff_user, "username", "") or "programador")
            try:
                from apps.activities.tasks import upload_setup_video_to_cloudinary_task

                if use_celery:
                    upload_setup_video_to_cloudinary_task.delay(
                        out_path, safe_name, saved["title"], saved["description"], uname
                    )
                else:
                    import threading

                    threading.Thread(
                        target=upload_setup_video_to_cloudinary_task,
                        args=(
                            out_path,
                            safe_name,
                            saved["title"],
                            saved["description"],
                            uname,
                        ),
                        name="setup-video-cdn",
                        daemon=True,
                    ).start()
                saved["cdn_sync_queued"] = True
            except Exception as bg_err:
                logger.warning(
                    f"[Integrations] Background Cloudinary setup video dispatch skipped: {bg_err}"
                )

        return saved

    @classmethod
    def upload_setup_tutorial_video(
        cls,
        staff_user,
        *,
        file_bytes: bytes,
        filename: str,
        title: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        if not file_bytes:
            raise ValueError("Empty video file.")
        if len(file_bytes) > cls.MAX_VIDEO_UPLOAD_BYTES:
            raise ValueError(
                "Video file exceeds the 150 MB upload limit. For larger videos, paste a YouTube/Loom/Drive link."
            )

        ext = os.path.splitext(filename or "tutorial.mp4")[1].lower()
        if ext not in cls.ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError(
                f"Unsupported video format '{ext}'. Use MP4, WebM, MOV, or M4V."
            )

        uploaded_url = ""
        try:
            from apps.activities.services.assets import CloudinaryService

            CloudinaryService.configure()
            if CloudinaryService._configured:
                uploaded_url = CloudinaryService.upload_file(
                    file_content=file_bytes,
                    filename=f"setup_tutorial_{uuid.uuid4().hex[:8]}{ext}",
                    folder="tati_ai/setup_videos",
                )
        except Exception as cloud_err:
            logger.warning(
                f"[Integrations] Cloudinary setup video upload fallback to local media: {cloud_err}"
            )

        if not uploaded_url:
            media_root = str(getattr(settings, "MEDIA_ROOT", "") or "/app/media")
            out_dir = os.path.join(media_root, "setup_videos")
            os.makedirs(out_dir, exist_ok=True)
            safe_name = f"setup_tutorial_{uuid.uuid4().hex[:10]}{ext}"
            out_path = os.path.join(out_dir, safe_name)
            with open(out_path, "wb") as f:
                f.write(file_bytes)
            uploaded_url = f"/media/setup_videos/{safe_name}"

        return cls.save_setup_tutorial_video(
            staff_user,
            video_url=uploaded_url,
            title=title,
            description=description,
            enabled=True,
            source_type="upload",
        )

    @classmethod
    def delete_setup_tutorial_video(cls, staff_user) -> Dict[str, Any]:
        from shared.cache import sync_cache_delete

        json_path = cls._setup_video_json_path()
        if os.path.isfile(json_path):
            try:
                os.remove(json_path)
            except OSError:
                pass
        cls._mirror_setup_video_to_db(None)
        sync_cache_delete(cls.SETUP_VIDEO_CACHE_KEY)
        return {"ok": True, "deleted": True}

    @classmethod
    def list_notion_pages(cls, user, *, refresh: bool = False) -> Dict[str, Any]:
        """
        Lists all Notion pages/databases accessible via the authenticated staff user's
        saved Notion API key, enriched with hierarchy metadata (`is_subpage`, `subpage_count`,
        `subpages_preview`) so they can simply check/uncheck which root pages Hermes can access
        (nested subpages are automatically included).
        """
        token = cls.get_decrypted_secret(user, "notion_api_key")
        store = cls._get_raw_store(user)
        notion_cfg = (
            store.get("notion") if isinstance(store.get("notion"), dict) else {}
        )
        selected_ids = cls.get_selected_notion_page_ids(notion_cfg)

        if not token:
            return {
                "ok": True,
                "configured": False,
                "workspace_name": str(notion_cfg.get("workspace_name") or ""),
                "items": [],
                "total_count": 0,
                "root_count": 0,
                "selected_ids": selected_ids,
            }

        from shared.notion_client import NotionClient

        items = NotionClient.list_all_accessible_items(
            token=token,
            max_items=200,
            cache_key_user=getattr(user, "username", None),
            bypass_cache=bool(refresh),
        )
        root_count = sum(1 for it in items if not it.get("is_subpage"))
        return {
            "ok": True,
            "configured": True,
            "workspace_name": str(notion_cfg.get("workspace_name") or ""),
            "items": items,
            "total_count": len(items),
            "root_count": root_count,
            "selected_ids": selected_ids,
        }

    @classmethod
    def _normalize_trail_agent_config(cls, raw_cfg: Any) -> Dict[str, Any]:
        """Normalizes Taty's Agent config with safe defaults, widget visibility mode, and hard guardrails."""
        src = raw_cfg if isinstance(raw_cfg, dict) else {}
        base = DEFAULT_TRAIL_AGENT_CONFIG

        raw_levels = src.get("cefr_levels")
        if isinstance(raw_levels, list):
            clean_levels = [
                lvl
                for lvl in VALID_CEFR_CODES
                if lvl in {str(x).strip().upper() for x in raw_levels if x}
            ]
        else:
            clean_levels = list(base["cefr_levels"])
        if not clean_levels:
            clean_levels = list(base["cefr_levels"])

        cap_src = (
            src.get("capabilities") if isinstance(src.get("capabilities"), dict) else {}
        )
        capabilities = {
            "orchestrate_cefr_materials": bool(
                cap_src.get("orchestrate_cefr_materials", True)
            ),
            "prepare_exams_for_review": bool(
                cap_src.get(
                    "prepare_exams_for_review",
                    cap_src.get("apply_monthly_evaluation", True),
                )
            ),
            "suggest_learning_trails": bool(
                cap_src.get(
                    "suggest_learning_trails",
                    cap_src.get("suggest_next_activity", True),
                )
            ),
            "answer_exercise_doubts": bool(cap_src.get("answer_exercise_doubts", True)),
            "monitor_engagement_and_nudges": bool(
                cap_src.get(
                    "monitor_engagement_and_nudges",
                    cap_src.get("nudge_inactive_students", True),
                )
            ),
            "generate_monthly_report": bool(
                cap_src.get("generate_monthly_report", True)
            ),
        }

        grd_src = (
            src.get("guardrails") if isinstance(src.get("guardrails"), dict) else {}
        )
        guardrails = {
            # Hard safety guardrails stay True by default (can never be accidentally cleared)
            "never_change_level_autonomously": bool(
                grd_src.get("never_change_level_autonomously", True)
            ),
            "never_discuss_pricing_or_payments": bool(
                grd_src.get("never_discuss_pricing_or_payments", True)
            ),
            "require_teacher_review_for_exams": bool(
                grd_src.get("require_teacher_review_for_exams", True)
            ),
            "preserve_manual_trails_and_edits": bool(
                grd_src.get("preserve_manual_trails_and_edits", True)
            ),
            "require_teacher_review_for_new_content": bool(
                grd_src.get("require_teacher_review_for_new_content", True)
            ),
        }

        ks_src = (
            src.get("knowledge_sources")
            if isinstance(src.get("knowledge_sources"), dict)
            else {}
        )
        knowledge_sources = {
            k: bool(ks_src.get(k, default_v))
            for k, default_v in base["knowledge_sources"].items()
        }

        rules_src = (
            src.get("trail_rules") if isinstance(src.get("trail_rules"), dict) else {}
        )
        cadence = str(rules_src.get("evaluation_cadence") or "monthly").strip().lower()
        if cadence not in ("weekly", "biweekly", "monthly", "quarterly"):
            cadence = "monthly"
        try:
            inactivity_days = max(
                2, min(int(rules_src.get("inactivity_days_threshold") or 5), 30)
            )
        except (TypeError, ValueError):
            inactivity_days = 5
        try:
            report_day = max(1, min(int(rules_src.get("monthly_report_day") or 1), 28))
        except (TypeError, ValueError):
            report_day = 1

        trail_rules = {
            "evaluation_cadence": cadence,
            "inactivity_days_threshold": inactivity_days,
            "monthly_report_day": report_day,
            "custom_rules": str(
                rules_src.get("custom_rules")
                if rules_src.get("custom_rules") is not None
                else base["trail_rules"]["custom_rules"]
            ).strip()[:4000],
        }

        raw_refs = (
            src.get("refinements") if isinstance(src.get("refinements"), list) else []
        )
        refinements: List[Dict[str, Any]] = []
        seen_ref_ids: set[str] = set()
        for item in raw_refs[:60]:
            if not isinstance(item, dict):
                continue
            correction = str(item.get("correction") or "").strip()[:1000]
            if not correction:
                continue
            rid = str(item.get("id") or f"ref_{uuid.uuid4().hex[:8]}").strip()[:40]
            if rid in seen_ref_ids:
                rid = f"ref_{uuid.uuid4().hex[:8]}"
            seen_ref_ids.add(rid)
            refinements.append(
                {
                    "id": rid,
                    "scenario": str(item.get("scenario") or "Ajuste geral").strip()[
                        :160
                    ],
                    "issue": str(item.get("issue") or "").strip()[:500],
                    "correction": correction,
                    "active": bool(item.get("active", True)),
                    "created_at": str(
                        item.get("created_at") or datetime.now(timezone.utc).isoformat()
                    ),
                }
            )

        raw_name = str(src.get("agent_name") or "").strip()[:80]
        if not raw_name or raw_name == LEGACY_DEFAULT_AGENT_NAME:
            agent_name = base["agent_name"]
        else:
            agent_name = raw_name

        raw_obj = str(src.get("objective") or "").strip()[:1500]
        if not raw_obj or raw_obj == LEGACY_DEFAULT_OBJECTIVE:
            objective = base["objective"]
        else:
            objective = raw_obj

        widget_mode = str(src.get("floating_widget_mode") or "both").strip().lower()
        if widget_mode not in VALID_FLOATING_WIDGET_MODES:
            widget_mode = "both"

        return {
            "agent_name": agent_name,
            "brand_name": str(src.get("brand_name") or base["brand_name"]).strip()[:100]
            or base["brand_name"],
            "objective": objective,
            "audience": "",
            "cefr_levels": clean_levels,
            "floating_widget_mode": widget_mode,
            "proactive_cefr_review_enabled": bool(
                src.get("proactive_cefr_review_enabled", True)
            ),
            "tone_style": str(
                src.get("tone_style")
                if src.get("tone_style") is not None
                else base["tone_style"]
            ).strip()[:1500]
            or base["tone_style"],
            "celebrate_progress": bool(src.get("celebrate_progress", True)),
            "pt_fallback_when_stuck": bool(src.get("pt_fallback_when_stuck", True)),
            "capabilities": capabilities,
            "guardrails": guardrails,
            "knowledge_sources": knowledge_sources,
            "trail_rules": trail_rules,
            "refinements": refinements,
        }

    @classmethod
    def get_public_config(cls, user, *, use_cache: bool = True) -> Dict[str, Any]:
        """
        Returns the current authenticated staff user's own Notion + Hermes Agent settings
        with all API keys strictly masked (never exposing raw secrets).
        Always attaches the latest shared setup_video so Teacher Tatiana sees video updates live.
        """
        from shared.cache import sync_cache_get, sync_cache_set
        from shared.hermes_service import HERMES_PROVIDERS_CATALOG

        setup_video = cls.get_setup_tutorial_video()
        uname = str(getattr(user, "username", "") or "").strip().lower()
        cache_key = f"staff_integrations_cfg_{uname}" if uname else ""
        if use_cache and cache_key:
            cached = sync_cache_get(cache_key)
            if isinstance(cached, dict):
                out = dict(cached)
                out["setup_video"] = setup_video
                return out

        store = cls._get_raw_store(user)
        secrets_map = (
            store.get("secrets") if isinstance(store.get("secrets"), dict) else {}
        )
        notion_cfg = (
            store.get("notion") if isinstance(store.get("notion"), dict) else {}
        )
        hermes_cfg = (
            store.get("hermes") if isinstance(store.get("hermes"), dict) else {}
        )
        gcal_cfg = (
            store.get("google_calendar")
            if isinstance(store.get("google_calendar"), dict)
            else {}
        )
        heygen_cfg = (
            store.get("heygen") if isinstance(store.get("heygen"), dict) else {}
        )

        masked_secrets: Dict[str, Dict[str, Any]] = {}
        for field in SECRET_FIELDS:
            plain = decrypt_secret(secrets_map.get(field, ""))
            masked_secrets[field] = {
                "configured": bool(plain),
                "masked": mask_secret(plain) if plain else "",
            }

        default_profile = (
            "programador" if getattr(user, "is_programmer", False) else "tatiana"
        )
        tg_cfg = (
            hermes_cfg.get("telegram")
            if isinstance(hermes_cfg.get("telegram"), dict)
            else {}
        )
        instinct_cfg = (
            hermes_cfg.get("instinct")
            if isinstance(hermes_cfg.get("instinct"), dict)
            else {}
        )

        channel = str(hermes_cfg.get("channel") or "dashboard").strip().lower()
        if channel not in VALID_HERMES_CHANNELS:
            channel = "dashboard"
        context_mode = str(hermes_cfg.get("context_mode") or "large").strip().lower()
        if context_mode not in VALID_CONTEXT_MODES:
            context_mode = "large"
        max_ctx_turns = int(hermes_cfg.get("max_context_turns") or 20)
        max_ctx_turns = max(4, min(max_ctx_turns, 40))
        inst_proto = str(instinct_cfg.get("protocol") or "auto").strip().lower()
        if inst_proto not in VALID_INSTINCT_PROTOCOLS:
            inst_proto = "auto"

        result = {
            "account": cls.get_account_scope(user),
            "notion": {
                "enabled": bool(
                    notion_cfg.get(
                        "enabled", bool(masked_secrets["notion_api_key"]["configured"])
                    )
                ),
                "workspace_name": str(notion_cfg.get("workspace_name") or ""),
                "default_parent_page_id": str(
                    notion_cfg.get("default_parent_page_id") or ""
                ),
                "default_parent_page_url": str(
                    notion_cfg.get("default_parent_page_url") or ""
                ),
                "api_key_configured": masked_secrets["notion_api_key"]["configured"],
                "api_key_masked": masked_secrets["notion_api_key"]["masked"],
                "pages": cls._normalize_notion_pages(notion_cfg.get("pages")),
                "last_tested_at": notion_cfg.get("last_tested_at"),
                "last_test_status": notion_cfg.get("last_test_status"),
            },
            "hermes": {
                "enabled": bool(hermes_cfg.get("enabled", True)),
                "profile_name": str(hermes_cfg.get("profile_name") or default_profile),
                "provider": str(hermes_cfg.get("provider") or "openrouter"),
                "model": str(hermes_cfg.get("model") or "google/gemini-2.5-flash"),
                "custom_base_url": str(hermes_cfg.get("custom_base_url") or ""),
                "ai_api_key_configured": masked_secrets["hermes_ai_api_key"][
                    "configured"
                ],
                "ai_api_key_masked": masked_secrets["hermes_ai_api_key"]["masked"],
                "channel": channel,
                "context_mode": context_mode,
                "max_context_turns": max_ctx_turns,
                "enable_tati_mcp": bool(hermes_cfg.get("enable_tati_mcp", True)),
                "sync_notion_to_hermes": bool(
                    hermes_cfg.get("sync_notion_to_hermes", True)
                ),
                "persona_instructions": str(
                    hermes_cfg.get("persona_instructions")
                    or "Help Teacher Tatiana and Programmer manage all Tati_AI activities, analyze student performance, create English CEFR materials, and organize Notion."
                ),
                "trail_agent": cls._normalize_trail_agent_config(
                    hermes_cfg.get("trail_agent")
                ),
                "mcp_servers": cls._normalize_mcp_servers(
                    hermes_cfg.get("mcp_servers")
                ),
                "custom_skills": cls._normalize_custom_skills(
                    hermes_cfg.get("custom_skills")
                ),
                "plugins": cls._normalize_plugins(hermes_cfg.get("plugins")),
                "instinct": {
                    "enabled": bool(instinct_cfg.get("enabled", False)),
                    "name": str(instinct_cfg.get("name") or "Instinct").strip()[:60]
                    or "Instinct",
                    "api_url": str(instinct_cfg.get("api_url") or "").strip()[:400],
                    "protocol": inst_proto,
                    "model": str(instinct_cfg.get("model") or "").strip()[:120],
                    "api_key_configured": masked_secrets["instinct_api_key"][
                        "configured"
                    ],
                    "api_key_masked": masked_secrets["instinct_api_key"]["masked"],
                },
                "telegram": {
                    "release_enabled": bool(tg_cfg.get("release_enabled", False)),
                    "voice_notes_enabled": bool(
                        tg_cfg.get("voice_notes_enabled", True)
                    ),
                    "bot_token_configured": masked_secrets["telegram_bot_token"][
                        "configured"
                    ],
                    "bot_token_masked": masked_secrets["telegram_bot_token"]["masked"],
                    "chat_id": str(tg_cfg.get("chat_id") or ""),
                    "allowed_users": str(tg_cfg.get("allowed_users") or ""),
                },
                "last_synced_at": hermes_cfg.get("last_synced_at"),
            },
            "google_calendar": {
                "enabled": bool(
                    gcal_cfg.get(
                        "enabled",
                        masked_secrets["google_calendar_ical_url"]["configured"],
                    )
                ),
                "calendar_name": str(gcal_cfg.get("calendar_name") or ""),
                "pre_class_briefing_minutes": max(
                    5, min(int(gcal_cfg.get("pre_class_briefing_minutes") or 15), 120)
                ),
                "ical_url_configured": masked_secrets["google_calendar_ical_url"][
                    "configured"
                ],
                "ical_url_masked": masked_secrets["google_calendar_ical_url"]["masked"],
                "last_tested_at": gcal_cfg.get("last_tested_at"),
                "last_upcoming_count": int(gcal_cfg.get("last_upcoming_count") or 0),
            },
            "heygen": {
                "enabled": bool(heygen_cfg.get("enabled", False)),
                "avatar_id": str(heygen_cfg.get("avatar_id") or "").strip(),
                "voice_id": str(heygen_cfg.get("voice_id") or "").strip(),
                "api_key_configured": masked_secrets["heygen_api_key"]["configured"],
                "api_key_masked": masked_secrets["heygen_api_key"]["masked"],
                "last_tested_at": heygen_cfg.get("last_tested_at"),
                "last_test_status": heygen_cfg.get("last_test_status"),
            },
            "providers_catalog": HERMES_PROVIDERS_CATALOG,
            "secrets": masked_secrets,
            "hermes_chat_history": cls.get_hermes_chat_history(user),
            "hermes_active_session_id": store.get("hermes_active_session_id") or None,
            "setup_video": setup_video,
            "updated_at": store.get("updated_at"),
        }
        if cache_key:
            sync_cache_set(cache_key, result, ttl=300)
        return result

    @classmethod
    def update_config(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Updates ONLY the authenticated user's own Notion + Hermes Agent config.
        Existing encrypted secrets are preserved unless explicitly replaced or cleared.
        """
        store = cls._get_raw_store(user)
        secrets_map = (
            dict(store.get("secrets") or {})
            if isinstance(store.get("secrets"), dict)
            else {}
        )
        notion_cfg = (
            dict(store.get("notion") or {})
            if isinstance(store.get("notion"), dict)
            else {}
        )
        hermes_cfg = (
            dict(store.get("hermes") or {})
            if isinstance(store.get("hermes"), dict)
            else {}
        )
        gcal_cfg = (
            dict(store.get("google_calendar") or {})
            if isinstance(store.get("google_calendar"), dict)
            else {}
        )
        heygen_cfg = (
            dict(store.get("heygen") or {})
            if isinstance(store.get("heygen"), dict)
            else {}
        )

        # 1. Update secrets safely
        clear_keys = set(payload.get("clear_secrets") or [])
        incoming_secrets = (
            dict(payload.get("secrets") or {})
            if isinstance(payload.get("secrets"), dict)
            else {}
        )

        notion_in = (
            payload.get("notion") if isinstance(payload.get("notion"), dict) else {}
        )
        hermes_in = (
            payload.get("hermes") if isinstance(payload.get("hermes"), dict) else {}
        )
        gcal_in = (
            payload.get("google_calendar")
            if isinstance(payload.get("google_calendar"), dict)
            else {}
        )
        heygen_in = (
            payload.get("heygen") if isinstance(payload.get("heygen"), dict) else {}
        )

        if "api_key" in notion_in and notion_in.get("api_key") is not None:
            incoming_secrets["notion_api_key"] = notion_in.get("api_key")
        if "ai_api_key" in hermes_in and hermes_in.get("ai_api_key") is not None:
            incoming_secrets["hermes_ai_api_key"] = hermes_in.get("ai_api_key")
        if (
            isinstance(hermes_in.get("telegram"), dict)
            and hermes_in["telegram"].get("bot_token") is not None
        ):
            incoming_secrets["telegram_bot_token"] = hermes_in["telegram"].get(
                "bot_token"
            )
        if (
            isinstance(hermes_in.get("instinct"), dict)
            and hermes_in["instinct"].get("api_key") is not None
        ):
            incoming_secrets["instinct_api_key"] = hermes_in["instinct"].get("api_key")
        if "ical_url" in gcal_in and gcal_in.get("ical_url") is not None:
            incoming_secrets["google_calendar_ical_url"] = gcal_in.get("ical_url")
        if "api_key" in heygen_in and heygen_in.get("api_key") is not None:
            incoming_secrets["heygen_api_key"] = heygen_in.get("api_key")

        for field in SECRET_FIELDS:
            if field in clear_keys:
                secrets_map.pop(field, None)
                continue
            val = incoming_secrets.get(field)
            if isinstance(val, str):
                trimmed = val.strip()
                if trimmed and "••••" not in trimmed:
                    secrets_map[field] = encrypt_secret(trimmed)

        # 2. Update Notion workspace & structured pages
        if notion_in:
            if "enabled" in notion_in:
                notion_cfg["enabled"] = bool(notion_in.get("enabled"))
            if "workspace_name" in notion_in:
                notion_cfg["workspace_name"] = str(
                    notion_in.get("workspace_name") or ""
                ).strip()[:150]
            if "default_parent_page_url" in notion_in:
                parent_url = str(
                    notion_in.get("default_parent_page_url") or ""
                ).strip()[:500]
                notion_cfg["default_parent_page_url"] = parent_url
                if parent_url and not notion_in.get("default_parent_page_id"):
                    notion_cfg["default_parent_page_id"] = extract_notion_id(parent_url)
            if "default_parent_page_id" in notion_in:
                raw_pid = str(notion_in.get("default_parent_page_id") or "").strip()
                notion_cfg["default_parent_page_id"] = (
                    extract_notion_id(raw_pid) if raw_pid else ""
                )
            if "pages" in notion_in and isinstance(notion_in.get("pages"), list):
                notion_cfg["pages"] = cls._normalize_notion_pages(
                    notion_in.get("pages")
                )

        # 3. Update Hermes Agent settings (provider, model, channel: whatsapp/telegram/dashboard)
        if hermes_in:
            if "enabled" in hermes_in:
                hermes_cfg["enabled"] = bool(hermes_in.get("enabled"))
            if "provider" in hermes_in:
                hermes_cfg["provider"] = (
                    str(hermes_in.get("provider") or "openrouter").strip().lower()[:60]
                )
            if "model" in hermes_in:
                hermes_cfg["model"] = str(hermes_in.get("model") or "").strip()[:160]
            if "custom_base_url" in hermes_in:
                hermes_cfg["custom_base_url"] = str(
                    hermes_in.get("custom_base_url") or ""
                ).strip()[:300]
            if "channel" in hermes_in:
                ch = str(hermes_in.get("channel") or "dashboard").strip().lower()
                hermes_cfg["channel"] = (
                    ch if ch in VALID_HERMES_CHANNELS else "dashboard"
                )
            if "context_mode" in hermes_in:
                cm = str(hermes_in.get("context_mode") or "large").strip().lower()
                hermes_cfg["context_mode"] = (
                    cm if cm in VALID_CONTEXT_MODES else "large"
                )
            if "max_context_turns" in hermes_in:
                try:
                    hermes_cfg["max_context_turns"] = max(
                        4, min(int(hermes_in.get("max_context_turns") or 20), 40)
                    )
                except (TypeError, ValueError):
                    hermes_cfg["max_context_turns"] = 20
            if "enable_tati_mcp" in hermes_in:
                hermes_cfg["enable_tati_mcp"] = bool(hermes_in.get("enable_tati_mcp"))
            if "sync_notion_to_hermes" in hermes_in:
                hermes_cfg["sync_notion_to_hermes"] = bool(
                    hermes_in.get("sync_notion_to_hermes")
                )
            if "persona_instructions" in hermes_in:
                hermes_cfg["persona_instructions"] = str(
                    hermes_in.get("persona_instructions") or ""
                ).strip()[:4000]
            if "trail_agent" in hermes_in and isinstance(
                hermes_in.get("trail_agent"), dict
            ):
                merged_ta = cls._normalize_trail_agent_config(
                    hermes_cfg.get("trail_agent")
                )
                ta_in = hermes_in["trail_agent"]
                for k, v in ta_in.items():
                    if k in (
                        "capabilities",
                        "guardrails",
                        "knowledge_sources",
                        "trail_rules",
                    ) and isinstance(v, dict):
                        merged_ta[k] = {**merged_ta.get(k, {}), **v}
                    else:
                        merged_ta[k] = v
                hermes_cfg["trail_agent"] = cls._normalize_trail_agent_config(merged_ta)
            if "mcp_servers" in hermes_in and isinstance(
                hermes_in.get("mcp_servers"), list
            ):
                hermes_cfg["mcp_servers"] = cls._normalize_mcp_servers(
                    hermes_in.get("mcp_servers")
                )
            if "custom_skills" in hermes_in and isinstance(
                hermes_in.get("custom_skills"), list
            ):
                hermes_cfg["custom_skills"] = cls._normalize_custom_skills(
                    hermes_in.get("custom_skills")
                )
            if "plugins" in hermes_in and isinstance(hermes_in.get("plugins"), list):
                hermes_cfg["plugins"] = cls._normalize_plugins(hermes_in.get("plugins"))
            if isinstance(hermes_in.get("instinct"), dict):
                inst_in = hermes_in["instinct"]
                inst_cur = (
                    dict(hermes_cfg.get("instinct") or {})
                    if isinstance(hermes_cfg.get("instinct"), dict)
                    else {}
                )
                if "enabled" in inst_in:
                    inst_cur["enabled"] = bool(inst_in.get("enabled"))
                if "name" in inst_in:
                    inst_cur["name"] = (
                        str(inst_in.get("name") or "Instinct").strip()[:60]
                        or "Instinct"
                    )
                if "api_url" in inst_in:
                    inst_cur["api_url"] = str(inst_in.get("api_url") or "").strip()[
                        :400
                    ]
                if "protocol" in inst_in:
                    pr = str(inst_in.get("protocol") or "auto").strip().lower()
                    inst_cur["protocol"] = (
                        pr if pr in VALID_INSTINCT_PROTOCOLS else "auto"
                    )
                if "model" in inst_in:
                    inst_cur["model"] = str(inst_in.get("model") or "").strip()[:120]
                hermes_cfg["instinct"] = inst_cur
            # Programmers can optionally customize their test profile name; teacher stays on 'tatiana'
            if "profile_name" in hermes_in and getattr(user, "is_programmer", False):
                clean_prof = re.sub(
                    r"[^a-z0-9_\-]",
                    "",
                    str(hermes_in.get("profile_name") or "").lower().strip(),
                )[:32]
                if clean_prof:
                    hermes_cfg["profile_name"] = clean_prof

            if isinstance(hermes_in.get("telegram"), dict):
                tg_in = hermes_in["telegram"]
                tg_cur = (
                    dict(hermes_cfg.get("telegram") or {})
                    if isinstance(hermes_cfg.get("telegram"), dict)
                    else {}
                )
                if "release_enabled" in tg_in and getattr(user, "is_programmer", False):
                    tg_cur["release_enabled"] = bool(tg_in.get("release_enabled"))
                if "voice_notes_enabled" in tg_in:
                    tg_cur["voice_notes_enabled"] = bool(
                        tg_in.get("voice_notes_enabled")
                    )
                if "chat_id" in tg_in:
                    tg_cur["chat_id"] = str(tg_in.get("chat_id") or "").strip()[:80]
                if "allowed_users" in tg_in:
                    tg_cur["allowed_users"] = str(
                        tg_in.get("allowed_users") or ""
                    ).strip()[:200]
                hermes_cfg["telegram"] = tg_cur

            # Guard: keep channel locked to 'dashboard' while Telegram is not yet released
            tg_state = (
                hermes_cfg.get("telegram")
                if isinstance(hermes_cfg.get("telegram"), dict)
                else {}
            )
            if not bool(tg_state.get("release_enabled", False)):
                hermes_cfg["channel"] = "dashboard"

            # Remove legacy WhatsApp Hermes channel settings (Hermes uses Dashboard and/or Telegram only)
            hermes_cfg.pop("whatsapp", None)

        # 4. Update Google Calendar (read-only iCal feed)
        if gcal_in:
            if "enabled" in gcal_in:
                gcal_cfg["enabled"] = bool(gcal_in.get("enabled"))
            if "calendar_name" in gcal_in:
                gcal_cfg["calendar_name"] = str(
                    gcal_in.get("calendar_name") or ""
                ).strip()[:140]
            if "pre_class_briefing_minutes" in gcal_in:
                try:
                    gcal_cfg["pre_class_briefing_minutes"] = max(
                        5,
                        min(int(gcal_in.get("pre_class_briefing_minutes") or 15), 120),
                    )
                except (TypeError, ValueError):
                    gcal_cfg["pre_class_briefing_minutes"] = 15

        if heygen_in:
            if "enabled" in heygen_in:
                heygen_cfg["enabled"] = bool(heygen_in.get("enabled"))
            if "avatar_id" in heygen_in:
                heygen_cfg["avatar_id"] = str(heygen_in.get("avatar_id") or "").strip()[
                    :180
                ]
            if "voice_id" in heygen_in:
                heygen_cfg["voice_id"] = str(heygen_in.get("voice_id") or "").strip()[
                    :180
                ]

        now_iso = datetime.now(timezone.utc).isoformat()
        store["secrets"] = secrets_map
        store["notion"] = notion_cfg
        store["hermes"] = hermes_cfg
        store["google_calendar"] = gcal_cfg
        store["heygen"] = heygen_cfg
        # Clean up removed legacy keys if present
        store.pop("other", None)
        store["updated_at"] = now_iso

        cls._save_raw_store(user, store)
        logger.info(
            f"[Integrations] Updated Notion+Hermes config for '{user.username}' (role={user.role})"
        )
        return cls.get_public_config(user)

    @classmethod
    def mark_hermes_synced(cls, user, synced_at_iso: str) -> None:
        store = cls._get_raw_store(user)
        hermes_cfg = (
            dict(store.get("hermes") or {})
            if isinstance(store.get("hermes"), dict)
            else {}
        )
        hermes_cfg["last_synced_at"] = synced_at_iso
        store["hermes"] = hermes_cfg
        cls._save_raw_store(user, store)

    @classmethod
    def get_hermes_chat_history(cls, user) -> List[Dict[str, Any]]:
        store = cls._get_raw_store(user)
        hist = store.get("hermes_chat_history")
        return list(hist)[-80:] if isinstance(hist, list) else []

    @classmethod
    def append_hermes_chat_turn(
        cls,
        user,
        user_msg: str,
        assistant_reply: str,
        status: str = "ok",
        actions: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        now_iso = datetime.now(timezone.utc).isoformat()
        store = cls._get_raw_store(user)
        hist = (
            list(store.get("hermes_chat_history") or [])
            if isinstance(store.get("hermes_chat_history"), list)
            else []
        )
        hist.append(
            {
                "id": uuid.uuid4().hex[:10],
                "role": "user",
                "content": user_msg,
                "created_at": now_iso,
            }
        )
        assistant_entry: Dict[str, Any] = {
            "id": uuid.uuid4().hex[:10],
            "role": "assistant",
            "content": assistant_reply,
            "status": status,
            "created_at": now_iso,
        }
        if actions:
            assistant_entry["actions"] = [
                {
                    "ok": bool(a.get("ok")),
                    "action": a.get("action"),
                    "title": a.get("title"),
                    "status_label": a.get("status_label"),
                    "card_count": a.get("card_count"),
                    "dashboard_url": a.get("dashboard_url"),
                    "dashboard_label": a.get("dashboard_label"),
                    "url": a.get("url"),
                }
                for a in actions
                if isinstance(a, dict)
                and a.get("ok")
                and (a.get("dashboard_url") or a.get("url"))
            ]
        hist.append(assistant_entry)
        hist = hist[-80:]
        store["hermes_chat_history"] = hist
        cls._save_raw_store(user, store)
        return hist

    @classmethod
    def get_hermes_active_session_id(cls, user) -> Optional[str]:
        store = cls._get_raw_store(user)
        sid = str(store.get("hermes_active_session_id") or "").strip()
        return sid or None

    @classmethod
    def set_hermes_active_session_id(cls, user, session_id: Optional[str]) -> None:
        store = cls._get_raw_store(user)
        clean_id = str(session_id or "").strip() or None
        if store.get("hermes_active_session_id") == clean_id:
            return
        if clean_id:
            store["hermes_active_session_id"] = clean_id
        else:
            store.pop("hermes_active_session_id", None)
        cls._save_raw_store(user, store)

    @classmethod
    def clear_hermes_chat_history(
        cls, user, clear_active_session: bool = False
    ) -> List[Dict[str, Any]]:
        store = cls._get_raw_store(user)
        store["hermes_chat_history"] = []
        if clear_active_session:
            store.pop("hermes_active_session_id", None)
        cls._save_raw_store(user, store)
        return []

    @classmethod
    def _extract_notion_title(cls, obj: Dict[str, Any]) -> str:
        if obj.get("object") == "database":
            title_arr = obj.get("title") or []
            if isinstance(title_arr, list):
                txt = "".join(
                    t.get("plain_text", "") for t in title_arr if isinstance(t, dict)
                ).strip()
                if txt:
                    return txt
        props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
        for prop_val in props.values():
            if isinstance(prop_val, dict) and prop_val.get("type") == "title":
                title_arr = prop_val.get("title") or []
                txt = "".join(
                    t.get("plain_text", "") for t in title_arr if isinstance(t, dict)
                ).strip()
                if txt:
                    return txt
        return "Untitled Notion Item"

    @classmethod
    def test_notion_connection(
        cls, user, override_token: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Tests the user's Notion integration token live against Notion API (/v1/users/me + /v1/search)
        and discovers pages & databases shared with the integration for 1-click import.
        """
        token = (override_token or "").strip()
        if not token or "••••" in token:
            token = cls.get_decrypted_secret(user, "notion_api_key")

        if not token:
            return {
                "ok": False,
                "error": "No Notion API token configured for your account yet. Paste your Notion Integration Secret first.",
                "discovered_pages": [],
            }

        headers = {
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_API_VERSION,
            "Content-Type": "application/json",
        }

        now_iso = datetime.now(timezone.utc).isoformat()
        try:
            with httpx.Client(timeout=12.0) as client:
                me_res = client.get(f"{NOTION_BASE_URL}/users/me", headers=headers)
                if me_res.status_code != 200:
                    err_detail = ""
                    try:
                        err_detail = me_res.json().get("message", "")
                    except Exception:
                        err_detail = me_res.text[:200]
                    return {
                        "ok": False,
                        "status_code": me_res.status_code,
                        "error": f"Notion rejected the token ({me_res.status_code}): {err_detail or 'Unauthorized'}",
                        "discovered_pages": [],
                    }

                me_data = me_res.json()
                bot_info = (
                    me_data.get("bot") if isinstance(me_data.get("bot"), dict) else {}
                )
                workspace_name = (
                    bot_info.get("workspace_name")
                    or me_data.get("name")
                    or "Notion Workspace"
                )

            # Paginate ALL accessible pages, databases & Wikis (including parent breadcrumbs)
            from shared.notion_client import NotionClient

            discovered = NotionClient.list_all_accessible_items(
                token=token,
                max_items=200,
                cache_key_user=getattr(user, "username", None),
                bypass_cache=True,
            )

            try:
                store = cls._get_raw_store(user)
                notion_cfg = (
                    dict(store.get("notion") or {})
                    if isinstance(store.get("notion"), dict)
                    else {}
                )
                notion_cfg["last_tested_at"] = now_iso
                notion_cfg["last_test_status"] = "connected"
                if not notion_cfg.get("workspace_name") and workspace_name:
                    notion_cfg["workspace_name"] = workspace_name
                store["notion"] = notion_cfg
                cls._save_raw_store(user, store)
            except Exception:
                pass

            return {
                "ok": True,
                "bot_name": me_data.get("name") or "Notion Integration",
                "workspace_name": workspace_name,
                "discovered_count": len(discovered),
                "discovered_pages": discovered,
                "tested_at": now_iso,
            }
        except httpx.TimeoutException:
            return {
                "ok": False,
                "error": "Timed out connecting to Notion API. Please try again.",
                "discovered_pages": [],
            }
        except Exception as e:
            logger.warning(
                f"[Integrations] Notion test error for '{user.username}': {e}"
            )
            return {
                "ok": False,
                "error": f"Connection error: {e}",
                "discovered_pages": [],
            }

    @classmethod
    def test_google_calendar_connection(
        cls,
        user,
        *,
        override_url: Optional[str] = None,
        days_ahead: int = 7,
    ) -> Dict[str, Any]:
        from shared.agent_phase2_service import GoogleCalendarIcsService

        url = (override_url or "").strip()
        if not url or "••••" in url:
            url = cls.get_decrypted_secret(user, "google_calendar_ical_url")
        if not url:
            return {
                "ok": False,
                "error": "Cole o link secreto iCal (.ics) do seu Google Calendar antes de testar.",
                "events": [],
            }

        res = GoogleCalendarIcsService.fetch_upcoming_classes(
            url, days_ahead=days_ahead
        )
        if res.get("ok"):
            now_iso = datetime.now(timezone.utc).isoformat()
            try:
                store = cls._get_raw_store(user)
                gcal_cfg = (
                    dict(store.get("google_calendar") or {})
                    if isinstance(store.get("google_calendar"), dict)
                    else {}
                )
                gcal_cfg["last_tested_at"] = now_iso
                gcal_cfg["last_upcoming_count"] = int(res.get("count") or 0)
                if not gcal_cfg.get("calendar_name") and res.get("calendar_name"):
                    gcal_cfg["calendar_name"] = str(res["calendar_name"])[:140]
                store["google_calendar"] = gcal_cfg
                cls._save_raw_store(user, store)
            except Exception:
                pass
        return res

    @classmethod
    def get_upcoming_calendar_classes(
        cls, user, *, days_ahead: int = 7
    ) -> Dict[str, Any]:
        from shared.agent_phase2_service import GoogleCalendarIcsService

        url = cls.get_decrypted_secret(user, "google_calendar_ical_url")
        if not url:
            return {
                "ok": True,
                "configured": False,
                "calendar_name": "",
                "count": 0,
                "events": [],
            }
        res = GoogleCalendarIcsService.fetch_upcoming_classes(
            url, days_ahead=days_ahead
        )
        res["configured"] = True
        return res

    @classmethod
    def get_heygen_runtime_config(cls, user) -> Dict[str, Any]:
        """Retorna a configuração descriptografada do HeyGen do usuário staff (ou vazio se não configurado)."""
        if user is None:
            return {"enabled": False, "api_key": "", "avatar_id": "", "voice_id": ""}
        store = cls._get_raw_store(user)
        heygen_cfg = (
            store.get("heygen") if isinstance(store.get("heygen"), dict) else {}
        )
        api_key = cls.get_decrypted_secret(user, "heygen_api_key")
        return {
            "enabled": bool(heygen_cfg.get("enabled", False)),
            "api_key": api_key,
            "avatar_id": str(heygen_cfg.get("avatar_id") or "").strip(),
            "voice_id": str(heygen_cfg.get("voice_id") or "").strip(),
        }

    @classmethod
    def test_heygen_connection(
        cls,
        user,
        *,
        override_api_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Valida a API Key do HeyGen consultando /v2/avatars (sem gerar vídeo nem gastar créditos)."""
        key = (override_api_key or "").strip()
        if not key or "••••" in key:
            key = cls.get_decrypted_secret(user, "heygen_api_key")
        if not key:
            return {
                "ok": False,
                "error": "Informe a API Key do HeyGen antes de testar a conexão.",
                "avatars_count": 0,
            }
        try:
            with httpx.Client(timeout=15.0) as client:
                res = client.get(
                    "https://api.heygen.com/v2/avatars",
                    headers={"X-Api-Key": key, "Accept": "application/json"},
                )
            if res.status_code != 200:
                return {
                    "ok": False,
                    "error": f"HeyGen recusou a chave (HTTP {res.status_code}). Verifique sua API Key.",
                    "avatars_count": 0,
                }
            data = (res.json() or {}).get("data") or {}
            avatars = data.get("avatars") or []
            now_iso = datetime.now(timezone.utc).isoformat()
            try:
                store = cls._get_raw_store(user)
                heygen_cfg = (
                    dict(store.get("heygen") or {})
                    if isinstance(store.get("heygen"), dict)
                    else {}
                )
                heygen_cfg["last_tested_at"] = now_iso
                heygen_cfg["last_test_status"] = f"ok ({len(avatars)} avatares)"
                store["heygen"] = heygen_cfg
                cls._save_raw_store(user, store)
            except Exception:
                pass
            return {
                "ok": True,
                "avatars_count": len(avatars),
                "sample_avatars": [
                    {
                        "avatar_id": str(a.get("avatar_id") or ""),
                        "avatar_name": str(
                            a.get("avatar_name") or a.get("avatar_id") or ""
                        ),
                    }
                    for a in avatars[:12]
                    if isinstance(a, dict)
                ],
                "message": f"Conexão HeyGen validada! {len(avatars)} avatar(es) disponível(is).",
            }
        except Exception as exc:
            return {
                "ok": False,
                "error": f"Não foi possível conectar na API do HeyGen: {str(exc)[:180]}",
                "avatars_count": 0,
            }
