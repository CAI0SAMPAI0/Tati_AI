import uuid
import logging
from typing import Optional, List, Dict, Any
from django.http import HttpRequest
from django.contrib.auth import get_user_model
from ninja import Router
from ninja.errors import HttpError
from pydantic import BaseModel
from groq import AsyncGroq
from asgiref.sync import sync_to_async
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from apps.authentication.security import auth_optional
from apps.chat.models import SimulationScenario, CEFRSimulation, Conversation, Message
from apps.activities.models import ActivitySubmission
from apps.users.services import XPService, StreakService
from .audio_service import AudioService, get_groq_keys
from django.conf import settings
from shared.prompt_manager import PromptManager

User = get_user_model()
logger = logging.getLogger(__name__)

simulation_router = Router(tags=["Simulations & Scenarios"])


# SCHEMAS


class SimStartInput(BaseModel):
    scenario_id: str
    accent: Optional[str] = "en-US"
    level: Optional[str] = None


class SimTranscribeInput(BaseModel):
    audio: str
    prompt: Optional[str] = ""


class SimMessageInput(BaseModel):
    content: str
    scenario: Optional[str] = ""
    scenario_id: Optional[str] = ""
    conversation_id: Optional[str] = ""
    accent: Optional[str] = "en-US"
    level: Optional[str] = None
    audio: Optional[str] = None


class SimEvaluateInput(BaseModel):
    messages: Optional[List[Dict[str, Any]]] = []
    scenario_id: Optional[str] = ""


# HELPERS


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
    if t[-1] in ('.', '!', '?', '"', '”', '’'):
        return t
    last_punct = max(t.rfind('.'), t.rfind('!'), t.rfind('?'))
    if last_punct != -1 and last_punct > len(t) * 0.4:
        return t[:last_punct + 1].strip()
    return t


def _get_level_prompt_rules(level: Optional[str]) -> str:
    lvl = (level or "A2").strip().upper()
    section_name = f"Level Rules {lvl}"
    rules = PromptManager.get_prompt("chat_simulation", section=section_name)
    if not rules and lvl in ("C1", "C2"):
        rules = PromptManager.get_prompt("chat_simulation", section="Level Rules C1")
    return rules or f"STUDENT CEFR LEVEL: {lvl}\n- Speak in clear, natural, level-appropriate English."




def _get_scenario_details(scenario_id: str) -> Optional[dict]:
    if scenario_id.startswith("cefr_sim_"):
        clean_id = scenario_id.replace("cefr_sim_", "")
        cs = CEFRSimulation.objects.filter(id=clean_id).first()
        if not cs:
            return None
        roles = cs.roles if isinstance(cs.roles, dict) else {}
        student_role = roles.get("student", "Student")
        teacher_role = roles.get("ai", "Teacher")
        return {
            "id": scenario_id,
            "name": cs.topic,
            "name_en": cs.topic,
            "description": cs.scenario,
            "difficulty": cs.level,
            "levels": [cs.level],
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
    return {
        "id": str(s.id),
        "name": s.name,
        "name_en": s.name_en or s.name,
        "description": s.description,
        "difficulty": s.difficulty,
        "levels": s.levels or [],
        "system_prompt": s.system_prompt,
        "emoji": s.emoji or "🎭",
        "initial_message": s.initial_message
        or s.greeting
        or f"Hello! Let's practice: {s.name}.",
        "objectives": [f"Complete conversational practice for {s.name}"],
    }


# ENDPOINTS (ASYNC)                                                  


@simulation_router.get("/scenarios", auth=auth_optional)
async def list_scenarios(request: HttpRequest, level: Optional[str] = None):
    """
    Lista todos os cenários de simulação disponíveis (livres e CEFR), opcionalmente filtrados por nível.
    """

    def _fetch():
        from shared.cache import get_cache_version, make_cache_segment, sync_cache_get, sync_cache_set

        user = request.auth if isinstance(request.auth, User) else None
        effective_level = (
            (level or (user.level if user else "A1") or "A1").strip().upper()
        )
        ver = get_cache_version("public_simulations_ver")
        cache_key = f"public_simulations_v{ver}_{make_cache_segment(effective_level, 'all')}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        scenarios = []

        # 1. SimulationScenarios
        qs_scenarios = SimulationScenario.objects.filter(is_active=True)
        for s in qs_scenarios:
            s_lvls = s.levels or (
                [s.difficulty]
                if s.difficulty and s.difficulty.lower() != "all"
                else ["all"]
            )
            s_lvls_upper = [str(l).strip().upper() for l in s_lvls]

            if (
                effective_level == "ALL"
                or "ALL" in s_lvls_upper
                or effective_level in s_lvls_upper
            ):
                scenarios.append(
                    {
                        "id": str(s.id),
                        "name": s.name,
                        "name_en": s.name_en or s.name,
                        "description": s.description,
                        "difficulty": s.difficulty or "all",
                        "levels": s_lvls,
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
            if effective_level == "ALL" or effective_level == cs_lvl:
                roles = cs.roles if isinstance(cs.roles, dict) else {}
                scenarios.append(
                    {
                        "id": f"cefr_sim_{cs.id}",
                        "name": cs.topic,
                        "name_en": cs.topic,
                        "description": cs.scenario,
                        "difficulty": cs_lvl,
                        "levels": [cs_lvl],
                        "system_prompt": f"Goal: {cs.goal}. Student role: {roles.get('student', 'Student')}. Teacher role: {roles.get('ai', 'Teacher')}.",
                        "emoji": "🎭",
                        "initial_message": f"Hello! We are starting the scenario: '{cs.topic}'.",
                    }
                )

        sync_cache_set(cache_key, scenarios, ttl=300)
        return scenarios

    return await sync_to_async(_fetch)()


@simulation_router.get("/scenarios/{scenario_id}", auth=auth_optional)
async def get_scenario(request: HttpRequest, scenario_id: str):
    """
    Retorna detalhes completos de um cenário de simulação específico de forma assíncrona.
    """
    sc = await sync_to_async(_get_scenario_details)(scenario_id)
    if not sc:
        raise HttpError(404, "Cenário não encontrado.")
    return sc


@simulation_router.post("/start", auth=auth_optional)
async def start_simulation(request: HttpRequest, payload: SimStartInput):
    """
    Inicia uma sessão de simulação para o aluno com geração da saudação inicial e áudio via Edge TTS.
    """
    user = request.auth if isinstance(request.auth, User) else None
    username = user.username if user else "aluno"
    scenario_id = payload.scenario_id
    accent = payload.accent or "en-US"

    sc = await sync_to_async(_get_scenario_details)(scenario_id)
    if not sc:
        raise HttpError(404, "Cenário não encontrado.")

    user_level = getattr(user, "level", None) if user else None
    student_level = payload.level or user_level or sc.get("difficulty") or "A2"
    level_rules = _get_level_prompt_rules(student_level)

    conv_id = f"sim_{uuid.uuid4().hex[:10]}"
    sys_prompt = (
        sc.get("system_prompt") or f"You are simulating the scenario: {sc.get('name')}."
    )
    time_ctx = _get_time_greeting_context(user)
    period = time_ctx["period"]
    time_instruction = time_ctx["instruction"]

    initial_text = (
        sc.get("initial_message")
        or f"Hello! Welcome to our session. Let's practice {sc.get('name')}."
    )
    initial_text = _fix_time_greeting(initial_text, period)

    groq_model = getattr(settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"))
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
            logger.warning(f"[Simulation Start] Groq error with key {key[:10]}: {e}")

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


@simulation_router.post("/transcribe", auth=auth_optional)
async def transcribe_simulation_audio(
    request: HttpRequest, payload: SimTranscribeInput
):
    """
    Transcreve áudio do aluno na simulação usando Whisper Large V3 assíncrono.
    """
    text = await AudioService.transcribe_audio_async(
        payload.audio, prompt=payload.prompt or "Simulation conversation"
    )
    return {"text": text, "transcription": text}


@simulation_router.post("/message", auth=auth_optional)
async def send_simulation_message(request: HttpRequest, payload: SimMessageInput):
    """
    Processa a fala do aluno na simulação com Groq assíncrono e síntese de voz Edge TTS.
    """
    user = request.auth if isinstance(request.auth, User) else None
    username = user.username if user else "aluno"
    conv_id = payload.conversation_id or f"sim_{uuid.uuid4().hex[:8]}"
    content = payload.content
    scenario_id = payload.scenario_id or payload.scenario or ""
    accent = payload.accent or "en-US"

    sc = await sync_to_async(_get_scenario_details)(scenario_id) if scenario_id else {}
    user_level = getattr(user, "level", None) if user else None
    student_level = payload.level or user_level or (sc.get("difficulty") if sc else None) or "A2"
    level_rules = _get_level_prompt_rules(student_level)

    sys_prompt = (
        (sc.get("system_prompt") if sc else None)
        or "You are Teacher Tati conducting a real-world conversational English simulation. Respond entirely in English."
    )

    def _save_user_msg_and_get_history():
        try:
            Message.objects.create(
                session_id=conv_id,
                username=username,
                role="user",
                content=content,
                audio_b64=payload.audio if hasattr(payload, "audio") and payload.audio else None,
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
    has_prior_turns = any(getattr(m, "role", "") == "assistant" for m in history) or len(history) > 1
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

    messages_payload = [
        {
            "role": "system",
            "content": turn_prompt,
        }
    ]

    for m in history:
        messages_payload.append({"role": m.role, "content": m.content})

    reply_text = "That's interesting! Let's continue our conversation."
    groq_model = getattr(settings, "GROQ_MODEL", os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"))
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
                from apps.chat.services import strip_repeated_greeting
                reply_text = strip_repeated_greeting(reply_text, has_prior_turns=has_prior_turns, user_text=content)
            except Exception:
                pass
            if reply_text:
                break
        except Exception as e:
            logger.error(f"[Simulation Message] Groq error with key {key[:10]}: {e}")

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


@simulation_router.post("/evaluate", auth=auth_optional)
async def evaluate_simulation(request: HttpRequest, payload: SimEvaluateInput):
    """
    Avalia a performance do aluno na simulação e registra a conclusão.
    """

    def _evaluate():
        user = request.auth if isinstance(request.auth, User) else None
        username = user.username if user else "aluno"
        scenario_id = payload.scenario_id or "general_simulation"

        from django.db.models import Q
        already_completed = ActivitySubmission.objects.filter(
            Q(username=username)
            & Q(activity_type="simulation")
            & (Q(metadata__scenario_id=scenario_id) | Q(metadata__simulation_id=scenario_id))
            & Q(status="completed")
        ).exists()

        if user and isinstance(user, User):
            if not already_completed:
                XPService.award_xp(user, 25, f"Avaliação de Simulação ({scenario_id})")
            StreakService.record_activity(user)

        sc = _get_scenario_details(scenario_id) if scenario_id else None
        sim_title = (sc.get("name") if sc else None) or "Interactive Simulation"

        sub = ActivitySubmission.objects.create(
            username=username,
            activity_type="simulation",
            score=95,
            status="completed",
            metadata={
                "scenario_id": scenario_id,
                "simulation_id": scenario_id,
                "activity_id": scenario_id,
                "title": sim_title,
                "category": "simulations",
                "status": "completed",
                "score": 95,
            },
        )
        return str(sub.id)

    sub_id = await sync_to_async(_evaluate)()

    return {
        "success": True,
        "score": 95,
        "feedback": "Great job communicating effectively throughout the scenario!",
        "id": sub_id,
    }


@simulation_router.get("/progress", auth=auth_optional)
async def get_simulation_progress(request: HttpRequest):
    """
    Retorna a lista de IDs de cenários e simulações já concluídos pelo aluno.
    """

    def _fetch_progress():
        user = request.auth if isinstance(request.auth, User) else None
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

    completed = await sync_to_async(_fetch_progress)()
    return {"completed": completed}


@simulation_router.post("/complete/{scenario_id}", auth=auth_optional)
async def mark_simulation_complete(
    request: HttpRequest, scenario_id: str, payload: Optional[dict] = None
):
    """
    Registra a conclusão com sucesso de um cenário de simulação pelo aluno.
    """

    def _complete():
        user = request.auth if isinstance(request.auth, User) else None
        username = user.username if user else "aluno"
        score = int((payload or {}).get("score", 100))

        from django.db.models import Q
        already_completed = ActivitySubmission.objects.filter(
            Q(username=username)
            & Q(activity_type="simulation")
            & (Q(metadata__scenario_id=scenario_id) | Q(metadata__simulation_id=scenario_id) | Q(metadata__activity_id=scenario_id))
            & Q(status="completed")
        ).exists()

        if user and isinstance(user, User):
            if not already_completed:
                XPService.award_xp(user, 25, f"Conclusão de Simulação ({scenario_id})")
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

    sub_id = await sync_to_async(_complete)()

    return {
        "success": True,
        "status": "completed",
        "scenario_id": scenario_id,
        "id": sub_id,
        "xp_earned": 25,
    }
