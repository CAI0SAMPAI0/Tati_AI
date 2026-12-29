from drf_spectacular.utils import OpenApiTypes, extend_schema
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.dashboard.authentication import HermesOrStaffAuthentication
from apps.dashboard.serializers import (
    AgentEncourageSerializer,
    AgentEvaluationCreateSerializer,
    AgentTrailUpdateSerializer,
)
from shared.exceptions import DomainHttpError


class _AgentBaseView(APIView):
    authentication_classes = [HermesOrStaffAuthentication]
    permission_classes = [IsAuthenticated]


class AgentHealthView(_AgentBaseView):
    """Health check e manifesto de capacidades da API REST do Agente de Trilhas."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        from shared.hermes_service import HermesAgentService
        from shared.integrations_service import StaffIntegrationsService

        staff = request.user
        cfg = StaffIntegrationsService.get_public_config(staff)
        ta = (cfg.get("hermes") or {}).get("trail_agent") or {}
        return Response(
            {
                "ok": True,
                "service": "Tati_AI — Taty's Agent API",
                "profile": HermesAgentService._resolve_profile_name(staff),
                "agent_name": ta.get("agent_name", "Taty's Agent"),
                "brand_name": ta.get("brand_name", "Taty's English Class"),
                "cefr_levels": ta.get(
                    "cefr_levels", ["A1", "A2", "B1", "B2", "C1", "C2"]
                ),
                "guardrails": ta.get("guardrails", {}),
                "endpoints": [
                    "GET /agent/config",
                    "GET /agent/students",
                    "GET /agent/students/{username}",
                    "GET /agent/students/{username}/next-activity",
                    "GET /agent/students/{username}/trail",
                    "POST /agent/students/{username}/trail",
                    "GET /agent/activities",
                    "GET /agent/evaluations",
                    "POST /agent/evaluations",
                    "GET /agent/reports/monthly",
                    "POST /agent/students/{username}/encourage",
                ],
            }
        )


class AgentConfigView(_AgentBaseView):
    """Retorna a configuração de 5 pilares e instruções compiladas do Agente de Trilhas."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        from shared.integrations_service import StaffIntegrationsService
        from shared.trail_agent_service import TrailAgentService

        cfg = StaffIntegrationsService.get_public_config(request.user)
        ta = (cfg.get("hermes") or {}).get("trail_agent") or {}
        return Response(
            {
                "ok": True,
                "trail_agent": ta,
                "compiled_instructions": TrailAgentService.build_trail_agent_prompt_block(
                    ta
                ),
            }
        )


class AgentStudentsView(_AgentBaseView):
    """Lista alunos ativos ou inativos (?level=&search=&inactive_days=). Nunca expõe dados financeiros."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        level = request.GET.get("level")
        search = request.GET.get("search")
        raw_inactive = request.GET.get("inactive_days")
        inactive_days = None
        if raw_inactive not in (None, ""):
            try:
                inactive_days = int(raw_inactive)
            except (TypeError, ValueError):
                raise DomainHttpError(400, "inactive_days deve ser um número inteiro.")

        if inactive_days is not None and inactive_days > 0:
            from shared.trail_agent_service import TrailAgentService

            lvls = (
                [level.strip().upper()]
                if level and level.strip().upper() != "ALL"
                else None
            )
            return Response(
                TrailAgentService.list_inactive_students(
                    days=inactive_days, levels=lvls
                )
            )

        from shared.hermes_tati_tools import HermesTatiToolExecutor

        return Response(
            HermesTatiToolExecutor.execute(
                user=request.user,
                action_obj={
                    "action": "tati_list_students",
                    "level": level or "ALL",
                    "search": search or "",
                },
            )
        )


class AgentStudentDetailView(_AgentBaseView):
    """Raio-X 360° pedagógico do aluno, trilha atual e avaliações mensais (zero dados financeiros)."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, username: str):
        from shared.hermes_tati_tools import HermesTatiToolExecutor
        from shared.trail_agent_service import TrailAgentService

        perf = HermesTatiToolExecutor.execute(
            user=request.user,
            action_obj={
                "action": "tati_analyze_student_performance",
                "username": username,
            },
        )
        if not perf.get("ok"):
            raise DomainHttpError(
                404, perf.get("error") or f"Aluno '{username}' não encontrado."
            )
        next_act = TrailAgentService.get_next_trail_activity(username)
        evals = TrailAgentService.list_monthly_evaluations(username=username)
        return Response(
            {
                "ok": True,
                "performance": perf,
                "next_activity": next_act.get("next_activity"),
                "trail_progress": next_act.get("trail"),
                "monthly_evaluations": evals.get("evaluations", []),
            }
        )


class AgentStudentNextActivityView(_AgentBaseView):
    """Retorna a próxima etapa pendente da trilha do aluno + atividades compatíveis do app."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, username: str):
        from shared.trail_agent_service import TrailAgentService

        res = TrailAgentService.get_next_trail_activity(username)
        if not res.get("ok"):
            raise DomainHttpError(404, res.get("error") or "Aluno não encontrado.")
        return Response(res)


class AgentStudentTrailView(_AgentBaseView):
    """Lê (GET) ou cria/atualiza (POST) a trilha do aluno preservando progresso (nunca muda nível CEFR)."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, username: str):
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        res = HermesTatiToolExecutor.execute(
            user=request.user,
            action_obj={"action": "tati_get_student_trail", "username": username},
        )
        if not res.get("ok"):
            raise DomainHttpError(404, res.get("error") or "Aluno não encontrado.")
        return Response(res)

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        request=AgentTrailUpdateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, username: str):
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        serializer = AgentTrailUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = HermesTatiToolExecutor.execute(
            user=request.user,
            action_obj={
                "action": "tati_propose_learning_trail",
                "username": username,
                "title": vd.get("title"),
                "teacher_notes": vd.get("teacher_notes"),
                "is_unlocked_for_student": bool(
                    vd.get("is_unlocked_for_student", False)
                ),
                "phases": vd.get("phases") or [],
            },
        )
        if not res.get("ok"):
            raise DomainHttpError(400, res.get("error") or "Erro ao atualizar trilha.")
        return Response(res)


class AgentActivitiesView(_AgentBaseView):
    """Lista e filtra atividades reais do app (exercícios, simulações, flashcards, jogos, notícias, CEFR)."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        try:
            limit_val = int(request.GET.get("limit") or 60)
        except (TypeError, ValueError):
            limit_val = 60

        return Response(
            HermesTatiToolExecutor.execute(
                user=request.user,
                action_obj={
                    "action": "tati_list_activities",
                    "level": request.GET.get("level") or "ALL",
                    "category": request.GET.get("category") or "all",
                    "topic": request.GET.get("topic") or "",
                    "status": request.GET.get("status") or "published",
                    "limit": max(1, min(limit_val, 150)),
                },
            )
        )


class AgentEvaluationsView(_AgentBaseView):
    """Lista (GET) ou grava (POST) avaliações mensais (guardrail: nunca altera nível CEFR)."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        from shared.trail_agent_service import TrailAgentService

        return Response(
            TrailAgentService.list_monthly_evaluations(
                username=request.GET.get("username") or None,
                month=request.GET.get("month") or None,
            )
        )

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        request=AgentEvaluationCreateSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request):
        from shared.trail_agent_service import TrailAgentService

        serializer = AgentEvaluationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = TrailAgentService.record_monthly_evaluation(
            teacher_user=request.user,
            username=vd["username"],
            month=vd.get("month"),
            score=vd.get("score"),
            summary=vd.get("summary", ""),
            strengths=vd.get("strengths") or [],
            blockers=vd.get("blockers") or [],
            friendly_feedback=vd.get("friendly_feedback", ""),
            recommend_level_review=bool(vd.get("recommend_level_review", False)),
            recommended_target_level=vd.get("recommended_target_level"),
            adjust_trail_steps=vd.get("adjust_trail_steps"),
        )
        if not res.get("ok"):
            raise DomainHttpError(
                400, res.get("error") or "Erro ao registrar avaliação."
            )
        return Response(res)


class AgentMonthlyReportView(_AgentBaseView):
    """Relatório mensal para a Tatiana: quem avançou, quem travou e quem sumiu."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request):
        from shared.trail_agent_service import TrailAgentService

        levels_raw = request.GET.get("levels") or ""
        lvl_list = [
            x.strip().upper() for x in levels_raw.split(",") if x.strip()
        ] or None
        try:
            inactivity_days = int(request.GET.get("inactivity_days") or 5)
        except (TypeError, ValueError):
            inactivity_days = 5

        return Response(
            TrailAgentService.generate_monthly_teacher_report(
                month=request.GET.get("month") or None,
                levels=lvl_list,
                inactivity_days=inactivity_days,
            )
        )


class AgentStudentEncourageView(_AgentBaseView):
    """Envia incentivo amigável in-app/push (e e-mail opcional) para aluno inativo."""

    @extend_schema(
        tags=["Taty's Agent — External & Hermes REST API"],
        request=AgentEncourageSerializer,
        responses={200: OpenApiTypes.OBJECT},
    )
    def post(self, request, username: str):
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        serializer = AgentEncourageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        vd = serializer.validated_data
        res = HermesTatiToolExecutor.execute(
            user=request.user,
            action_obj={
                "action": "tati_send_student_message",
                "username": username,
                "title": vd.get("title") or "Taty's English Class",
                "body": vd["message"],
                "category": "nudge",
                "url": vd.get("url") or "/activities",
                "action_label": vd.get("action_label")
                or "Acessar Taty's English Class",
                "send_email": bool(vd.get("send_email", False)),
                "send_in_app": bool(vd.get("send_in_app", True)),
                "send_push": bool(vd.get("send_push", True)),
            },
        )
        if not res.get("ok"):
            raise DomainHttpError(400, res.get("error") or "Erro ao enviar incentivo.")
        return Response(res)
