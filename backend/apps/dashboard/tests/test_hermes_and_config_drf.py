import json
import os
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework.test import APIClient

from apps.authentication.authentication import create_access_token
from apps.authentication.security import hash_password
from apps.notifications.models import Notification

User = get_user_model()

TEST_HERMES_KEY = "hermes-prod-contract-test-key-987654"


class HermesProductionContractsDRFTestCase(TestCase):
    """
    Valida rigorosamente os contratos de produção consumidos pelo Hermes VPS:
    - POST /dashboard/config/hermes/mcp (JSON-RPC 2.0, 57 tools)
    - POST /dashboard/config/hermes/tool-bridge
    - 12 endpoints REST de /agent/*
    """

    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.programmer = User.objects.create(
            username="programador",
            email="dev@example.com",
            name="Caio Dev",
            password=hash_password("secret123"),
            role="programador",
            level="C1",
            profile={},
        )
        self.teacher = User.objects.create(
            username="professor",
            email="tati@example.com",
            name="Teacher Tatiana",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={},
        )
        self.student = User.objects.create(
            username="maria_student",
            email="maria@example.com",
            name="Maria Silva",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            cpf="12345678900",
            xp_data={"xp": 350},
            streak_data={"current_streak": 4, "longest_streak": 7},
            profile={},
        )
        self.student_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'tv': 0})}"
        }
        self.teacher_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.teacher.username, 'tv': 0})}"
        }
        self.prog_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.programmer.username, 'tv': 0})}"
        }

    def test_hermes_mcp_server_jsonrpc_and_57_tools(self):
        # 503 quando HERMES_API_KEY ausente
        with patch("shared.hermes_service.HermesAgentService._get_api_key", return_value=""):
            r_503 = self.client.post(
                "/dashboard/config/hermes/mcp",
                {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                format="json",
            )
            self.assertEqual(r_503.status_code, 503)

        with patch(
            "shared.hermes_service.HermesAgentService._get_api_key",
            return_value=TEST_HERMES_KEY,
        ):
            # 401 com chave inválida
            r_401 = self.client.post(
                "/dashboard/config/hermes/mcp",
                {"jsonrpc": "2.0", "id": 1, "method": "ping"},
                format="json",
                HTTP_AUTHORIZATION="Bearer wrong-key",
            )
            self.assertEqual(r_401.status_code, 401)

            # initialize + ping nos 3 prefixos (/dashboard, /api/dashboard, /api/v1/dashboard)
            for prefix in ("", "/api", "/api/v1"):
                r_init = self.client.post(
                    f"{prefix}/dashboard/config/hermes/mcp",
                    {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                    format="json",
                    HTTP_AUTHORIZATION=f"Bearer {TEST_HERMES_KEY}",
                    HTTP_X_HERMES_PROFILE="tatiana",
                )
                self.assertEqual(r_init.status_code, 200, prefix)
                self.assertEqual(r_init.json()["jsonrpc"], "2.0")
                self.assertEqual(r_init.json()["result"]["protocolVersion"], "2024-11-05")

            # tools/list expõe todas as 64 ferramentas MCP
            from shared.hermes_mcp_server import TATI_MCP_TOOLS

            r_list = self.client.post(
                "/dashboard/config/hermes/mcp",
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                format="json",
                HTTP_X_HERMES_KEY=TEST_HERMES_KEY,
                HTTP_X_HERMES_PROFILE="programador",
            )
            self.assertEqual(r_list.status_code, 200)
            tools = r_list.json()["result"]["tools"]
            self.assertEqual(len(tools), len(TATI_MCP_TOOLS))
            self.assertGreaterEqual(len(tools), 64)

            # tools/call executa ferramenta real no ORM sem vazar CPF/financeiro
            r_call = self.client.post(
                "/dashboard/config/hermes/mcp",
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "tati_list_students", "arguments": {"level": "A2"}},
                },
                format="json",
                HTTP_X_HERMES_KEY=TEST_HERMES_KEY,
                HTTP_X_HERMES_PROFILE="tatiana",
            )
            self.assertEqual(r_call.status_code, 200)
            res = r_call.json()["result"]
            self.assertFalse(res["isError"])
            tool_payload = json.loads(res["content"][0]["text"])
            self.assertTrue(tool_payload["ok"])
            self.assertTrue(
                any(s["username"] == "maria_student" for s in tool_payload["students"])
            )
            self.assertNotIn("12345678900", res["content"][0]["text"])

    def test_hermes_tool_bridge_auth_and_execution(self):
        with patch(
            "shared.hermes_service.HermesAgentService._get_api_key",
            return_value=TEST_HERMES_KEY,
        ):
            r_401 = self.client.post(
                "/dashboard/config/hermes/tool-bridge",
                {"action": "tati_list_students"},
                format="json",
            )
            self.assertEqual(r_401.status_code, 401)

            r_ok = self.client.post(
                "/dashboard/config/hermes/tool-bridge",
                {"action": "tati_list_students", "profile": "tatiana", "level": "ALL"},
                format="json",
                HTTP_AUTHORIZATION=f"Bearer {TEST_HERMES_KEY}",
            )
            self.assertEqual(r_ok.status_code, 200)
            data = r_ok.json()
            self.assertTrue(data["ok"])
            self.assertEqual(data["profile"], "tatiana")

    def test_agent_rest_api_all_12_endpoints_and_cefr_guardrail(self):
        with patch(
            "shared.hermes_service.HermesAgentService._get_api_key",
            return_value=TEST_HERMES_KEY,
        ):
            # Anônimo e estudante rejeitados com 401
            self.assertEqual(self.client.get("/agent/health").status_code, 401)
            self.assertEqual(
                self.client.get("/agent/health", **self.student_hdr).status_code, 401
            )

            # Fallback JWT staff funciona
            r_jwt = self.client.get("/agent/health", **self.teacher_hdr)
            self.assertEqual(r_jwt.status_code, 200)
            self.assertTrue(r_jwt.json()["ok"])

            hermes_hdr = {
                "HTTP_AUTHORIZATION": f"Bearer {TEST_HERMES_KEY}",
                "HTTP_X_HERMES_PROFILE": "tatiana",
            }

            # 1. GET /agent/health & 2. GET /agent/config
            self.assertEqual(self.client.get("/api/v1/agent/health", **hermes_hdr).status_code, 200)
            r_cfg = self.client.get("/agent/config", **hermes_hdr)
            self.assertEqual(r_cfg.status_code, 200)
            self.assertIn("compiled_instructions", r_cfg.json())

            # 3. GET /agent/students & 4. GET /agent/students/{username}
            r_stu = self.client.get("/agent/students?level=A2", **hermes_hdr)
            self.assertEqual(r_stu.status_code, 200)
            self.assertTrue(r_stu.json()["ok"])

            r_det = self.client.get("/agent/students/maria_student", **hermes_hdr)
            self.assertEqual(r_det.status_code, 200)
            self.assertTrue(r_det.json()["ok"])
            self.assertNotIn("12345678900", json.dumps(r_det.json()))

            # 5. GET /agent/students/{username}/next-activity
            r_next = self.client.get("/agent/students/maria_student/next-activity", **hermes_hdr)
            self.assertEqual(r_next.status_code, 200)

            # 6 & 7. GET & POST /agent/students/{username}/trail
            r_tr_post = self.client.post(
                "/agent/students/maria_student/trail",
                {
                    "title": "A2 Confidence Trail",
                    "teacher_notes": "Focus on Past Simple",
                    "is_unlocked_for_student": True,
                    "phases": [
                        {
                            "id": "phase_1",
                            "title": "Week 1",
                            "steps": [{"id": "step_1", "title": "Past Simple Practice", "category": "grammar"}],
                        }
                    ],
                },
                format="json",
                **hermes_hdr,
            )
            self.assertEqual(r_tr_post.status_code, 200)
            self.assertTrue(r_tr_post.json()["ok"])

            r_tr_get = self.client.get("/agent/students/maria_student/trail", **hermes_hdr)
            self.assertEqual(r_tr_get.status_code, 200)

            # 8. GET /agent/activities
            r_act = self.client.get("/agent/activities?level=A2&limit=10", **hermes_hdr)
            self.assertEqual(r_act.status_code, 200)

            # 9 & 10. POST & GET /agent/evaluations (HARD GUARDRAIL: nunca muda nível CEFR do aluno!)
            r_ev_post = self.client.post(
                "/agent/evaluations",
                {
                    "username": "maria_student",
                    "month": "2026-12",
                    "score": 88.5,
                    "summary": "Great improvement in listening.",
                    "strengths": ["Vocabulary"],
                    "blockers": ["Irregular verbs"],
                    "friendly_feedback": "Amazing work this month, Maria!",
                    "recommend_level_review": True,
                    "recommended_target_level": "B1",
                },
                format="json",
                **hermes_hdr,
            )
            self.assertEqual(r_ev_post.status_code, 200)
            self.student.refresh_from_db()
            self.assertEqual(self.student.level, "A2")  # Guardrail intacto!

            r_ev_get = self.client.get("/agent/evaluations?username=maria_student", **hermes_hdr)
            self.assertEqual(r_ev_get.status_code, 200)
            self.assertGreaterEqual(len(r_ev_get.json()["evaluations"]), 1)

            # 11. GET /agent/reports/monthly
            r_rep = self.client.get("/agent/reports/monthly?inactivity_days=5", **hermes_hdr)
            self.assertEqual(r_rep.status_code, 200)

            # 12. POST /agent/students/{username}/encourage
            r_enc = self.client.post(
                "/agent/students/maria_student/encourage",
                {
                    "title": "Keep going!",
                    "message": "We miss your daily practice!",
                    "send_in_app": True,
                    "send_push": False,
                    "send_email": False,
                },
                format="json",
                **hermes_hdr,
            )
            self.assertEqual(r_enc.status_code, 200)
            self.assertTrue(
                Notification.objects.filter(username="maria_student", title="Keep going!").exists()
            )


class DashboardConfigPhase2AndVoiceCloneDRFTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.programmer = User.objects.create(
            username="programador",
            email="dev@example.com",
            name="Caio Dev",
            password=hash_password("secret123"),
            role="programador",
            level="C1",
            profile={},
        )
        self.teacher = User.objects.create(
            username="professor",
            email="tati@example.com",
            name="Teacher Tatiana",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={},
        )
        self.student = User.objects.create(
            username="joao_student",
            email="joao@example.com",
            name="Joao Silva",
            password=hash_password("secret123"),
            role="student",
            level="B1",
            profile={},
        )
        self.student_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'tv': 0})}"
        }
        self.teacher_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.teacher.username, 'tv': 0})}"
        }
        self.prog_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.programmer.username, 'tv': 0})}"
        }

    def test_rbac_blocks_students_and_restricts_setup_video_to_programmer(self):
        for url in (
            "/dashboard/config/integrations",
            "/dashboard/config/prompts",
            "/dashboard/config/hermes/commands",
            "/dashboard/config/agent/approvals",
            "/dashboard/config/voice-clone/status",
        ):
            self.assertEqual(self.client.get(url, **self.student_hdr).status_code, 403, url)

        # Professor pode ler setup-video, mas NÃO pode alterar ou deletar (403)
        self.assertEqual(
            self.client.get("/dashboard/config/setup-video", **self.teacher_hdr).status_code, 200
        )
        self.assertEqual(
            self.client.put(
                "/dashboard/config/setup-video",
                {"video_url": "https://youtu.be/dQw4w9WgXcQ", "title": "Tutorial"},
                format="json",
                **self.teacher_hdr,
            ).status_code,
            403,
        )

        # Programador pode atualizar e remover setup-video
        r_put = self.client.put(
            "/dashboard/config/setup-video",
            {"video_url": "https://youtu.be/dQw4w9WgXcQ", "title": "Tutorial"},
            format="json",
            **self.prog_hdr,
        )
        self.assertEqual(r_put.status_code, 200)
        self.assertTrue(r_put.json()["ok"])

        r_del = self.client.delete("/dashboard/config/setup-video", **self.prog_hdr)
        self.assertEqual(r_del.status_code, 200)

    def test_integrations_fernet_secrets_prompts_and_manual(self):
        r_upd = self.client.put(
            "/dashboard/config/integrations",
            {"secrets": {"notion_api_key": "secret_notion_test_token_123"}},
            format="json",
            **self.teacher_hdr,
        )
        self.assertEqual(r_upd.status_code, 200)

        r_get = self.client.get("/dashboard/config/integrations", **self.teacher_hdr)
        self.assertEqual(r_get.status_code, 200)
        # Chave nunca é retornada em texto plano no config público
        self.assertNotIn("secret_notion_test_token_123", json.dumps(r_get.json()))

        r_prompts = self.client.get("/dashboard/config/prompts", **self.teacher_hdr)
        self.assertEqual(r_prompts.status_code, 200)
        self.assertGreater(r_prompts.json()["count"], 0)

        r_man = self.client.get("/dashboard/config/integrations/manual", **self.teacher_hdr)
        self.assertEqual(r_man.status_code, 200)
        self.assertTrue(r_man.json()["ok"])

    def test_hermes_dashboard_metadata_phase2_approvals_goals_briefing_and_voice_clone(self):
        # Hermes dashboard endpoints
        self.assertEqual(
            self.client.get("/dashboard/config/hermes/commands", **self.teacher_hdr).status_code,
            200,
        )
        from shared.hermes_mcp_server import TATI_MCP_TOOLS

        r_mcp_info = self.client.get("/dashboard/config/hermes/mcp/info", **self.teacher_hdr)
        self.assertEqual(r_mcp_info.status_code, 200)
        self.assertEqual(r_mcp_info.json()["tools_count"], len(TATI_MCP_TOOLS))

        r_docs = self.client.get("/dashboard/config/hermes/api-docs", **self.teacher_hdr)
        self.assertEqual(r_docs.status_code, 200)
        self.assertEqual(len(r_docs.json()["endpoints"]), 12)

        self.assertEqual(
            self.client.get("/dashboard/config/hermes/sandbox/scenarios", **self.teacher_hdr).status_code,
            200,
        )
        self.assertEqual(
            self.client.get("/dashboard/config/hermes/jobs", **self.teacher_hdr).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete("/dashboard/config/hermes/chat", **self.teacher_hdr).status_code,
            200,
        )

        # Phase 2: Approvals Inbox (create -> list -> update -> approve -> reject)
        r_create = self.client.post(
            "/dashboard/config/agent/approvals",
            {
                "item_type": "student_goals",
                "title": "Definir meta de viagem do Joao",
                "summary": "Foco em Speaking para viagem internacional",
                "student_username": "joao_student",
                "payload": {"macro_objective": "Travel fluently to London", "weekly_sessions_target": 4},
            },
            format="json",
            **self.teacher_hdr,
        )
        self.assertEqual(r_create.status_code, 200)
        item_id = r_create.json()["item"]["id"]

        r_list = self.client.get("/dashboard/config/agent/approvals?status=pending", **self.teacher_hdr)
        self.assertEqual(r_list.status_code, 200)
        self.assertTrue(any(i["id"] == item_id for i in r_list.json()["items"]))

        r_upd = self.client.put(
            f"/dashboard/config/agent/approvals/{item_id}",
            {"title": "Meta revisada do Joao"},
            format="json",
            **self.teacher_hdr,
        )
        self.assertEqual(r_upd.status_code, 200)

        r_app = self.client.post(
            f"/dashboard/config/agent/approvals/{item_id}/approve",
            {},
            format="json",
            **self.teacher_hdr,
        )
        self.assertEqual(r_app.status_code, 200)

        # Student goals GET/PUT + Pre-class briefing GET/POST
        r_g = self.client.get("/dashboard/config/agent/goals/joao_student", **self.teacher_hdr)
        self.assertEqual(r_g.status_code, 200)
        r_gp = self.client.put(
            "/dashboard/config/agent/goals/joao_student",
            {"macro_objective": "Pass IELTS 7.0", "weekly_sessions_target": 5},
            format="json",
            **self.teacher_hdr,
        )
        self.assertEqual(r_gp.status_code, 200)

        r_br = self.client.get("/dashboard/config/agent/briefing/joao_student", **self.teacher_hdr)
        self.assertEqual(r_br.status_code, 200)
        self.assertTrue(r_br.json()["ok"])

        # Voice Clone endpoints
        r_vc = self.client.get("/dashboard/config/voice-clone/status", **self.teacher_hdr)
        self.assertEqual(r_vc.status_code, 200)
        r_sample = self.client.get("/dashboard/config/voice-clone/sample", **self.teacher_hdr)
        self.assertEqual(r_sample.status_code, 404)
        r_del = self.client.delete("/dashboard/config/voice-clone", **self.teacher_hdr)
        self.assertEqual(r_del.status_code, 200)

    def test_hermes_trail_tools_append_and_safe_merge_never_wipe_existing(self):
        from apps.users.services.learning_trails import LearningTrailService
        from shared.hermes_tati_tools import HermesTatiToolExecutor

        # 1. Cria trilha inicial desbloqueada com 1 fase e 2 atividades
        r1 = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={
                "action": "tati_propose_learning_trail",
                "username": "joao_student",
                "title": "B1 Core Trail",
                "is_unlocked_for_student": True,
                "mode": "replace",
                "phases": [
                    {
                        "title": "Phase 1: Foundations",
                        "steps": [
                            {"category": "grammar", "title": "Present Perfect Practice"},
                            {"category": "vocabulary", "title": "Daily Routines B1"},
                        ],
                    }
                ],
            },
        )
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["phase_count"], 1)
        self.assertEqual(r1["step_count"], 2)

        # 2. Usa tati_add_trail_activities para adicionar Listening + Reading (mesmo usando 'type' e 'url')
        r2 = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={
                "action": "tati_add_trail_activities",
                "username": "joao_student",
                "steps": [
                    {"type": "listening", "title": "Past Simple Listening B1", "url": "https://test-english.com/listening/b1/past/"},
                    {"title": "Past Continuous Reading B1"},
                ],
            },
        )
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["phase_count"], 1)
        self.assertEqual(r2["added_steps_count"], 2)
        self.assertEqual(r2["total_steps"], 4)
        self.assertTrue(r2["is_unlocked_for_student"])

        self.student.refresh_from_db()
        trail = LearningTrailService.get_student_trail(self.student)
        self.assertEqual(len(trail["phases"]), 1)
        cats = [s["category"] for s in trail["phases"][0]["steps"]]
        self.assertEqual(cats, ["grammar", "vocabulary", "listening", "reading"])

        # 3. Mesmo que o agente chame tati_propose_learning_trail sem mode='replace', preserva fases/steps existentes
        r3 = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={
                "action": "tati_propose_learning_trail",
                "username": "joao_student",
                "phases": [
                    {
                        "title": "Extra Practice",
                        "steps": [{"category": "flashcards", "title": "Irregular Verbs B1"}],
                    }
                ],
            },
        )
        self.assertTrue(r3["ok"])
        self.assertEqual(r3["phase_count"], 1)
        self.assertEqual(r3["step_count"], 5)
        self.assertTrue(r3["is_unlocked_for_student"])

        # 4. Histórico automático + tati_restore_student_trail desfaz última alteração
        r_hist = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={
                "action": "tati_restore_student_trail",
                "username": "joao_student",
                "list_only": True,
            },
        )
        self.assertTrue(r_hist["ok"])
        self.assertGreaterEqual(r_hist["count"], 2)

        r_undo = HermesTatiToolExecutor.execute(
            user=self.teacher,
            action_obj={
                "action": "tati_restore_student_trail",
                "username": "joao_student",
                "version_index": 0,
            },
        )
        self.assertTrue(r_undo["ok"])
        self.assertEqual(r_undo["step_count"], 4)
