import base64
import hashlib
import logging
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
    "groq_api_key",
    "gemini_api_key",
    "openai_api_key",
    "telegram_bot_token",
    "webhook_secret",
)

VALID_NOTION_CATEGORIES = (
    "lesson_plans",
    "student_notes",
    "materials",
    "vocabulary",
    "prompts",
    "exams",
    "general",
)


def _get_fernet() -> Fernet:
    raw_secret = getattr(settings, "SECRET_KEY", "tati-ai-fallback-secret") or "tati-ai-fallback-secret"
    digest = hashlib.sha256(f"tati-staff-integrations:{raw_secret}".encode("utf-8")).digest()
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
        logger.warning("[Integrations] Failed decrypting stored secret (SECRET_KEY changed or corrupted).")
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

    # Match hyphenated UUID first
    uuid_match = re.search(
        r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})",
        raw,
    )
    if uuid_match:
        return uuid_match.group(1).lower()

    # Match 32 continuous hex chars (commonly at the end of Notion URLs before ?v=...)
    no_query = raw.split("?", 1)[0].split("#", 1)[0]
    hex_matches = re.findall(r"([0-9a-fA-F]{32})", no_query)
    if hex_matches:
        h = hex_matches[-1].lower()
        return f"{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}"

    return raw


class StaffIntegrationsService:
    """
    Per-account isolated integrations manager stored in User.profile['staff_integrations'].
    Teacher Tatiana and Programmer (Caio) each have their own completely isolated Notion
    API keys, structured Notion pages/databases, Drive folders, and test keys.
    """

    PROFILE_KEY = "staff_integrations"

    @classmethod
    def _get_raw_store(cls, user) -> Dict[str, Any]:
        prof = user.profile if isinstance(getattr(user, "profile", None), dict) else {}
        store = prof.get(cls.PROFILE_KEY)
        return dict(store) if isinstance(store, dict) else {}

    @classmethod
    def get_account_scope(cls, user) -> Dict[str, str]:
        is_prog = bool(getattr(user, "is_programmer", False))
        role = str(getattr(user, "role", "") or "").lower().strip()
        return {
            "scope": "programmer_sandbox" if is_prog else "teacher_workspace",
            "label": "Programmer Sandbox (Isolated Test Keys)" if is_prog else "Teacher Tatiana Workspace",
            "username": getattr(user, "username", ""),
            "name": getattr(user, "name", "") or getattr(user, "username", ""),
            "role": role,
        }

    @classmethod
    def get_decrypted_secret(cls, user, secret_name: str) -> str:
        if secret_name not in SECRET_FIELDS:
            return ""
        store = cls._get_raw_store(user)
        secrets_map = store.get("secrets") if isinstance(store.get("secrets"), dict) else {}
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
    def get_public_config(cls, user) -> Dict[str, Any]:
        """
        Returns the current authenticated staff user's own integration settings
        with all API keys strictly masked (never exposing raw secrets).
        """
        store = cls._get_raw_store(user)
        secrets_map = store.get("secrets") if isinstance(store.get("secrets"), dict) else {}
        notion_cfg = store.get("notion") if isinstance(store.get("notion"), dict) else {}
        other_cfg = store.get("other") if isinstance(store.get("other"), dict) else {}

        masked_secrets: Dict[str, Dict[str, Any]] = {}
        for field in SECRET_FIELDS:
            plain = decrypt_secret(secrets_map.get(field, ""))
            masked_secrets[field] = {
                "configured": bool(plain),
                "masked": mask_secret(plain) if plain else "",
            }

        return {
            "account": cls.get_account_scope(user),
            "notion": {
                "enabled": bool(notion_cfg.get("enabled", bool(masked_secrets["notion_api_key"]["configured"]))),
                "workspace_name": str(notion_cfg.get("workspace_name") or ""),
                "default_parent_page_id": str(notion_cfg.get("default_parent_page_id") or ""),
                "default_parent_page_url": str(notion_cfg.get("default_parent_page_url") or ""),
                "api_key_configured": masked_secrets["notion_api_key"]["configured"],
                "api_key_masked": masked_secrets["notion_api_key"]["masked"],
                "pages": cls._normalize_notion_pages(notion_cfg.get("pages")),
                "last_tested_at": notion_cfg.get("last_tested_at"),
                "last_test_status": notion_cfg.get("last_test_status"),
            },
            "other": {
                "google_drive_folder_id": str(other_cfg.get("google_drive_folder_id") or ""),
                "google_drive_folder_url": str(other_cfg.get("google_drive_folder_url") or ""),
                "telegram_chat_id": str(other_cfg.get("telegram_chat_id") or ""),
                "webhook_url": str(other_cfg.get("webhook_url") or ""),
                "notes": str(other_cfg.get("notes") or ""),
            },
            "secrets": masked_secrets,
            "updated_at": store.get("updated_at"),
        }

    @classmethod
    def update_config(cls, user, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Updates ONLY the authenticated user's own staff_integrations config.
        Existing encrypted secrets are preserved unless explicitly replaced or cleared.
        """
        store = cls._get_raw_store(user)
        secrets_map = dict(store.get("secrets") or {}) if isinstance(store.get("secrets"), dict) else {}
        notion_cfg = dict(store.get("notion") or {}) if isinstance(store.get("notion"), dict) else {}
        other_cfg = dict(store.get("other") or {}) if isinstance(store.get("other"), dict) else {}

        # 1. Update secrets safely (replace only on non-empty, non-masked values; support explicit clear)
        clear_keys = set(payload.get("clear_secrets") or [])
        incoming_secrets = payload.get("secrets") if isinstance(payload.get("secrets"), dict) else {}
        # Also allow top-level notion.api_key convenience
        notion_in = payload.get("notion") if isinstance(payload.get("notion"), dict) else {}
        if "api_key" in notion_in and notion_in.get("api_key") is not None:
            incoming_secrets = dict(incoming_secrets)
            incoming_secrets["notion_api_key"] = notion_in.get("api_key")

        for field in SECRET_FIELDS:
            if field in clear_keys:
                secrets_map.pop(field, None)
                continue
            val = incoming_secrets.get(field)
            if isinstance(val, str):
                trimmed = val.strip()
                if trimmed and "••••" not in trimmed:
                    secrets_map[field] = encrypt_secret(trimmed)

        # 2. Update structured Notion workspace & pages
        if notion_in:
            if "enabled" in notion_in:
                notion_cfg["enabled"] = bool(notion_in.get("enabled"))
            if "workspace_name" in notion_in:
                notion_cfg["workspace_name"] = str(notion_in.get("workspace_name") or "").strip()[:150]
            if "default_parent_page_url" in notion_in:
                parent_url = str(notion_in.get("default_parent_page_url") or "").strip()[:500]
                notion_cfg["default_parent_page_url"] = parent_url
                if parent_url and not notion_in.get("default_parent_page_id"):
                    notion_cfg["default_parent_page_id"] = extract_notion_id(parent_url)
            if "default_parent_page_id" in notion_in:
                raw_pid = str(notion_in.get("default_parent_page_id") or "").strip()
                notion_cfg["default_parent_page_id"] = extract_notion_id(raw_pid) if raw_pid else ""
            if "pages" in notion_in and isinstance(notion_in.get("pages"), list):
                notion_cfg["pages"] = cls._normalize_notion_pages(notion_in.get("pages"))

        # 3. Update other integrations
        other_in = payload.get("other") if isinstance(payload.get("other"), dict) else {}
        if other_in:
            for key, max_len in (
                ("google_drive_folder_id", 200),
                ("google_drive_folder_url", 500),
                ("telegram_chat_id", 100),
                ("webhook_url", 500),
                ("notes", 2000),
            ):
                if key in other_in:
                    other_cfg[key] = str(other_in.get(key) or "").strip()[:max_len]

        now_iso = datetime.now(timezone.utc).isoformat()
        store["secrets"] = secrets_map
        store["notion"] = notion_cfg
        store["other"] = other_cfg
        store["updated_at"] = now_iso

        prof = dict(user.profile) if isinstance(getattr(user, "profile", None), dict) else {}
        prof[cls.PROFILE_KEY] = store
        user.profile = prof
        user.save(update_fields=["profile"])

        logger.info(f"[Integrations] Updated per-account config for '{user.username}' (role={user.role})")
        return cls.get_public_config(user)

    @classmethod
    def _extract_notion_title(cls, obj: Dict[str, Any]) -> str:
        # Database title
        if obj.get("object") == "database":
            title_arr = obj.get("title") or []
            if isinstance(title_arr, list):
                txt = "".join(t.get("plain_text", "") for t in title_arr if isinstance(t, dict)).strip()
                if txt:
                    return txt
        # Page title inside properties
        props = obj.get("properties") if isinstance(obj.get("properties"), dict) else {}
        for prop_val in props.values():
            if isinstance(prop_val, dict) and prop_val.get("type") == "title":
                title_arr = prop_val.get("title") or []
                txt = "".join(t.get("plain_text", "") for t in title_arr if isinstance(t, dict)).strip()
                if txt:
                    return txt
        return "Untitled Notion Item"

    @classmethod
    def test_notion_connection(cls, user, override_token: Optional[str] = None) -> Dict[str, Any]:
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
                bot_info = me_data.get("bot") if isinstance(me_data.get("bot"), dict) else {}
                workspace_name = bot_info.get("workspace_name") or me_data.get("name") or "Notion Workspace"

                discovered: List[Dict[str, Any]] = []
                search_res = client.post(
                    f"{NOTION_BASE_URL}/search",
                    headers=headers,
                    json={"page_size": 25, "sort": {"direction": "descending", "timestamp": "last_edited_time"}},
                )
                if search_res.status_code == 200:
                    for item in (search_res.json().get("results") or []):
                        if not isinstance(item, dict):
                            continue
                        obj_type = item.get("object")
                        if obj_type not in ("page", "database"):
                            continue
                        discovered.append(
                            {
                                "page_id": item.get("id", ""),
                                "title": cls._extract_notion_title(item),
                                "url": item.get("url", ""),
                                "resource_type": obj_type,
                                "last_edited_time": item.get("last_edited_time"),
                            }
                        )

            # Persist test status on user's own config
            try:
                store = cls._get_raw_store(user)
                notion_cfg = dict(store.get("notion") or {}) if isinstance(store.get("notion"), dict) else {}
                notion_cfg["last_tested_at"] = now_iso
                notion_cfg["last_test_status"] = "connected"
                if not notion_cfg.get("workspace_name") and workspace_name:
                    notion_cfg["workspace_name"] = workspace_name
                store["notion"] = notion_cfg
                prof = dict(user.profile) if isinstance(getattr(user, "profile", None), dict) else {}
                prof[cls.PROFILE_KEY] = store
                user.profile = prof
                user.save(update_fields=["profile"])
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
            logger.warning(f"[Integrations] Notion test error for '{user.username}': {e}")
            return {
                "ok": False,
                "error": f"Connection error: {e}",
                "discovered_pages": [],
            }
