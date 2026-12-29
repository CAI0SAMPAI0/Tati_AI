import json
from unittest.mock import AsyncMock, patch

from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, TransactionTestCase
from rest_framework.test import APIClient

from app.asgi import application as asgi_application
from apps.authentication.authentication import (
    create_access_token,
    create_hub_page_token,
    create_refresh_token,
)
from apps.authentication.security import hash_password

User = get_user_model()


class ChatAndSimulationsDRFTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.alice = User.objects.create(
            username="chat_alice",
            email="chat_alice@example.com",
            name="Alice Chat",
            password=hash_password("secret123"),
            role="student",
            level="B1",
            profile={"token_version": 1, "preferred_accent": "en-GB"},
        )
        self.bob = User.objects.create(
            username="chat_bob",
            email="chat_bob@example.com",
            name="Bob Chat",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            profile={},
        )
        self.alice_token = create_access_token({"sub": self.alice.username, "tv": 1})
        self.bob_token = create_access_token({"sub": self.bob.username, "tv": 0})
        self.alice_hdr = {"HTTP_AUTHORIZATION": f"Bearer {self.alice_token}"}
        self.bob_hdr = {"HTTP_AUTHORIZATION": f"Bearer {self.bob_token}"}

    def test_accents_conversations_crud_and_cross_user_isolation(self):
        # Accents público
        r_acc = self.client.get("/chat/accents")
        self.assertEqual(r_acc.status_code, 200)
        self.assertIn("teacher_taty_enabled", r_acc.json())

        # Create conversation
        r_create = self.client.post(
            "/chat/conversations",
            {"title": "My First Chat"},
            format="json",
            **self.alice_hdr,
        )
        self.assertEqual(r_create.status_code, 200)
        conv_id = r_create.json()["id"]

        # List conversations
        r_list = self.client.get("/chat/conversations", **self.alice_hdr)
        self.assertEqual(r_list.status_code, 200)
        self.assertTrue(any(c["id"] == conv_id for c in r_list.json()))

        # Cross-user isolation: Bob cannot read Alice's messages
        r_bob = self.client.get(f"/chat/conversations/{conv_id}/messages", **self.bob_hdr)
        self.assertIn(r_bob.status_code, (403, 404))

        # Alice reads own messages
        r_msgs = self.client.get(f"/chat/conversations/{conv_id}/messages", **self.alice_hdr)
        self.assertEqual(r_msgs.status_code, 200)
        self.assertIsInstance(r_msgs.json(), list)

        # Delete single & delete all
        self.assertEqual(
            self.client.delete(f"/chat/conversations/{conv_id}", **self.alice_hdr).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete("/chat/conversations", **self.alice_hdr).status_code, 200
        )

    def test_send_message_async_and_sse_stream_and_tts_stt_word_lookup(self):
        conv_id = self.client.post(
            "/chat/conversations",
            {"title": "Stream Chat"},
            format="json",
            **self.alice_hdr,
        ).json()["id"]

        def fake_generate_reply(**kwargs):
            cb = kwargs.get("on_token")
            if cb:
                cb("Hello ")
                cb("Alice!")
            return {
                "reply": "Hello Alice!",
                "audio_b64": "ZmFrZQ==",
                "id": "msg-1",
                "user_message_id": "umsg-1",
            }

        with patch("apps.chat.views.chat.AIService.generate_reply", side_effect=fake_generate_reply):
            # POST /chat/message & POST /chat
            for url in ("/chat/message", "/chat", "/api/v1/chat/message"):
                r = self.client.post(
                    url,
                    {"conversation_id": conv_id, "message": "Hi Tati!"},
                    format="json",
                    **self.alice_hdr,
                )
                self.assertEqual(r.status_code, 200, url)
                self.assertEqual(r.json()["reply"], "Hello Alice!")
                self.assertTrue(r.json()["ok"])

            # POST /chat/message/stream (SSE)
            r_sse = self.client.post(
                "/chat/message/stream",
                {"conversation_id": conv_id, "message": "Stream please"},
                format="json",
                **self.alice_hdr,
            )
            self.assertEqual(r_sse.status_code, 200)
            self.assertIn("text/event-stream", r_sse["Content-Type"])
            body = b"".join(r_sse.streaming_content).decode("utf-8")
            self.assertIn('"type": "token"', body)
            self.assertIn('"type": "done"', body)
            self.assertIn("Hello Alice!", body)

        # TTS & STT async views
        with patch(
            "apps.chat.services.audio.AudioService.text_to_speech_async",
            new=AsyncMock(return_value="YXVkaW8="),
        ), patch(
            "apps.chat.services.audio.AudioService.transcribe_audio_async",
            new=AsyncMock(return_value="Good morning"),
        ):
            r_tts = self.client.post(
                "/chat/tts", {"text": "Hello"}, format="json", **self.alice_hdr
            )
            self.assertEqual(r_tts.status_code, 200)
            self.assertEqual(r_tts.json()["audio_b64"], "YXVkaW8=")

            r_stt = self.client.post(
                "/chat/transcribe", {"audio": "ZmFrZQ=="}, format="json", **self.alice_hdr
            )
            self.assertEqual(r_stt.status_code, 200)
            self.assertEqual(r_stt.json()["text"], "Good morning")

        # Word Lookup (anonymous GET & POST)
        with patch(
            "apps.chat.services.word_lookup.WordLookupService.lookup",
            return_value={"word": "resilient", "translation": "resiliente"},
        ):
            self.assertEqual(self.client.get("/chat/word-lookup?word=resilient").status_code, 200)
            self.assertEqual(
                self.client.post("/chat/word-lookup", {"word": "resilient"}, format="json").status_code,
                200,
            )

    def test_leveling_and_simulations_async_endpoints(self):
        r_ls = self.client.get("/chat/leveling/status", **self.alice_hdr)
        self.assertEqual(r_ls.status_code, 200)
        self.assertFalse(r_ls.json()["active"])

        # Public leveling start
        with patch(
            "apps.chat.services.audio.AudioService.text_to_speech_async",
            new=AsyncMock(return_value=""),
        ):
            r_pub = self.client.post(
                "/chat/leveling/public/start", {"total_questions": 4}, format="json"
            )
            self.assertEqual(r_pub.status_code, 200)
            self.assertIn("session_id", r_pub.json())

        # Simulations async endpoints
        with patch(
            "apps.chat.services.simulations.SimulationService.list_scenarios",
            new=AsyncMock(return_value=[{"id": "cafe", "name": "Ordering Coffee"}]),
        ), patch(
            "apps.chat.services.simulations.SimulationService.get_progress",
            new=AsyncMock(return_value={"completed": ["cafe"]}),
        ), patch(
            "apps.chat.services.simulations.SimulationService.mark_complete",
            new=AsyncMock(return_value={"ok": True, "score": 95}),
        ):
            r_sc = self.client.get("/simulation/scenarios")
            self.assertEqual(r_sc.status_code, 200)
            self.assertEqual(r_sc.json()[0]["id"], "cafe")

            r_pr = self.client.get("/simulation/progress", **self.alice_hdr)
            self.assertEqual(r_pr.status_code, 200)

            r_cp = self.client.post(
                "/simulation/complete/cafe", {"score": 95}, format="json", **self.alice_hdr
            )
            self.assertEqual(r_cp.status_code, 200)


class ChatWebSocketAndHardenedSSETestCase(TransactionTestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        User.objects.filter(username__in=["ws_student", "ws_teacher"]).delete()
        self.user = User.objects.create(
            username="ws_student",
            email="ws@example.com",
            name="WS Student",
            password=hash_password("secret123"),
            role="student",
            level="B1",
            profile={"token_version": 3},
        )
        self.teacher = User.objects.create(
            username="ws_teacher",
            email="wst@example.com",
            name="WS Teacher",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={"token_version": 1},
        )

    def test_chat_websocket_auth_subprotocol_ping_and_revoked_rejection(self):
        valid_token = create_access_token({"sub": self.user.username, "tv": 3})
        stale_token = create_access_token({"sub": self.user.username, "tv": 2})
        refresh_token = create_refresh_token({"sub": self.user.username, "tv": 3})

        async def _run_ws():
            dev_origin = [(b"origin", b"http://localhost:3000")]
            prod_origin = [(b"origin", b"https://tati-ai.vercel.app")]
            evil_origin = [(b"origin", b"https://evil.example.com")]

            # 0. Untrusted Origin (CSWSH protection) -> rejected before consumer accept
            comm_evil = WebsocketCommunicator(
                asgi_application,
                "/chat/ws",
                headers=evil_origin,
                subprotocols=["access_token", valid_token],
            )
            connected_evil, _ = await comm_evil.connect()
            self.assertFalse(connected_evil)

            # 1. Valid access token via subprotocol ["access_token", token] (dev origin)
            comm = WebsocketCommunicator(
                asgi_application,
                "/chat/ws",
                headers=dev_origin,
                subprotocols=["access_token", valid_token],
            )
            connected, subproto = await comm.connect()
            self.assertTrue(connected)
            self.assertEqual(subproto, "access_token")
            await comm.send_json_to({"type": "ping"})
            pong = await comm.receive_json_from()
            self.assertEqual(pong, {"type": "pong"})
            await comm.disconnect()

            # 1b. Production frontend Origin (Vercel) also accepted
            comm_prod = WebsocketCommunicator(
                asgi_application,
                "/chat/ws",
                headers=prod_origin,
                subprotocols=["access_token", valid_token],
            )
            connected_prod, subproto_prod = await comm_prod.connect()
            self.assertTrue(connected_prod)
            self.assertEqual(subproto_prod, "access_token")
            await comm_prod.disconnect()

            # 2. Revoked token_version -> closed with 4001
            comm_stale = WebsocketCommunicator(
                asgi_application,
                "/ws/chat",
                headers=dev_origin,
                subprotocols=["access_token", stale_token],
            )
            await comm_stale.connect()
            closed = await comm_stale.receive_output(timeout=2)
            self.assertEqual(closed["type"], "websocket.close")
            self.assertEqual(closed["code"], 4001)

            # 3. Refresh token -> closed with 4001
            comm_ref = WebsocketCommunicator(
                asgi_application,
                f"/chat/ws?token={refresh_token}",
                headers=dev_origin,
            )
            await comm_ref.connect()
            closed_ref = await comm_ref.receive_output(timeout=2)
            self.assertEqual(closed_ref["type"], "websocket.close")
            self.assertEqual(closed_ref["code"], 4001)

        async_to_sync(_run_ws)()

    def test_hardened_sse_presence_sync_rejects_refresh_and_revoked_tokens(self):
        valid_student = create_access_token({"sub": self.user.username, "tv": 3})
        stale_student = create_access_token({"sub": self.user.username, "tv": 1})
        refresh_tok = create_refresh_token({"sub": self.user.username, "tv": 3})
        hub_tok = create_hub_page_token(self.user.username, "doc-1")
        valid_teacher = create_access_token({"sub": self.teacher.username, "tv": 1})

        # Unauthenticated -> 401
        self.assertEqual(self.client.get("/realtime/presence-sync").status_code, 401)
        # Refresh token rejected (hardening!) -> 401
        self.assertEqual(
            self.client.get(
                "/realtime/presence-sync", HTTP_AUTHORIZATION=f"Bearer {refresh_tok}"
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(
                "/realtime/stream", HTTP_AUTHORIZATION=f"Bearer {refresh_tok}"
            ).status_code,
            401,
        )
        # Revoked token_version rejected (hardening!) -> 401
        self.assertEqual(
            self.client.get(
                "/realtime/presence-sync", HTTP_AUTHORIZATION=f"Bearer {stale_student}"
            ).status_code,
            401,
        )
        # Hub page token rejected -> 403 on stream, 401 on presence-sync
        self.assertEqual(
            self.client.get(
                "/realtime/stream", HTTP_AUTHORIZATION=f"Bearer {hub_tok}"
            ).status_code,
            403,
        )
        # Valid student & teacher -> 200
        r_stu = self.client.get(
            "/realtime/presence-sync", HTTP_AUTHORIZATION=f"Bearer {valid_student}"
        )
        self.assertEqual(r_stu.status_code, 200)
        self.assertEqual(r_stu.json(), {"online_users": []})

        r_tch = self.client.get(
            "/api/v1/realtime/presence-sync", HTTP_AUTHORIZATION=f"Bearer {valid_teacher}"
        )
        self.assertEqual(r_tch.status_code, 200)
        self.assertIn("online_users", r_tch.json())


class DashboardRagMaterialsDRFTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.prog = User.objects.create(
            username="rag_prog",
            email="rag_prog@example.com",
            name="RAG Prog",
            password=hash_password("secret123"),
            role="programador",
            level="C2",
            profile={},
        )
        self.teacher = User.objects.create(
            username="rag_teacher",
            email="rag_teacher@example.com",
            name="RAG Teacher",
            password=hash_password("secret123"),
            role="professor",
            level="C2",
            profile={},
        )
        self.student = User.objects.create(
            username="rag_student",
            email="rag_student@example.com",
            name="RAG Student",
            password=hash_password("secret123"),
            role="student",
            level="A2",
            profile={},
        )
        self.prog_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.prog.username, 'tv': 0})}"
        }
        self.teacher_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.teacher.username, 'tv': 0})}"
        }
        self.student_hdr = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'tv': 0})}"
        }

    def test_rag_materials_rbac_and_crud_and_drive_config(self):
        # Student blocked (403)
        self.assertEqual(
            self.client.get("/dashboard/rag-materials", **self.student_hdr).status_code, 403
        )
        # Teacher blocked on programmer-only list, allowed on drive/config
        self.assertEqual(
            self.client.get("/dashboard/rag-materials", **self.teacher_hdr).status_code, 403
        )
        self.assertEqual(
            self.client.get("/dashboard/rag-materials/drive/config", **self.teacher_hdr).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                "/dashboard/rag-materials/drive/sync-status", **self.teacher_hdr
            ).status_code,
            200,
        )

        # Programmer CRUD (create text material -> list -> test-query -> update -> delete)
        r_create = self.client.post(
            "/dashboard/rag-materials",
            {
                "title": "Present Perfect Notes",
                "source": "LOCAL_UPLOAD",
                "cefr_level": "B1",
                "text_content": "Use Present Perfect (have/has + past participle) for life experiences.",
            },
            format="multipart",
            **self.prog_hdr,
        )
        self.assertEqual(r_create.status_code, 200)
        mat_id = r_create.json()["material"]["id"]

        r_list = self.client.get("/dashboard/rag-materials", **self.prog_hdr)
        self.assertEqual(r_list.status_code, 200)

        r_q = self.client.post(
            "/dashboard/rag-materials/test-query",
            {"query": "How to use Present Perfect?", "top_k": 3},
            format="json",
            **self.prog_hdr,
        )
        self.assertEqual(r_q.status_code, 200)

        r_upd = self.client.put(
            f"/dashboard/rag-materials/{mat_id}",
            {"title": "Present Perfect Notes v2", "is_active": True},
            format="json",
            **self.prog_hdr,
        )
        self.assertEqual(r_upd.status_code, 200)

        r_del = self.client.delete(f"/dashboard/rag-materials/{mat_id}", **self.prog_hdr)
        self.assertEqual(r_del.status_code, 200)
