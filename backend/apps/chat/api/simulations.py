from typing import Any, Dict, List, Optional

from django.contrib.auth import get_user_model
from django.http import HttpRequest
from ninja import Router
from pydantic import BaseModel

from apps.authentication.security import auth_optional, auth_required
from apps.chat.services.simulations import (
    SimulationService,
    _clean_complete_reply,
    _fix_time_greeting,
    _get_level_prompt_rules,
    _get_scenario_details,
    _get_time_greeting_context,
)

User = get_user_model()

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


# ENDPOINTS (ASYNC)


@simulation_router.get("/scenarios", auth=auth_optional)
async def list_scenarios(request: HttpRequest, level: Optional[str] = None):
    """
    Lista todos os cenários de simulação disponíveis (livres e CEFR), opcionalmente filtrados por nível.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return await SimulationService.list_scenarios(user=user, level=level)


@simulation_router.get("/scenarios/{scenario_id}", auth=auth_optional)
async def get_scenario(request: HttpRequest, scenario_id: str):
    """
    Retorna detalhes completos de um cenário de simulação específico de forma assíncrona.
    """
    user = request.auth if isinstance(request.auth, User) else None
    return await SimulationService.get_scenario(scenario_id, user=user)


@simulation_router.post("/start", auth=auth_required)
async def start_simulation(request: HttpRequest, payload: SimStartInput):
    """
    Inicia uma sessão de simulação para o aluno com geração da saudação inicial e áudio via Edge TTS.
    """
    return await SimulationService.start_simulation(
        user=request.auth,
        scenario_id=payload.scenario_id,
        accent=payload.accent,
        level=payload.level,
    )


@simulation_router.post("/transcribe", auth=auth_required)
async def transcribe_simulation_audio(
    request: HttpRequest, payload: SimTranscribeInput
):
    """
    Transcreve áudio do aluno na simulação usando Whisper Large V3 assíncrono.
    """
    return await SimulationService.transcribe_audio(
        audio=payload.audio,
        prompt=payload.prompt,
    )


@simulation_router.post("/message", auth=auth_required)
async def send_simulation_message(request: HttpRequest, payload: SimMessageInput):
    """
    Processa a fala do aluno na simulação com Groq assíncrono e síntese de voz Edge TTS.
    """
    return await SimulationService.send_message(
        user=request.auth,
        content=payload.content,
        scenario_id=payload.scenario_id or payload.scenario or "",
        conversation_id=payload.conversation_id or "",
        accent=payload.accent,
        level=payload.level,
        audio=payload.audio,
    )


@simulation_router.post("/evaluate", auth=auth_required)
async def evaluate_simulation(request: HttpRequest, payload: SimEvaluateInput):
    """
    Avalia a performance do aluno na simulação e registra a conclusão.
    """
    return await SimulationService.evaluate_simulation(
        user=request.auth,
        scenario_id=payload.scenario_id,
    )


@simulation_router.get("/progress", auth=auth_required)
async def get_simulation_progress(request: HttpRequest):
    """
    Retorna a lista de IDs de cenários e simulações já concluídos pelo aluno.
    """
    return await SimulationService.get_progress(user=request.auth)


@simulation_router.post("/complete/{scenario_id}", auth=auth_required)
async def mark_simulation_complete(
    request: HttpRequest, scenario_id: str, payload: Optional[dict] = None
):
    """
    Registra a conclusão com sucesso de um cenário de simulação pelo aluno.
    """
    try:
        raw_score = int((payload or {}).get("score", 100))
    except (TypeError, ValueError):
        raw_score = 100
    score = max(0, min(100, raw_score))
    return await SimulationService.mark_complete(
        user=request.auth,
        scenario_id=scenario_id,
        score=score,
    )


__all__ = [
    "simulation_router",
    "SimStartInput",
    "SimTranscribeInput",
    "SimMessageInput",
    "SimEvaluateInput",
    "_get_time_greeting_context",
    "_fix_time_greeting",
    "_clean_complete_reply",
    "_get_level_prompt_rules",
    "_get_scenario_details",
]
