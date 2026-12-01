import asyncio
import json
from unittest.mock import AsyncMock, patch

from django.contrib.auth import get_user_model
from django.test import AsyncClient, TestCase

from apps.authentication.security import create_access_token

User = get_user_model()


class RealtimeSseStreamTests(TestCase):
    def setUp(self):
        self.user = User.objects.create(
            username="prog_sse_test",
            name="Prog SSE",
            role="programador",
            level="B2",
        )
        self.token = create_access_token(
            {
                "sub": self.user.username,
                "role": self.user.role,
                "level": self.user.level,
                "user_id": self.user.username,
            }
        )

    def test_realtime_stream_rejects_unauthenticated(self):
        res = self.client.get("/realtime/stream")
        self.assertEqual(res.status_code, 401)

    def test_realtime_presence_sync_with_bearer_header(self):
        res = self.client.get(
            "/realtime/presence-sync",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertIn("online_users", data)
        self.assertIsInstance(data["online_users"], list)

    def test_realtime_sse_stream_connects_and_emits_presence_sync(self):
        async def _run():
            ac = AsyncClient()
            with patch(
                "apps.notifications.realtime_sse.aget_user_auth_by_username",
                new=AsyncMock(return_value=self.user),
            ):
                resp = await ac.get(
                    "/realtime/stream",
                    headers={
                        "Authorization": f"Bearer {self.token}",
                        "Accept": "text/event-stream",
                    },
                )
                self.assertEqual(resp.status_code, 200)
                self.assertIn("text/event-stream", resp["Content-Type"])
                self.assertTrue(resp.streaming)

                iterator = resp.streaming_content.__aiter__()
                first_chunk = (await asyncio.wait_for(iterator.__anext__(), timeout=3.0)).decode("utf-8")
                self.assertIn(": connected", first_chunk)

                second_chunk = (await asyncio.wait_for(iterator.__anext__(), timeout=3.0)).decode("utf-8")
                self.assertTrue(second_chunk.startswith("data: "))
                payload = json.loads(second_chunk[len("data: "):].strip())
                self.assertEqual(payload["type"], "presence_sync")
                self.assertIn("prog_sse_test", payload["data"]["online_users"])

                await resp.streaming_content.aclose()

        asyncio.run(_run())
