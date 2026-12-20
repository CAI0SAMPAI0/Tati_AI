import json
import os
from typing import Any, Dict, List, Optional
from ninja import File, Form, UploadedFile
from ninja.errors import HttpError

from apps.authentication.models import User
from apps.authentication.security import auth_required
from ..permissions import (
    HttpRequest,
    require_programmer_user,
    require_staff_user,
    require_strict_programador_user,
)
from ..schemas import *  # noqa: F401,F403
from ..services import DashboardService
from .routers import dashboard_router


@dashboard_router.get("/config/integrations", auth=auth_required)
def get_config_integrations(request: HttpRequest):
    """
    Returns the authenticated staff user's own isolated Notion + Hermes Agent config
    (Tatiana's workspace vs Programmer's sandbox — strictly per-account, cached in Redis).
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return StaffIntegrationsService.get_public_config(staff)


@dashboard_router.put("/config/integrations", auth=auth_required)
def update_config_integrations(request: HttpRequest, payload: IntegrationsUpdateInput):
    """
    Updates ONLY the authenticated staff user's own Notion pages/keys and
    Hermes Agent model/provider/channel configuration and notifies open tabs via WebSocket.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    res = StaffIntegrationsService.update_config(staff, payload.dict(exclude_unset=True))
    try:
        from apps.notifications.realtime.websocket import notify_user

        notify_user(
            staff.username,
            "dashboard_updated",
            {"section": "config", "action": "integrations_updated"},
        )
    except Exception:
        pass
    return res


@dashboard_router.post("/config/integrations/notion/test", auth=auth_required)
def test_config_notion(request: HttpRequest, payload: Optional[NotionTestInput] = None):
    """
    Tests the authenticated staff user's Notion API token live and returns
    accessible Notion pages/databases (with hierarchy & automatic subpage counts) for selection.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    override_token = payload.api_key if payload else None
    return StaffIntegrationsService.test_notion_connection(staff, override_token=override_token)


@dashboard_router.post("/config/integrations/heygen/test", auth=auth_required)
def test_config_heygen(request: HttpRequest, payload: Optional[HeyGenTestInput] = None):
    """
    Valida a API Key do HeyGen salva (ou enviada no corpo) sem gastar créditos de vídeo.
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    override_key = payload.api_key if payload else None
    return StaffIntegrationsService.test_heygen_connection(staff, override_api_key=override_key)


@dashboard_router.get("/config/integrations/notion/pages", auth=auth_required)
def list_config_notion_pages(request: HttpRequest, refresh: bool = False):
    """
    Automatically fetches Notion pages/databases accessible with the user's saved Notion API key
    so Teacher Tatiana (or Programmer) can pick which pages Hermes can use (subpages automatic).
    """
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return StaffIntegrationsService.list_notion_pages(staff, refresh=bool(refresh))


@dashboard_router.get("/config/setup-video", auth=auth_required)
def get_config_setup_video(request: HttpRequest):
    """Returns the shared setup tutorial video pinned at the top of Config."""
    require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return {"ok": True, "setup_video": StaffIntegrationsService.get_setup_tutorial_video()}


@dashboard_router.put("/config/setup-video", auth=auth_required)
def update_config_setup_video(request: HttpRequest, payload: SetupVideoUpdateInput):
    """Sets or updates the shared Config tutorial video URL/embed (Programmer/Admin only)."""
    prog = require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    try:
        saved = StaffIntegrationsService.save_setup_tutorial_video(
            prog,
            video_url=payload.video_url,
            title=payload.title or "",
            description=payload.description or "",
            enabled=True if payload.enabled is None else bool(payload.enabled),
            source_type="link",
        )
    except ValueError as e:
        raise HttpError(400, str(e))
    try:
        from apps.notifications.realtime.websocket import notify_teacher

        notify_teacher("dashboard_updated", {"section": "config", "action": "setup_video_updated"})
    except Exception:
        pass
    return {"ok": True, "setup_video": saved}


@dashboard_router.get("/config/setup-video/upload-signature", auth=auth_required)
def get_config_setup_video_upload_signature(request: HttpRequest):
    """Returns signed Cloudinary direct-upload parameters for fast, zero-VPS-RAM tutorial video uploads (Programmer only)."""
    require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return StaffIntegrationsService.get_setup_video_upload_signature()


@dashboard_router.post("/config/setup-video/upload", auth=auth_required)
def upload_config_setup_video(
    request: HttpRequest,
    file: UploadedFile = File(...),
    title: str = Form(""),
    description: str = Form(""),
):
    """Streams a recorded setup tutorial video (.mp4/.webm/.mov) to disk and offloads CDN sync to Celery (Programmer only)."""
    prog = require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    try:
        saved = StaffIntegrationsService.upload_setup_tutorial_video_streaming(
            prog,
            uploaded_file=file,
            title=title or "",
            description=description or "",
        )
    except ValueError as e:
        raise HttpError(400, str(e))
    try:
        from apps.notifications.realtime.websocket import notify_teacher

        notify_teacher("dashboard_updated", {"section": "config", "action": "setup_video_updated"})
    except Exception:
        pass
    return {"ok": True, "setup_video": saved}


@dashboard_router.delete("/config/setup-video", auth=auth_required)
def delete_config_setup_video(request: HttpRequest):
    """Removes the shared Config setup tutorial video (Programmer/Admin only)."""
    prog = require_programmer_user(request)
    from shared.integrations_service import StaffIntegrationsService

    res = StaffIntegrationsService.delete_setup_tutorial_video(prog)
    try:
        from apps.notifications.realtime.websocket import notify_teacher

        notify_teacher("dashboard_updated", {"section": "config", "action": "setup_video_updated"})
    except Exception:
        pass
    return res


@dashboard_router.get("/config/prompts", auth=auth_required)
def list_config_prompts(request: HttpRequest):
    """
    Lists all editable AI prompt Markdown files from backend/ai/prompts/
    along with their protected {variables} metadata (cached in Redis).
    """
    require_staff_user(request)
    from shared.cache import sync_cache_get, sync_cache_set
    from shared.prompt_manager import PromptManager

    cached = sync_cache_get("dashboard_config_prompts_v1")
    if isinstance(cached, dict):
        return cached

    prompts = PromptManager.list_prompts()
    res = {
        "prompts_dir": PromptManager._get_prompts_dir(),
        "count": len(prompts),
        "prompts": prompts,
    }
    sync_cache_set("dashboard_config_prompts_v1", res, ttl=600)
    return res


@dashboard_router.put("/config/prompts/{prompt_name}", auth=auth_required)
def update_config_prompt(request: HttpRequest, prompt_name: str, payload: PromptUpdateInput):
    """
    Validates protected {variables} and saves changes to backend/ai/prompts/<name>.md
    (plus shared MEDIA_ROOT/ai_prompts/<name>.md for multi-replica sync).
    """
    staff = require_staff_user(request)
    from shared.cache import invalidate_prompts_cache
    from shared.prompt_manager import PromptManager

    try:
        updated = PromptManager.save_prompt(
            prompt_name=prompt_name,
            new_content=payload.content,
            updated_by=staff.username,
        )
        invalidate_prompts_cache()
        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "prompts", "action": "updated", "name": prompt_name},
            )
        except Exception:
            pass
        return {"success": True, "prompt": updated}
    except FileNotFoundError as e:
        raise HttpError(404, str(e))
    except ValueError as e:
        raise HttpError(400, str(e))
    except RuntimeError as e:
        raise HttpError(500, str(e))


@dashboard_router.post("/config/prompts/{prompt_name}/reset", auth=auth_required)
def reset_config_prompt(request: HttpRequest, prompt_name: str):
    """
    Restores a prompt Markdown file back to its original default content.
    """
    staff = require_staff_user(request)
    from shared.cache import invalidate_prompts_cache
    from shared.prompt_manager import PromptManager

    try:
        restored = PromptManager.reset_prompt(prompt_name=prompt_name, updated_by=staff.username)
        invalidate_prompts_cache()
        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "prompts", "action": "reset", "name": prompt_name},
            )
        except Exception:
            pass
        return {"success": True, "prompt": restored}
    except FileNotFoundError as e:
        raise HttpError(404, str(e))
    except ValueError as e:
        raise HttpError(400, str(e))


@dashboard_router.post("/config/integrations/calendar/test", auth=auth_required)
def test_config_google_calendar(request: HttpRequest, payload: Optional[CalendarTestInput] = None):
    """Tests the staff user's private Google Calendar iCal (.ics) link and returns upcoming classes."""
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    override_url = payload.ical_url if payload else None
    days_ahead = int(payload.days_ahead or 7) if payload else 7
    return StaffIntegrationsService.test_google_calendar_connection(
        staff,
        override_url=override_url,
        days_ahead=days_ahead,
    )


@dashboard_router.get("/config/integrations/calendar/upcoming", auth=auth_required)
def list_config_google_calendar_upcoming(request: HttpRequest, days_ahead: int = 7):
    """Returns upcoming scheduled classes from the connected Google Calendar with matched students."""
    staff = require_staff_user(request)
    from shared.integrations_service import StaffIntegrationsService

    return StaffIntegrationsService.get_upcoming_calendar_classes(staff, days_ahead=days_ahead)


@dashboard_router.get("/config/integrations/manual", auth=auth_required)
def get_config_connections_manual(request: HttpRequest):
    """Returns the step-by-step connection manual for Teacher Tatiana."""
    require_staff_user(request)
    from shared.agent_phase2_service import build_connections_manual

    return {"ok": True, "sections": build_connections_manual()}

