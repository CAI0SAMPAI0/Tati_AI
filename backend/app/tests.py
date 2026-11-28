from django.test import TestCase, Client
from django.core.cache import cache


class SystemHealthAndMiddlewareTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        cache.clear()

    def test_healthcheck_endpoint_returns_200(self):
        response = self.client.get('/health')
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get('status'), 'ok')

    def test_rate_limit_middleware_blocks_when_exceeded(self):
        from app.middleware import RateLimitMiddleware
        from django.http import HttpResponse, HttpRequest

        middleware = RateLimitMiddleware(lambda req: HttpResponse('OK'))
        middleware.enabled = True

        req = HttpRequest()
        req.path = '/auth/login'
        req.META['REMOTE_ADDR'] = '192.168.1.50'

        # Limite de auth e 25 req/min
        for _ in range(25):
            res = middleware(req)
            self.assertEqual(res.status_code, 200)

        # 26a requisicao deve retornar 429 Too Many Requests
        blocked_res = middleware(req)
        self.assertEqual(blocked_res.status_code, 429)

    def test_api_health_aliases_bypass_rate_limit_under_burst(self):
        from app.middleware import RateLimitMiddleware
        from django.http import HttpResponse, HttpRequest

        middleware = RateLimitMiddleware(lambda req: HttpResponse('OK'))
        middleware.enabled = True

        for path in ('/health', '/api/health', '/api/v1/health', '/metrics', '/api/metrics'):
            req = HttpRequest()
            req.path = path
            req.META['REMOTE_ADDR'] = '192.168.1.99'
            for _ in range(260):
                res = middleware(req)
                self.assertEqual(res.status_code, 200)

    def test_async_health_endpoints_return_200_concurrently(self):
        import asyncio
        from django.test import AsyncClient

        async def _burst():
            client = AsyncClient()
            tasks = [client.get('/api/health') for _ in range(50)]
            responses = await asyncio.gather(*tasks)
            return responses

        responses = asyncio.run(_burst())
        self.assertEqual(len(responses), 50)
        for resp in responses:
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.json().get('status'), 'ok')

    def test_asgi_lifespan_shutdown_does_not_raise_synchronous_only_operation(self):
        import asyncio
        from asgiref.sync import sync_to_async
        from django.db import connections
        from app.asgi import lifespan_handler

        # Garante que existe uma conexão inicializada na MainThread (cenário real do boot ASGI)
        _ = connections["default"]
        self.assertTrue(len(connections.all(initialized_only=True)) >= 1)

        sent_events = []
        incoming = iter(
            [
                {"type": "lifespan.startup"},
                {"type": "lifespan.shutdown"},
            ]
        )

        async def _receive():
            return next(incoming)

        async def _send(event):
            sent_events.append(event)

        async def _run_lifespan():
            # Inicializa também a conexão na thread worker do sync_to_async (cenário real de requests ASGI)
            await sync_to_async(lambda: connections["default"], thread_sensitive=True)()
            await lifespan_handler({"type": "lifespan"}, _receive, _send)

        asyncio.run(_run_lifespan())

        self.assertEqual(
            sent_events,
            [
                {"type": "lifespan.startup.complete"},
                {"type": "lifespan.shutdown.complete"},
            ],
        )
