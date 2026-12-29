import logging
import os
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from asgiref.sync import sync_to_async
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q
from groq import AsyncGroq
from shared.exceptions import DomainHttpError as HttpError

from apps.activities.models import ActivitySubmission
from apps.users.services import StreakService, XPService
from shared.ai_keys import get_groq_keys
from shared.prompt_manager import PromptManager
from shared.text_utils import is_cefr_allowed_for_user
from .audio import AudioService
from ..models import CEFRSimulation, Conversation, Message, SimulationScenario
from .prompts import strip_repeated_greeting

User = get_user_model()
logger = logging.getLogger(__name__)


def _get_time_greeting_context(user=None) -> dict:
    tz_str = "America/Sao_Paulo"
    if user and hasattr(user, "profile") and isinstance(user.profile, dict):
        tz_str = user.profile.get("timezone") or tz_str
    try:
        tz = ZoneInfo(tz_str)
    except Exception:
        tz = ZoneInfo("America/Sao_Paulo")

    now = datetime.now(tz)
    hour = now.hour
    if 5 <= hour < 12:
        period = "morning"
    elif 12 <= hour < 18:
        period = "afternoon"
    else:
        period = "evening"

    greeting = f"Good {period}"
    instruction = (
        f"CURRENT LOCAL TIME IN BRASÍLIA / BRAZIL: {now.strftime('%I:%M %p')} ({period}). "
        f"If you use a time-based greeting, you MUST say '{greeting}' (NEVER say 'Good morning' in the afternoon or evening!)."
    )
    return {
        "now": now,
        "hour": hour,
        "period": period,
        "greeting": greeting,
        "instruction": instruction,
    }


def _fix_time_greeting(text: str, period: str) -> str:
    if not text:
        return text
    target = f"Good {period}"
    if period in ("afternoon", "evening"):
        text = re.sub(r"\bGood morning\b", target, text, flags=re.IGNORECASE)
    if period in ("morning", "evening"):
        text = re.sub(r"\bGood afternoon\b", target, text, flags=re.IGNORECASE)
    if period in ("morning", "afternoon"):
        text = re.sub(r"\bGood evening\b", target, text, flags=re.IGNORECASE)
    return text


def _clean_complete_reply(text: str) -> str:
    """
    Garante que a resposta da IA nunca termine cortada no meio de uma frase.
    Se a última frase não tiver pontuação final (. ! ?), corta no último ponto válido.
    """
    t = text.strip()
    if not t:
        return t
    if t[-1] in (".", "!", "?", '"', "”", "’"):
        return t
    last_punct = max(t.rfind("."), t.rfind("!"), t.rfind("?"))
    if last_punct != -1 and last_punct > len(t) * 0.4:
        return t[: last_punct + 1].strip()
    return t


def _get_level_prompt_rules(level: Optional[str]) -> str:
    lvl = (level or "A2").strip().upper()
    section_name = f"Level Rules {lvl}"
    rules = PromptManager.get_prompt("chat_simulation", section=section_name)
    if not rules and lvl in ("C1", "C2"):
        rules = PromptManager.get_prompt("chat_simulation", section="Level Rules C1")
    return (
        rules
        or f"STUDENT CEFR LEVEL: {lvl}\n- Speak in clear, natural, level-appropriate English."
    )


def _get_scenario_details(scenario_id: str) -> Optional[dict]:
    if scenario_id.startswith("cefr_sim_"):
        clean_id = scenario_id.replace("cefr_sim_", "")
        cs = CEFRSimulation.objects.filter(id=clean_id).first()
        if not cs:
            return None
        roles = cs.roles if isinstance(cs.roles, dict) else {}
        student_role = roles.get("student", "Student")
        teacher_role = roles.get("ai", "Teacher")
        from shared.activity_targeting import get_targets

        return {
            "id": scenario_id,
            "name": cs.topic,
            "name_en": cs.topic,
            "description": cs.scenario,
            "difficulty": cs.level,
            "levels": [cs.level],
            "target_students": get_targets("cefr_simulation", scenario_id),
            "system_prompt": f"You are {teacher_role}. The user is {student_role}. Goal: {cs.goal}. Scenario: {cs.scenario}",
            "emoji": "🎭",
            "initial_message": f"Hello! Let's start our scenario: '{cs.topic}'.",
            "objectives": [
                f"Achieve goal: {cs.goal}",
                f"Practice {cs.topic} in English",
            ],
        }

    s = SimulationScenario.objects.filter(id=scenario_id).first()
    if not s:
        return None
    from shared.activity_targeting import get_targets

    return {
        "id": str(s.id),
        "name": s.name,
        "name_en": s.name_en or s.name,
        "description": s.description,
        "difficulty": s.difficulty,
        "levels": s.levels or [],
        "target_students": get_targets("simulation", str(s.id)),
        "system_prompt": s.system_prompt,
        "emoji": s.emoji or "🎭",
        "initial_message": s.initial_message
        or s.greeting
        or f"Hello! Let's practice: {s.name}.",
        "objectives": [f"Complete conversational practice for {s.name}"],
    }


class SimulationService:
    """Regras de negócio de simulações conversacionais (livres e CEFR)."""

    @staticmethod
    def list_scenarios_sync(
        user=None, level: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        from shared.cache import (
            get_cache_version,
            make_cache_segment,
            sync_cache_get,
            sync_cache_set,
        )

        requested_level = (level or "ALL").strip().upper()
        ver = get_cache_version("public_simulations_ver")
        cache_key = f"public_simulations_v{ver}_raw_all"
        all_scenarios = sync_cache_get(cache_key)
        if not isinstance(all_scenarios, list):
            from shared.activity_targeting import get_targets_map

            sim_targets = get_targets_map("simulation")
            cefr_sim_targets = get_targets_map("cefr_simulation")
            all_scenarios = []

            # 1. SimulationScenarios
            qs_scenarios = SimulationScenario.objects.filter(is_active=True)
            for s in qs_scenarios:
                s_lvls = s.levels or (
                    [s.difficulty]
                    if s.difficulty and s.difficulty.lower() != "all"
                    else ["all"]
                )
                all_scenarios.append(
                    {
                        "id": str(s.id),
                        "name": s.name,
                        "name_en": s.name_en or s.name,
                        "description": s.description,
                        "difficulty": s.difficulty or "all",
                        "levels": s_lvls,
                        "target_students": sim_targets.get(str(s.id), []),
                        "system_prompt": s.system_prompt,
                        "emoji": s.emoji or "🎭",
                        "initial_message": s.initial_message
                        or s.greeting
                        or "Hello! Let's begin.",
                    }
                )

            # 2. CEFRSimulations
            qs_cefr = CEFRSimulation.objects.filter(is_published=True)
            for cs in qs_cefr:
                cs_lvl = (cs.level or "A1").strip().upper()
                roles = cs.roles if isinstance(cs.roles, dict) else {}
                cefr_id = f"cefr_sim_{cs.id}"
                all_scenarios.append(
                    {
                        "id": cefr_id,
                        "name": cs.topic,
                        "name_en": cs.topic,
                        "description": cs.scenario,
                        "difficulty": cs_lvl,
                        "levels": [cs_lvl],
                        "target_students": cefr_sim_targets.get(cefr_id, []),
                        "system_prompt": f"Goal: {cs.goal}. Student role: {roles.get('student', 'Student')}. Teacher role: {roles.get('ai', 'Teacher')}.",
                        "emoji": "🎭",
                        "initial_message": f"Hello! We are starting the scenario: '{cs.topic}'.",
                    }
                )

            sync_cache_set(cache_key, all_scenarios, ttl=300)

        from shared.activity_targeting import is_activity_visible_to_user

        filtered: List[Dict[str, Any]] = []
        for sc in all_scenarios:
            sc_lvls = [str(l).strip().upper() for l in (sc.get("levels") or []) if l]
            sc_diff = str(sc.get("difficulty") or "ALL").strip().upper()
            if not is_cefr_allowed_for_user(user, sc_diff, sc_lvls):
                continue
            if not is_activity_visible_to_user(user, sc.get("target_students")):
                continue
            if requested_level not in ("ALL", "ANY", ""):
                if (
                    "ALL" not in sc_lvls
                    and sc_diff != "ALL"
                    and requested_level not in sc_lvls
                    and sc_diff != requested_level
                ):
                    continue
            filtered.append(sc)
        return filtered

    @staticmethod
    async def list_scenarios(
        user=None, level: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        return await sync_to_async(SimulationService.list_scenarios_sync)(user, level)

    @staticmethod
    async def get_scenario(scenario_id: str, user=None) -> dict:
        from shared.activity_targeting import is_activity_visible_to_user

        sc = await sync_to_async(_get_scenario_details)(scenario_id)
        if not sc:
            raise HttpError(404, "Cenário não encontrado.")
        if not is_cefr_allowed_for_user(user, sc.get("difficulty"), sc.get("levels")):
            raise HttpError(
                403, "Esta simulação pertence a um nível acima do seu nível atual."
            )
        if not is_activity_visible_to_user(user, sc.get("target_students")):
            raise HttpError(
                403, "Esta simulação personalizada é exclusiva para outro(s) aluno(s)."
            )
        return sc

    @staticmethod
    async def start_simulation(
        user,
        scenario_id: str,
        accent: Optional[str] = "en-US",
        level: Optional[str] = None,
    ) -> dict:
        from shared.activity_targeting import is_activity_visible_to_user

        username = user.username if user else "aluno"
        accent = accent or "en-US"

        sc = await sync_to_async(_get_scenario_details)(scenario_id)
        if not sc:
            raise HttpError(404, "Cenário não encontrado.")
        if not is_cefr_allowed_for_user(user, sc.get("difficulty"), sc.get("levels")):
            raise HttpError(
                403, "Esta simulação pertence a um nível acima do seu nível atual."
            )
        if not is_activity_visible_to_user(user, sc.get("target_students")):
            raise HttpError(
                403, "Esta simulação personalizada é exclusiva para outro(s) aluno(s)."
            )

        user_level = getattr(user, "level", None) if user else None
        student_level = level or user_level or sc.get("difficulty") or "A2"
        level_rules = _get_level_prompt_rules(student_level)

        conv_id = f"sim_{uuid.uuid4().hex[:10]}"
        sys_prompt = (
            sc.get("system_prompt")
            or f"You are simulating the scenario: {sc.get('name')}."
        )
        time_ctx = _get_time_greeting_context(user)
        period = time_ctx["period"]
        time_instruction = time_ctx["instruction"]

        initial_text = (
            sc.get("initial_message")
            or f"Hello! Welcome to our session. Let's practice {sc.get('name')}."
        )
        initial_text = _fix_time_greeting(initial_text, period)

        groq_model = getattr(
            settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        )
        keys = get_groq_keys()
        for key in keys:
            try:
                greeting_prompt = PromptManager.get_prompt(
                    "chat_simulation",
                    section="Simulation Initial Greeting",
                    sys_prompt=sys_prompt,
                    level_rules=level_rules,
                    time_instruction=time_instruction,
                    greeting=time_ctx["greeting"],
                )
                async with AsyncGroq(api_key=key) as client:
                    res = await client.chat.completions.create(
                        model=groq_model,
                        messages=[
                            {
                                "role": "system",
                                "content": greeting_prompt,
                            },
                            {
                                "role": "user",
                                "content": "Hello! I am ready to start the scenario.",
                            },
                        ],
                        max_tokens=400,
                        temperature=0.6,
                    )
                generated_text = res.choices[0].message.content.strip()
                generated_text = _clean_complete_reply(generated_text)
                generated_text = _fix_time_greeting(generated_text, period)
                if generated_text:
                    initial_text = generated_text
                    break
            except Exception as e:
                logger.warning(
                    f"[Simulation Start] Groq error with key {key[:10]}: {e}"
                )

        audio_b64 = await AudioService.text_to_speech_async(initial_text, accent=accent)

        def _save_db():
            try:
                sim_uuid = None
                try:
                    sim_uuid = uuid.UUID(str(scenario_id).replace("cefr_sim_", ""))
                except Exception:
                    sim_uuid = None
                Conversation.objects.create(
                    id=conv_id,
                    username=username,
                    title=f"Simulation: {sc.get('name')}",
                    is_simulation=True,
                    simulation_id=sim_uuid,
                )
                Message.objects.create(
                    session_id=conv_id,
                    username=username,
                    role="assistant",
                    content=initial_text,
                    audio_b64=audio_b64,
                )
            except Exception as e:
                logger.warning(f"[Simulation Start] DB logging error: {e}")

        await sync_to_async(_save_db)()

        return {
            "id": conv_id,
            "conversation_id": conv_id,
            "scenario_id": scenario_id,
            "objectives": sc.get("objectives", []),
            "completed_objectives": [],
            "initial_message": {
                "role": "assistant",
                "content": initial_text,
                "audio": audio_b64,
                "audio_b64": audio_b64,
            },
        }

    @staticmethod
    async def transcribe_audio(audio: str, prompt: Optional[str] = "") -> dict:
        text = await AudioService.transcribe_audio_async(
            audio, prompt=prompt or "Simulation conversation"
        )
        return {"text": text, "transcription": text}

    @staticmethod
    async def send_message(
        user,
        content: str,
        scenario_id: str = "",
        conversation_id: str = "",
        accent: Optional[str] = "en-US",
        level: Optional[str] = None,
        audio: Optional[str] = None,
    ) -> dict:
        username = user.username if user else "aluno"
        conv_id = conversation_id or f"sim_{uuid.uuid4().hex[:8]}"
        accent = accent or "en-US"

        sc = (
            await sync_to_async(_get_scenario_details)(scenario_id)
            if scenario_id
            else {}
        )
        user_level = getattr(user, "level", None) if user else None
        student_level = (
            level or user_level or (sc.get("difficulty") if sc else None) or "A2"
        )
        level_rules = _get_level_prompt_rules(student_level)

        sys_prompt = (
            (sc.get("system_prompt") if sc else None)
            or "You are Teacher Tati conducting a real-world conversational English simulation. Respond entirely in English."
        )

        def _save_user_msg_and_get_history():
            conv = (
                Conversation.objects.filter(id=conv_id).only("id", "username").first()
            )
            if (
                conv
                and conv.username != username
                and not getattr(user, "is_teacher", False)
            ):
                raise HttpError(403, "Acesso não autorizado a esta simulação.")

            try:
                Message.objects.create(
                    session_id=conv_id,
                    username=username,
                    role="user",
                    content=content,
                    audio_b64=audio if audio else None,
                )
            except Exception:
                pass

            history_msgs = (
                Message.objects.filter(session_id=conv_id)
                .only("id", "role", "content", "created_at")
                .order_by("-created_at")[:8]
            )
            return list(reversed(history_msgs))

        history = await sync_to_async(_save_user_msg_and_get_history)()

        time_ctx = _get_time_greeting_context(user)
        period = time_ctx["period"]
        has_prior_turns = (
            any(getattr(m, "role", "") == "assistant" for m in history)
            or len(history) > 1
        )
        if has_prior_turns:
            time_instruction = (
                "ONGOING CONVERSATION: You have ALREADY greeted the student earlier in this roleplay. "
                "Do NOT repeat 'Good morning', 'Good afternoon', 'Good evening', 'Hello', or 'Hi' again. "
                "Continue the scene directly and naturally."
            )
        else:
            time_instruction = time_ctx["instruction"]

        turn_prompt = PromptManager.get_prompt(
            "chat_simulation",
            section="Simulation Turn Prompt",
            sys_prompt=sys_prompt,
            level_rules=level_rules,
            time_instruction=time_instruction,
        )
        if not turn_prompt:
            turn_prompt = (
                f"{sys_prompt}\n\n{level_rules}\n\n{time_instruction}\n\n"
                "Respond entirely in natural English, stay strictly in character, and end with one question."
            )

        messages_payload = [{"role": "system", "content": turn_prompt}]
        for m in history:
            messages_payload.append({"role": m.role, "content": m.content})

        reply_text = "That's interesting! Let's continue our conversation."
        groq_model = getattr(
            settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        )
        keys = get_groq_keys()
        for key in keys:
            try:
                async with AsyncGroq(api_key=key) as client:
                    res = await client.chat.completions.create(
                        model=groq_model,
                        messages=messages_payload,
                        max_tokens=400,
                        temperature=0.6,
                    )
                reply_text = res.choices[0].message.content.strip()
                reply_text = _clean_complete_reply(reply_text)
                reply_text = _fix_time_greeting(reply_text, period)
                try:
                    reply_text = strip_repeated_greeting(
                        reply_text, has_prior_turns=has_prior_turns, user_text=content
                    )
                except Exception:
                    pass
                if reply_text:
                    break
            except Exception as e:
                logger.error(
                    f"[Simulation Message] Groq error with key {key[:10]}: {e}"
                )

        audio_b64 = await AudioService.text_to_speech_async(reply_text, accent=accent)

        def _save_assistant_msg_and_award_xp():
            try:
                Message.objects.create(
                    session_id=conv_id,
                    username=username,
                    role="assistant",
                    content=reply_text,
                    audio_b64=audio_b64,
                )
            except Exception:
                pass

            if user and isinstance(user, User):
                StreakService.record_activity(user)

        await sync_to_async(_save_assistant_msg_and_award_xp)()

        return {
            "reply": reply_text,
            "content": reply_text,
            "audio": audio_b64,
            "audio_b64": audio_b64,
            "completed_objectives": [],
        }

    @staticmethod
    def _record_simulation_submission(
        user,
        scenario_id: str,
        score: int,
        xp_reason: str,
        include_activity_id_in_check: bool = False,
    ) -> str:
        username = user.username if user else "aluno"
        id_filter = Q(metadata__scenario_id=scenario_id) | Q(
            metadata__simulation_id=scenario_id
        )
        if include_activity_id_in_check:
            id_filter = id_filter | Q(metadata__activity_id=scenario_id)

        already_completed = ActivitySubmission.objects.filter(
            Q(username=username)
            & Q(activity_type="simulation")
            & id_filter
            & Q(status="completed")
        ).exists()

        if user and isinstance(user, User):
            if not already_completed:
                XPService.award_xp(user, 25, xp_reason)
            StreakService.record_activity(user)

        sc = _get_scenario_details(scenario_id) if scenario_id else None
        sim_title = (sc.get("name") if sc else None) or "Interactive Simulation"

        sub = ActivitySubmission.objects.create(
            username=username,
            activity_type="simulation",
            score=score,
            status="completed",
            metadata={
                "scenario_id": scenario_id,
                "simulation_id": scenario_id,
                "activity_id": scenario_id,
                "title": sim_title,
                "category": "simulations",
                "status": "completed",
                "score": score,
            },
        )
        return str(sub.id)

    @staticmethod
    async def evaluate_simulation(user, scenario_id: Optional[str] = "") -> dict:
        sid = scenario_id or "general_simulation"
        sub_id = await sync_to_async(SimulationService._record_simulation_submission)(
            user,
            sid,
            95,
            f"Avaliação de Simulação ({sid})",
            False,
        )
        return {
            "success": True,
            "score": 95,
            "feedback": "Great job communicating effectively throughout the scenario!",
            "id": sub_id,
        }

    @staticmethod
    def get_progress_sync(user) -> List[str]:
        username = user.username if user else "aluno"
        completed = set()
        subs = ActivitySubmission.objects.filter(
            username=username, activity_type="simulation"
        )
        for s in subs:
            meta = s.metadata if isinstance(s.metadata, dict) else {}
            sid = (
                meta.get("scenario_id")
                or meta.get("simulation_id")
                or meta.get("item_id")
                or meta.get("activity_id")
            )
            if sid:
                completed.add(str(sid))
            if s.module_id:
                completed.add(str(s.module_id))
        return list(completed)

    @staticmethod
    async def get_progress(user) -> dict:
        completed = await sync_to_async(SimulationService.get_progress_sync)(user)
        return {"completed": completed}

    @staticmethod
    async def mark_complete(user, scenario_id: str, score: int = 100) -> dict:
        sub_id = await sync_to_async(SimulationService._record_simulation_submission)(
            user,
            scenario_id,
            int(score),
            f"Conclusão de Simulação ({scenario_id})",
            True,
        )
        return {
            "success": True,
            "status": "completed",
            "scenario_id": scenario_id,
            "id": sub_id,
            "xp_earned": 25,
        }
