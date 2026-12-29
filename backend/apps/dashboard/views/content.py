import json
from typing import Any, Dict, List

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import viewsets
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.activities.services.assets import FlashcardMediaService, MAX_VIDEO_BYTES
from apps.authentication.authentication import JWTAuthentication
from apps.authentication.permissions import IsTeacherOrStaff
from apps.dashboard.serializers import (
    FlashcardAIGenerateSerializer,
    FlashcardBulkActionSerializer,
    FlashcardDeckSerializer,
    GameSerializer,
    NewsSerializer,
    SimulationSerializer,
)
from apps.dashboard.services import DashboardService
from shared.exceptions import DomainHttpError as HttpError


class DashboardFlashcardsListCreateView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(tags=["Dashboard & Analytics"])
    def get(self, request):
        return Response(DashboardService.get_flashcards_admin())

    @extend_schema(tags=["Dashboard & Analytics"], request=FlashcardDeckSerializer)
    def post(self, request):
        ser = FlashcardDeckSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.create_flashcard_deck(ser.validated_data))


class DashboardFlashcardUploadMediaView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(tags=["Dashboard & Analytics"], request=None)
    def post(self, request):
        uploaded = request.FILES.get("file")
        if not uploaded:
            raise HttpError(400, "Arquivo não fornecido.")
        content = uploaded.read(MAX_VIDEO_BYTES + 1)
        if len(content) > MAX_VIDEO_BYTES:
            raise HttpError(413, "Arquivo excede o limite máximo permitido (80 MB).")
        try:
            return Response(
                FlashcardMediaService.save_media(
                    content,
                    filename=uploaded.name or "media",
                    content_type=getattr(uploaded, "content_type", "") or "",
                    request=request,
                )
            )
        except ValueError as err:
            raise HttpError(400, str(err))


class DashboardFlashcardsGenerateAIView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    @extend_schema(
        tags=["Dashboard & Analytics"], request=FlashcardAIGenerateSerializer
    )
    def post(self, request):
        from apps.activities.services.cefr_generator import (
            CEFRGeneratorService,
            validate_flashcard_data,
        )
        from apps.activities.services.image_resolver import ImageResolverService
        from shared.prompt_manager import PromptManager

        ser = FlashcardAIGenerateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        payload = ser.validated_data

        theme = (payload.get("theme") or "").strip()
        if not theme:
            raise HttpError(400, "Theme is required.")

        levels_list = payload.get("levels") or []
        lvl = (
            ((levels_list[0] if levels_list else payload.get("level")) or "B1")
            .strip()
            .upper()
        )
        count = max(1, min(int(payload.get("count") or 10), 50))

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
            for m_candidate in [
                configured_model,
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
            ]:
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
            "Airport",
            "Restaurant",
            "Kitchen",
            "Doctor",
            "Passport",
            "Luggage",
            "Sunny",
            "Schedule",
            "Breakfast",
            "Coffee",
            "Mountain",
            "Computer",
            "Guitar",
            "Living room",
            "Jacket",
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
                if cand.lower() != front.lower() and all(
                    cand.lower() != d.lower() for d in distractors
                ):
                    distractors.append(cand)
            options = [front] + distractors[:3]
            img_url = ImageResolverService.resolve_image(
                term=front,
                topic=theme,
                search_query=(clean_candidate.get("image_search_query") or "").strip()
                or None,
                visual_prompt=(clean_candidate.get("image_prompt") or "").strip()
                or None,
            )
            results.append(
                {
                    "front": front,
                    "image_url": img_url,
                    "image_prompt": (clean_candidate.get("image_prompt") or "").strip(),
                    "options": options,
                    "distractors": distractors[:3],
                }
            )
            if len(results) >= count:
                break

        return Response({"success": True, "flashcards": results})


class DashboardFlashcardsBulkView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    def _run(self, request):
        ser = FlashcardBulkActionSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        action = (d.get("action") or "").lower()
        is_del = action == "delete"
        is_pub = (
            d["is_published"]
            if d.get("is_published") is not None
            else (action == "publish")
        )
        return Response(
            DashboardService.bulk_flashcard_decks(
                deck_ids=d.get("deck_ids") or [],
                is_published=None if is_del else bool(is_pub),
                delete=is_del,
            )
        )

    @extend_schema(
        tags=["Dashboard & Analytics"], request=FlashcardBulkActionSerializer
    )
    def post(self, request):
        return self._run(request)

    @extend_schema(
        tags=["Dashboard & Analytics"], request=FlashcardBulkActionSerializer
    )
    def put(self, request):
        return self._run(request)

    @extend_schema(
        tags=["Dashboard & Analytics"], request=FlashcardBulkActionSerializer
    )
    def patch(self, request):
        return self._run(request)


class DashboardFlashcardDetailView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]

    def _update(self, request, deck_id: str):
        ser = FlashcardDeckSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        return Response(
            DashboardService.update_flashcard_deck(deck_id, ser.validated_data)
        )

    @extend_schema(tags=["Dashboard & Analytics"], request=FlashcardDeckSerializer)
    def put(self, request, deck_id: str):
        return self._update(request, deck_id)

    @extend_schema(tags=["Dashboard & Analytics"], request=FlashcardDeckSerializer)
    def patch(self, request, deck_id: str):
        return self._update(request, deck_id)

    @extend_schema(tags=["Dashboard & Analytics"], request=FlashcardDeckSerializer)
    def post(self, request, deck_id: str):
        return self._update(request, deck_id)

    @extend_schema(tags=["Dashboard & Analytics"])
    def delete(self, request, deck_id: str):
        return Response(DashboardService.delete_flashcard_deck(deck_id))


class DashboardSimulationViewSet(viewsets.ViewSet):
    """CRUD completo de cenários de simulação via DRF ViewSet + OptionalSlashRouter."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    lookup_url_kwarg = "simulation_id"
    lookup_value_regex = r"[^/]+"

    @extend_schema(tags=["Dashboard & Analytics"])
    def list(self, request):
        try:
            limit = int(request.query_params.get("limit", 200) or 200)
            offset = int(request.query_params.get("offset", 0) or 0)
        except (TypeError, ValueError):
            limit, offset = 200, 0
        return Response(
            DashboardService.get_all_simulations(limit=limit, offset=offset)
        )

    @extend_schema(tags=["Dashboard & Analytics"])
    def retrieve(self, request, simulation_id: str = None):
        return Response(DashboardService.get_simulation_detail(simulation_id))

    @extend_schema(tags=["Dashboard & Analytics"], request=SimulationSerializer)
    def create(self, request):
        ser = SimulationSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.create_simulation(ser.validated_data))

    @extend_schema(tags=["Dashboard & Analytics"], request=SimulationSerializer)
    def update(self, request, simulation_id: str = None):
        ser = SimulationSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        return Response(
            DashboardService.update_simulation(simulation_id, ser.validated_data)
        )

    @extend_schema(tags=["Dashboard & Analytics"], request=SimulationSerializer)
    def partial_update(self, request, simulation_id: str = None):
        return self.update(request, simulation_id=simulation_id)

    @extend_schema(tags=["Dashboard & Analytics"])
    def destroy(self, request, simulation_id: str = None):
        return Response(DashboardService.delete_simulation(simulation_id))


class DashboardGameViewSet(viewsets.ViewSet):
    """CRUD completo de jogos Wordwall via DRF ViewSet + OptionalSlashRouter."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    lookup_url_kwarg = "game_id"
    lookup_value_regex = r"[^/]+"

    @extend_schema(tags=["Dashboard & Analytics"])
    def list(self, request):
        return Response(DashboardService.get_games_admin())

    @extend_schema(tags=["Dashboard & Analytics"], request=GameSerializer)
    def create(self, request):
        ser = GameSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.create_game(ser.validated_data))

    @extend_schema(tags=["Dashboard & Analytics"], request=GameSerializer)
    def update(self, request, game_id: str = None):
        ser = GameSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.update_game(game_id, ser.validated_data))

    @extend_schema(tags=["Dashboard & Analytics"], request=GameSerializer)
    def partial_update(self, request, game_id: str = None):
        return self.update(request, game_id=game_id)

    @extend_schema(tags=["Dashboard & Analytics"])
    def destroy(self, request, game_id: str = None):
        return Response(DashboardService.delete_game(game_id))


class DashboardNewsViewSet(viewsets.ViewSet):
    """CRUD completo de notícias/reels em inglês via DRF ViewSet + OptionalSlashRouter."""

    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated, IsTeacherOrStaff]
    lookup_url_kwarg = "news_id"
    lookup_value_regex = r"[^/]+"

    @extend_schema(tags=["Dashboard & Analytics"])
    def list(self, request):
        return Response(DashboardService.get_news_admin())

    @extend_schema(tags=["Dashboard & Analytics"], request=NewsSerializer)
    def create(self, request):
        ser = NewsSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.create_news(ser.validated_data))

    @extend_schema(tags=["Dashboard & Analytics"], request=NewsSerializer)
    def update(self, request, news_id: str = None):
        ser = NewsSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        return Response(DashboardService.update_news(news_id, ser.validated_data))

    @extend_schema(tags=["Dashboard & Analytics"], request=NewsSerializer)
    def partial_update(self, request, news_id: str = None):
        return self.update(request, news_id=news_id)

    @extend_schema(tags=["Dashboard & Analytics"])
    def destroy(self, request, news_id: str = None):
        return Response(DashboardService.delete_news(news_id))
