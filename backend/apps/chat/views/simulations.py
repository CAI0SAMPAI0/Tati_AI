from adrf.views import APIView as AsyncAPIView
from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from apps.authentication.authentication import (
    JWTAuthentication,
    OptionalJWTAuthentication,
)
from apps.chat.serializers import (
    SimEvaluateSerializer,
    SimMessageSerializer,
    SimStartSerializer,
    SimTranscribeSerializer,
)
from apps.chat.services.simulations import SimulationService


def _auth_user_or_none(request):
    user = getattr(request, "user", None)
    return (
        user
        if (user is not None and getattr(user, "is_authenticated", False))
        else None
    )


class SimulationScenariosListView(AsyncAPIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Simulations & Scenarios"],
        responses={200: OpenApiTypes.OBJECT},
    )
    async def get(self, request):
        return Response(
            await SimulationService.list_scenarios(
                user=_auth_user_or_none(request),
                level=request.GET.get("level") or None,
            )
        )


class SimulationScenarioDetailView(AsyncAPIView):
    authentication_classes = [OptionalJWTAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        tags=["Simulations & Scenarios"], responses={200: OpenApiTypes.OBJECT}
    )
    async def get(self, request, scenario_id: str):
        return Response(
            await SimulationService.get_scenario(
                scenario_id, user=_auth_user_or_none(request)
            )
        )


class SimulationStartView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Simulations & Scenarios"],
        request=SimStartSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        serializer = SimStartSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            await SimulationService.start_simulation(
                user=request.user,
                scenario_id=vd["scenario_id"],
                accent=vd.get("accent") or "en-US",
                level=vd.get("level"),
            )
        )


class SimulationTranscribeView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Simulations & Scenarios"],
        request=SimTranscribeSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        serializer = SimTranscribeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            await SimulationService.transcribe_audio(
                audio=vd["audio"], prompt=vd.get("prompt") or ""
            )
        )


class SimulationMessageView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Simulations & Scenarios"],
        request=SimMessageSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        serializer = SimMessageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        return Response(
            await SimulationService.send_message(
                user=request.user,
                content=vd["content"],
                scenario_id=vd.get("scenario_id") or vd.get("scenario") or "",
                conversation_id=vd.get("conversation_id") or "",
                accent=vd.get("accent") or "en-US",
                level=vd.get("level"),
                audio=vd.get("audio"),
            )
        )


class SimulationEvaluateView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Simulations & Scenarios"],
        request=SimEvaluateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request):
        serializer = SimEvaluateSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        return Response(
            await SimulationService.evaluate_simulation(
                user=request.user,
                scenario_id=serializer.validated_data.get("scenario_id") or "",
            )
        )


class SimulationProgressView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Simulations & Scenarios"], responses={200: OpenApiTypes.OBJECT}
    )
    async def get(self, request):
        return Response(await SimulationService.get_progress(user=request.user))


class SimulationCompleteView(AsyncAPIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [IsAuthenticated]

    @extend_schema(
        tags=["Simulations & Scenarios"],
        request=OpenApiTypes.OBJECT,
        responses={200: OpenApiTypes.OBJECT},
    )
    async def post(self, request, scenario_id: str):
        body = request.data if isinstance(request.data, dict) else {}
        try:
            raw_score = int(body.get("score", 100))
        except (TypeError, ValueError):
            raw_score = 100
        score = max(0, min(100, raw_score))
        return Response(
            await SimulationService.mark_complete(
                user=request.user, scenario_id=scenario_id, score=score
            )
        )
