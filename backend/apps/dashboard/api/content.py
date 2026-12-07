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


@dashboard_router.get("/flashcards", auth=auth_required)
def get_admin_flashcards(request: HttpRequest):
    """
    Lista todos os baralhos de flashcards (Módulos e Decks CEFR) para o painel.
    """
    require_staff_user(request)
    return DashboardService.get_flashcards_admin()


@dashboard_router.post("/flashcards", auth=auth_required)
def create_flashcard_deck(request: HttpRequest, payload: FlashcardDeckInput):
    """
    Cria um novo baralho de flashcards na plataforma.
    """
    require_staff_user(request)
    return DashboardService.create_flashcard_deck(payload.dict())


@dashboard_router.post("/flashcards/upload-image", auth=auth_required)
@dashboard_router.post("/flashcards/upload-media", auth=auth_required)
def upload_dashboard_flashcard_media(request: HttpRequest, file: UploadedFile = File(...)):
    """
    Faz upload de imagem ou vídeo de flashcard (Cloudinary ou disco local com cache).
    """
    require_staff_user(request)
    from apps.activities.services.assets import FlashcardMediaService

    content = file.read()
    try:
        return FlashcardMediaService.save_media(
            content,
            filename=file.name or "media",
            content_type=getattr(file, "content_type", "") or "",
            request=request,
        )
    except ValueError as err:
        raise HttpError(400, str(err))


@dashboard_router.post("/flashcards/generate-ai", auth=auth_required)
def generate_dashboard_flashcards_ai(request: HttpRequest, payload: FlashcardAIGenerateInput):
    """
    Gera prévia de flashcards visuais (frente = palavra/frase; verso = imagem real) para o editor do Dashboard.
    """
    require_staff_user(request)
    from django.conf import settings
    from shared.prompt_manager import PromptManager
    from apps.activities.services.cefr_generator import CEFRGeneratorService, validate_flashcard_data
    from apps.activities.services.image_resolver import ImageResolverService

    theme = (payload.theme or "").strip()
    if not theme:
        raise HttpError(400, "Theme is required.")

    lvl = ((payload.levels[0] if payload.levels else payload.level) or "B1").strip().upper()
    count = max(1, min(int(payload.count or 10), 50))

    client = CEFRGeneratorService._get_groq_client()
    raw_items: List[Dict[str, Any]] = []
    if client:
        prompt = PromptManager.get_prompt(
            "cefr_activity_generator",
            section="Flashcards Generator",
            count=count,
            lvl=lvl,
            topic=theme,
            ref_context="",
        )
        configured_model = getattr(settings, "GROQ_MODEL", "openai/gpt-oss-120b")
        for m_candidate in [configured_model, "openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
            try:
                res = client.chat.completions.create(
                    model=m_candidate,
                    messages=[{"role": "user", "content": prompt}],
                    response_format={"type": "json_object"},
                    temperature=0.3,
                )
                parsed = json.loads(res.choices[0].message.content)
                items = parsed.get("flashcards", [])
                if items:
                    raw_items = items
                    break
            except Exception:
                continue

    results = []
    seen = set()
    fallback_pool = [
        "Airport", "Restaurant", "Kitchen", "Doctor", "Passport",
        "Luggage", "Sunny", "Schedule", "Breakfast", "Coffee",
        "Mountain", "Computer", "Guitar", "Living room", "Jacket",
    ]
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        clean_candidate = {
            "front": item.get("front"),
            "image_search_query": item.get("image_search_query"),
            "image_prompt": item.get("image_prompt"),
        }
        ok, _ = validate_flashcard_data(clean_candidate)
        if not ok:
            continue
        front = str(clean_candidate["front"]).strip()
        if front.lower() in seen:
            continue
        seen.add(front.lower())
        raw_distractors = item.get("distractors") or item.get("options") or []
        distractors = [
            str(d).strip()
            for d in (raw_distractors if isinstance(raw_distractors, list) else [])
            if str(d).strip() and str(d).strip().lower() != front.lower()
        ][:3]
        for cand in fallback_pool:
            if len(distractors) >= 3:
                break
            if cand.lower() != front.lower() and all(cand.lower() != d.lower() for d in distractors):
                distractors.append(cand)
        options = [front] + distractors[:3]
        img_url = ImageResolverService.resolve_image(
            term=front,
            topic=theme,
            search_query=(clean_candidate.get("image_search_query") or "").strip() or None,
            visual_prompt=(clean_candidate.get("image_prompt") or "").strip() or None,
        )
        results.append({
            "front": front,
            "image_url": img_url,
            "image_prompt": (clean_candidate.get("image_prompt") or "").strip(),
            "options": options,
            "distractors": distractors[:3],
        })
        if len(results) >= count:
            break

    return {"success": True, "flashcards": results}


@dashboard_router.post("/flashcards/bulk", auth=auth_required)
@dashboard_router.put("/flashcards/bulk", auth=auth_required)
@dashboard_router.patch("/flashcards/bulk", auth=auth_required)
def bulk_flashcard_decks(request: HttpRequest, payload: FlashcardBulkActionInput):
    """
    Atualiza status (publicado/rascunho) ou exclui múltiplos baralhos de flashcards em lote.
    """
    require_staff_user(request)
    is_del = (payload.action or "").lower() == "delete"
    is_pub = (
        payload.is_published
        if payload.is_published is not None
        else ((payload.action or "").lower() == "publish")
    )
    return DashboardService.bulk_flashcard_decks(
        deck_ids=payload.deck_ids,
        is_published=None if is_del else bool(is_pub),
        delete=is_del,
    )


@dashboard_router.put("/flashcards/{deck_id}", auth=auth_required)
@dashboard_router.patch("/flashcards/{deck_id}", auth=auth_required)
@dashboard_router.post("/flashcards/{deck_id}", auth=auth_required)
def update_flashcard_deck(
    request: HttpRequest, deck_id: str, payload: FlashcardDeckInput
):
    """
    Atualiza um baralho de flashcards existente.
    """
    require_staff_user(request)
    return DashboardService.update_flashcard_deck(
        deck_id, payload.dict(exclude_unset=True)
    )


@dashboard_router.delete("/flashcards/{deck_id}", auth=auth_required)
def delete_flashcard_deck(request: HttpRequest, deck_id: str):
    """
    Remove um baralho de flashcards da plataforma.
    """
    require_staff_user(request)
    return DashboardService.delete_flashcard_deck(deck_id)


@dashboard_router.get("/simulations", auth=auth_required)
def get_admin_simulations(request: HttpRequest, limit: int = 200, offset: int = 0):
    """
    Lista todos os cenários de simulação para o painel de controle.
    """
    require_staff_user(request)
    return DashboardService.get_all_simulations(limit=limit, offset=offset)


@dashboard_router.get("/simulations/{simulation_id}", auth=auth_required)
def get_simulation_detail(request: HttpRequest, simulation_id: str):
    """
    Retorna os detalhes de um cenário de simulação específico.
    """
    require_staff_user(request)
    return DashboardService.get_simulation_detail(simulation_id)


@dashboard_router.post("/simulations", auth=auth_required)
def create_simulation(request: HttpRequest, payload: SimulationInput):
    """
    Cria um novo cenário de simulação no sistema.
    """
    require_staff_user(request)
    return DashboardService.create_simulation(payload.dict())


@dashboard_router.put("/simulations/{simulation_id}", auth=auth_required)
def update_simulation(
    request: HttpRequest, simulation_id: str, payload: SimulationInput
):
    """
    Atualiza um cenário de simulação existente.
    """
    require_staff_user(request)
    return DashboardService.update_simulation(simulation_id, payload.dict())


@dashboard_router.delete("/simulations/{simulation_id}", auth=auth_required)
def delete_simulation(request: HttpRequest, simulation_id: str):
    """
    Exclui um cenário de simulação do sistema.
    """
    require_staff_user(request)
    return DashboardService.delete_simulation(simulation_id)


@dashboard_router.get("/games", auth=auth_required)
def get_admin_games(request: HttpRequest):
    """
    Lista todos os jogos interativos (Wordwall) cadastrados no painel.
    """
    require_staff_user(request)
    return DashboardService.get_games_admin()


@dashboard_router.post("/games", auth=auth_required)
def create_game(request: HttpRequest, payload: GameInput):
    """
    Cadastra um novo jogo interativo do Wordwall.
    """
    require_staff_user(request)
    return DashboardService.create_game(payload.dict())


@dashboard_router.put("/games/{game_id}", auth=auth_required)
def update_game(request: HttpRequest, game_id: str, payload: GameInput):
    """
    Atualiza dados de um jogo interativo do Wordwall.
    """
    require_staff_user(request)
    return DashboardService.update_game(game_id, payload.dict())


@dashboard_router.delete("/games/{game_id}", auth=auth_required)
def delete_game(request: HttpRequest, game_id: str):
    """
    Remove um jogo interativo do sistema.
    """
    require_staff_user(request)
    return DashboardService.delete_game(game_id)


@dashboard_router.get("/news", auth=auth_required)
def get_admin_news(request: HttpRequest):
    """
    Lista todas as notícias em inglês cadastradas para o painel.
    """
    require_staff_user(request)
    return DashboardService.get_news_admin()


@dashboard_router.post("/news", auth=auth_required)
def create_news(request: HttpRequest, payload: NewsInput):
    """
    Cadastra uma nova notícia ou reel em inglês.
    """
    require_staff_user(request)
    return DashboardService.create_news(payload.dict())


@dashboard_router.put("/news/{news_id}", auth=auth_required)
def update_news(request: HttpRequest, news_id: str, payload: NewsInput):
    """
    Atualiza os dados de uma notícia existente.
    """
    require_staff_user(request)
    return DashboardService.update_news(news_id, payload.dict())


@dashboard_router.delete("/news/{news_id}", auth=auth_required)
def delete_news(request: HttpRequest, news_id: str):
    """
    Remove uma notícia do sistema.
    """
    require_staff_user(request)
    return DashboardService.delete_news(news_id)

