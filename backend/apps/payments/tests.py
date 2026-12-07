import os
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from ninja.errors import HttpError

from apps.authentication.security import create_access_token
from apps.payments.models import Subscription
from apps.payments.schemas import CreatePixInput
from apps.payments.services import MercadoPagoService

User = get_user_model()


class MercadoPagoSandboxIsolationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.student = User.objects.create_user(
            username="sandbox_student",
            email="student@example.com",
            password="StrongPassword!123",
            role="student",
        )
        self.staff = User.objects.create_user(
            username="sandbox_staff",
            email="staff@example.com",
            password="StrongPassword!123",
            role="admin",
            is_staff=True,
        )
        self.teacher = User.objects.create_user(
            username="sandbox_teacher",
            email="teacher@example.com",
            password="StrongPassword!123",
            role="teacher",
            is_staff=True,
        )
        self.beta_user = User.objects.create_user(
            username="caio.sampaio",
            email="caio@example.com",
            password="StrongPassword!123",
            role="student",
        )
        self.programmer = User.objects.create_user(
            username="dev_prog",
            email="prog@example.com",
            password="StrongPassword!123",
            role="programador",
        )

    def tearDown(self):
        cache.clear()

    def test_sandbox_never_falls_back_to_live_credentials(self):
        env_vars = {
            "MP_SANDBOX_MODE": "true",
            "MP_ACCESS_TOKEN": "APP_USR-LIVE-TATIANA-SECRET",
            "MP_PUBLIC_KEY": "APP_USR-LIVE-PUBLIC",
            "WEBHOOK_MP": "https://live.example.com/webhook",
            "MP_ACCESS_TOKEN_SANDBOX": "",
            "MP_PUBLIC_KEY_SANDBOX": "",
            "WEBHOOK_MP_SANDBOX": "",
        }
        with patch.dict(os.environ, env_vars, clear=False):
            with self.settings(
                MP_SANDBOX_MODE=True,
                MP_ACCESS_TOKEN="APP_USR-LIVE-TATIANA-SECRET",
                MP_PUBLIC_KEY="APP_USR-LIVE-PUBLIC",
                WEBHOOK_MP="https://live.example.com/webhook",
                MP_ACCESS_TOKEN_SANDBOX="",
                MP_PUBLIC_KEY_SANDBOX="",
                WEBHOOK_MP_SANDBOX="",
            ):
                self.assertEqual(MercadoPagoService._get_access_token(sandbox=True), "")
                self.assertEqual(MercadoPagoService.get_public_key(sandbox=True), "")
                self.assertFalse(MercadoPagoService.is_sandbox_configured())
                with self.assertRaises(HttpError) as ctx:
                    MercadoPagoService._get_sdk(sandbox=True)
                self.assertEqual(ctx.exception.status_code, 503)

    def test_sandbox_uses_only_sandbox_credentials_when_configured(self):
        with self.settings(
            MP_SANDBOX_MODE=True,
            MP_ACCESS_TOKEN="APP_USR-LIVE-TATIANA-SECRET",
            MP_ACCESS_TOKEN_SANDBOX="TEST-SANDBOX-TOKEN-123",
            MP_PUBLIC_KEY_SANDBOX="TEST-SANDBOX-PUB-123",
            WEBHOOK_MP_SANDBOX="https://sandbox.example.com/hook",
        ):
            self.assertEqual(
                MercadoPagoService._get_access_token(sandbox=True),
                "TEST-SANDBOX-TOKEN-123",
            )
            self.assertEqual(
                MercadoPagoService.get_public_key(sandbox=True),
                "TEST-SANDBOX-PUB-123",
            )
            self.assertEqual(
                MercadoPagoService._resolve_webhook_url(sandbox=True),
                "https://sandbox.example.com/hook",
            )
            self.assertTrue(MercadoPagoService.is_sandbox_configured())

    def test_non_staff_cannot_force_sandbox_checkout_when_env_disabled(self):
        with patch.dict(os.environ, {"MP_SANDBOX_MODE": "false"}, clear=False):
            with self.settings(MP_SANDBOX_MODE=False):
                with self.assertRaises(HttpError) as ctx:
                    MercadoPagoService.resolve_sandbox(self.student, requested_sandbox=True)
                self.assertEqual(ctx.exception.status_code, 403)
                self.assertTrue(
                    MercadoPagoService.resolve_sandbox(self.staff, requested_sandbox=True)
                )

    def test_plans_restricted_to_beta_and_programmer_only(self):
        student_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'role': self.student.role})}"
        }
        teacher_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.teacher.username, 'role': self.teacher.role})}"
        }
        caio_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.beta_user.username, 'role': self.beta_user.role})}"
        }
        prog_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.programmer.username, 'role': self.programmer.role})}"
        }

        for blocked_headers in (student_headers, teacher_headers):
            self.assertEqual(self.client.get("/api/v1/payments/plans", **blocked_headers).status_code, 403)
            self.assertEqual(self.client.get("/api/v1/payments/config", **blocked_headers).status_code, 403)
            self.assertEqual(self.client.get("/api/v1/payments/status", **blocked_headers).status_code, 403)
            self.assertEqual(
                self.client.post(
                    "/api/v1/payments/subscribe",
                    data='{"plan_id": "monthly", "payment_method": "pix"}',
                    content_type="application/json",
                    **blocked_headers,
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    "/api/v1/payments/sandbox/simulate-approve",
                    data='{"plan_id": "monthly"}',
                    content_type="application/json",
                    **blocked_headers,
                ).status_code,
                403,
            )

        for allowed_headers in (caio_headers, prog_headers):
            self.assertEqual(self.client.get("/api/v1/payments/plans", **allowed_headers).status_code, 200)
            self.assertEqual(self.client.get("/api/v1/payments/config", **allowed_headers).status_code, 200)
            self.assertEqual(self.client.get("/api/v1/payments/status", **allowed_headers).status_code, 200)

    def test_payment_config_and_plans_endpoints_expose_sandbox_status_safely(self):
        beta_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.beta_user.username, 'role': self.beta_user.role})}"
        }
        env_vars = {
            "MP_SANDBOX_MODE": "true",
            "SUBSCRIPTION_BILLING_ENABLED": "false",
            "MP_ACCESS_TOKEN": "APP_USR-LIVE-TATIANA-SECRET",
            "MP_ACCESS_TOKEN_SANDBOX": "",
            "MP_PUBLIC_KEY_SANDBOX": "TEST-PUB-ONLY",
        }
        with patch.dict(os.environ, env_vars, clear=False):
            with self.settings(
                MP_SANDBOX_MODE=True,
                SUBSCRIPTION_BILLING_ENABLED=False,
                MP_ACCESS_TOKEN="APP_USR-LIVE-TATIANA-SECRET",
                MP_ACCESS_TOKEN_SANDBOX="",
                MP_PUBLIC_KEY_SANDBOX="TEST-PUB-ONLY",
            ):
                cfg_res = self.client.get("/api/v1/payments/config", **beta_headers)
                self.assertEqual(cfg_res.status_code, 200)
                cfg = cfg_res.json()
                self.assertTrue(cfg["sandbox_mode"])
                self.assertFalse(cfg["sandbox_configured"])
                self.assertEqual(cfg["public_key"], "TEST-PUB-ONLY")
                self.assertNotIn("APP_USR-LIVE-TATIANA-SECRET", str(cfg))

                plans_res = self.client.get("/api/v1/payments/plans", **beta_headers)
                self.assertEqual(plans_res.status_code, 200)
                plans = plans_res.json()
                self.assertIsInstance(plans, list)
                self.assertTrue(len(plans) >= 3)
                self.assertFalse(plans[0]["available"])
                self.assertTrue(plans[0]["sandbox_mode"])

    def test_double_click_idempotency_and_active_subscription_guard(self):
        mock_sdk = MagicMock()
        mock_sdk.payment.return_value.create.return_value = {
            "status": 201,
            "response": {
                "id": 99887766,
                "status": "pending",
                "transaction_amount": 49.90,
                "point_of_interaction": {
                    "transaction_data": {
                        "qr_code": "pix_qr_sample",
                        "qr_code_base64": "ZmFrZQ==",
                    }
                },
            },
        }

        with self.settings(
            MP_SANDBOX_MODE=True,
            MP_ACCESS_TOKEN_SANDBOX="TEST-SANDBOX-TOKEN-OK",
        ):
            with patch.object(MercadoPagoService, "_get_sdk", return_value=mock_sdk):
                payload = CreatePixInput(
                    amount=49.90,
                    target_type="subscription",
                    target_id="monthly",
                    sandbox=True,
                    preferred_due_day=15,
                    idempotency_key="idem-click-1",
                )
                first = MercadoPagoService.create_pix_payment(self.beta_user, payload)
                second = MercadoPagoService.create_pix_payment(self.beta_user, payload)
                self.assertEqual(first.payment_id, second.payment_id)
                # Double click com mesma idempotency key não gera segunda cobrança no SDK
                self.assertEqual(mock_sdk.payment.return_value.create.call_count, 1)

            # Bloqueia assinatura simultânea caso já tenha plano ativo
            Subscription.objects.create(
                username=self.beta_user.username,
                plan_type="monthly",
                status="active",
                payment_id="99887766",
                preferred_due_day=15,
                expires_at=datetime.now(timezone.utc) + timedelta(days=30),
            )
            with patch.object(MercadoPagoService, "_get_sdk", return_value=mock_sdk):
                with self.assertRaises(HttpError) as ctx:
                    MercadoPagoService.create_pix_payment(
                        self.beta_user,
                        CreatePixInput(
                            amount=49.90,
                            target_type="subscription",
                            target_id="monthly",
                            sandbox=True,
                            idempotency_key="idem-click-2",
                        ),
                    )
                self.assertEqual(ctx.exception.status_code, 409)

    def test_renewal_day_cancel_and_7_day_refund_guarantee(self):
        sub = Subscription.objects.create(
            username=self.beta_user.username,
            plan_type="monthly",
            status="active",
            payment_id="pay_refund_ok_1",
            preferred_due_day=5,
            expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        )
        # Escolher data de renovação entre 1 e 28
        with self.assertRaises(HttpError) as bad_day:
            MercadoPagoService.update_renewal_day(self.beta_user, 31)
        self.assertEqual(bad_day.exception.status_code, 400)

        res_day = MercadoPagoService.update_renewal_day(self.beta_user, 20)
        self.assertTrue(res_day["ok"])
        self.assertEqual(res_day["preferred_due_day"], 20)
        sub.refresh_from_db()
        self.assertEqual(sub.preferred_due_day, 20)

        # Cancelar apenas renovação mantém acesso até expires_at e mostra refund_eligible dentro de 7 dias
        cancel_res = MercadoPagoService.cancel_subscription(
            self.beta_user, request_refund=False, reason="Teste pausa"
        )
        self.assertEqual(cancel_res["status"], "cancelled")
        self.assertFalse(cancel_res["auto_renew"])
        self.assertTrue(cancel_res["is_premium"])
        self.assertTrue(cancel_res["refund_eligible"])

        # Reembolso dentro de 7 dias chama SDK, revoga acesso imediato e marca refunded
        mock_sdk = MagicMock()
        mock_sdk.refund.return_value.create.return_value = {
            "status": 201,
            "response": {"id": 554433},
        }
        with patch.object(MercadoPagoService, "_get_sdk", return_value=mock_sdk):
            refund_res = MercadoPagoService.cancel_subscription(
                self.beta_user, request_refund=True
            )
            self.assertTrue(refund_res["refunded"])
            self.assertEqual(refund_res["status"], "refunded")
            self.assertFalse(refund_res["is_premium"])
            self.assertEqual(mock_sdk.refund.return_value.create.call_count, 1)

        # Compra com mais de 7 dias bloqueia reembolso com HTTP 400
        old_sub = Subscription.objects.create(
            username=self.beta_user.username,
            plan_type="monthly",
            status="active",
            payment_id="pay_old_8d",
            preferred_due_day=10,
            expires_at=datetime.now(timezone.utc) + timedelta(days=20),
        )
        Subscription.objects.filter(id=old_sub.id).update(
            created_at=datetime.now(timezone.utc) - timedelta(days=8)
        )
        with self.assertRaises(HttpError) as late_refund:
            MercadoPagoService.cancel_subscription(self.beta_user, request_refund=True)
        self.assertEqual(late_refund.exception.status_code, 400)

    def test_learning_trail_free_by_default_and_gated_when_teacher_enables_payment(self):
        # Prepara trilha desbloqueada pela professora para o aluno
        self.student.weekly_plan = {
            "learning_trail": {
                "trail_id": "t-1",
                "title": "My Trail",
                "level": "A2",
                "is_unlocked_for_student": True,
                "phases": [],
            }
        }
        self.student.save(update_fields=["weekly_plan"])

        student_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'role': self.student.role})}"
        }
        teacher_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.teacher.username, 'role': self.teacher.role})}"
        }

        # 1. Padrão atual: gratuita (require_payment=False) -> aluno acessa sem assinatura
        free_res = self.client.get("/api/v1/users/trail", **student_headers)
        self.assertEqual(free_res.status_code, 200)
        self.assertFalse(free_res.json().get("is_paywall_locked", False))

        # 2. Tatiana ativa exigência de assinatura para a Trilha
        toggle_res = self.client.put(
            "/api/v1/dashboard/trails/access-policy",
            data='{"require_payment": true}',
            content_type="application/json",
            **teacher_headers,
        )
        self.assertEqual(toggle_res.status_code, 200)
        self.assertTrue(toggle_res.json()["require_payment"])

        # Aluno sem assinatura fica bloqueado por paywall
        cache.clear()
        locked_res = self.client.get("/api/v1/users/trail", **student_headers)
        self.assertEqual(locked_res.status_code, 200)
        self.assertTrue(locked_res.json()["is_paywall_locked"])
        self.assertTrue(locked_res.json()["requires_subscription"])

        step_res = self.client.post(
            "/api/v1/users/trail/step/toggle",
            data='{"phase_id": "p1", "step_id": "s1", "status": "completed"}',
            content_type="application/json",
            **student_headers,
        )
        self.assertEqual(step_res.status_code, 402)

        # Aluno com assinatura ativa volta a ter acesso normal
        Subscription.objects.create(
            username=self.student.username,
            plan_type="monthly",
            status="active",
            payment_id="pay_trail_sub",
            expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        )
        unlocked_res = self.client.get("/api/v1/users/trail", **student_headers)
        self.assertEqual(unlocked_res.status_code, 200)
        self.assertFalse(unlocked_res.json()["is_paywall_locked"])

        # Restaura modo gratuito padrão
        self.client.put(
            "/api/v1/dashboard/trails/access-policy",
            data='{"require_payment": false}',
            content_type="application/json",
            **teacher_headers,
        )

    def test_subscription_http_endpoints_end_to_end(self):
        beta_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.beta_user.username, 'role': self.beta_user.role})}"
        }
        mock_sdk = MagicMock()
        mock_sdk.payment.return_value.create.return_value = {
            "status": 201,
            "response": {
                "id": 77665544,
                "status": "pending",
                "transaction_amount": 49.90,
                "point_of_interaction": {
                    "transaction_data": {
                        "qr_code": "pix_http_qr",
                        "qr_code_base64": "ZmFrZQ==",
                    }
                },
            },
        }
        mock_sdk.refund.return_value.create.return_value = {
            "status": 201,
            "response": {"id": 889900},
        }

        with self.settings(
            MP_SANDBOX_MODE=True,
            MP_ACCESS_TOKEN_SANDBOX="TEST-SANDBOX-HTTP",
        ):
            with patch.object(MercadoPagoService, "_get_sdk", return_value=mock_sdk):
                sub_res = self.client.post(
                    "/api/v1/payments/subscribe",
                    data='{"plan_id": "monthly", "payment_method": "pix", "sandbox": true, "preferred_due_day": 18, "idempotency_key": "http-sub-1"}',
                    content_type="application/json",
                    **beta_headers,
                )
                self.assertEqual(sub_res.status_code, 200)
                self.assertEqual(sub_res.json()["payment_id"], "77665544")

                Subscription.objects.create(
                    username=self.beta_user.username,
                    plan_type="monthly",
                    status="active",
                    payment_id="77665544",
                    preferred_due_day=18,
                    expires_at=datetime.now(timezone.utc) + timedelta(days=30),
                )

                day_res = self.client.patch(
                    "/api/v1/payments/subscription/renewal-day",
                    data='{"preferred_due_day": 25}',
                    content_type="application/json",
                    **beta_headers,
                )
                self.assertEqual(day_res.status_code, 200)
                self.assertEqual(day_res.json()["preferred_due_day"], 25)

                status_res = self.client.get("/api/v1/payments/status", **beta_headers)
                self.assertEqual(status_res.status_code, 200)
                self.assertTrue(status_res.json()["refund_eligible"])

                refund_res = self.client.post(
                    "/api/v1/payments/subscription/refund",
                    data='{"request_refund": true}',
                    content_type="application/json",
                    **beta_headers,
                )
                self.assertEqual(refund_res.status_code, 200)
                self.assertEqual(refund_res.json()["status"], "refunded")

    def test_sandbox_pix_collector_collision_retries_and_email_syncs_2fa(self):
        student_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.student.username, 'role': self.student.role})}"
        }
        # 1. Troca de email no /profile atualiza automaticamente a configuração 2FA
        self.student.profile = {"two_factor": {"enabled": True, "channel": "email", "email": "old@example.com"}}
        self.student.save(update_fields=["profile"])
        put_res = self.client.put(
            "/api/v1/profile/",
            data='{"email": "newemail2fa@example.com"}',
            content_type="application/json",
            **student_headers,
        )
        self.assertEqual(put_res.status_code, 200)
        cfg_res = self.client.get("/api/v1/auth/2fa/status", **student_headers)
        self.assertEqual(cfg_res.status_code, 200)
        self.assertEqual(cfg_res.json()["email"], "newemail2fa@example.com")
        self.student.refresh_from_db()
        self.assertEqual(self.student.profile["two_factor"]["email"], "newemail2fa@example.com")

        # 2. Colisão de pagador == vendedor no PIX Sandbox faz retry automático com @testuser.com
        mock_sdk = MagicMock()
        mock_sdk.payment.return_value.create.side_effect = [
            {
                "status": 400,
                "response": {"message": "Payer cannot be the same as collector"},
            },
            {
                "status": 201,
                "response": {
                    "id": 11223344,
                    "status": "pending",
                    "transaction_amount": 49.90,
                    "point_of_interaction": {
                        "transaction_data": {"qr_code": "pix_retry_ok", "qr_code_base64": "ZmFrZQ=="}
                    },
                },
            },
        ]
        with self.settings(
            MP_SANDBOX_MODE=True,
            MP_ACCESS_TOKEN_SANDBOX="TEST-SANDBOX-RETRY",
        ):
            with patch.object(MercadoPagoService, "_get_sdk", return_value=mock_sdk):
                res = MercadoPagoService.create_pix_payment(
                    self.beta_user,
                    CreatePixInput(
                        amount=49.90,
                        target_type="subscription",
                        target_id="monthly",
                        sandbox=True,
                        idempotency_key="retry-pix-1",
                    ),
                )
                self.assertEqual(res.qr_code, "pix_retry_ok")
                self.assertEqual(mock_sdk.payment.return_value.create.call_count, 2)
                second_call_email = mock_sdk.payment.return_value.create.call_args_list[1][0][0]["payer"]["email"]
                self.assertTrue(second_call_email.endswith("@testuser.com"))

    def test_sandbox_simulation_endpoint_and_local_refund(self):
        beta_headers = {
            "HTTP_AUTHORIZATION": f"Bearer {create_access_token({'sub': self.beta_user.username, 'role': self.beta_user.role})}"
        }
        # Bloqueia simulação se MP_SANDBOX_MODE=False (e beta user não é staff)
        with self.settings(MP_SANDBOX_MODE=False):
            denied = self.client.post(
                "/api/v1/payments/sandbox/simulate-approve",
                data='{"plan_id": "monthly", "preferred_due_day": 12}',
                content_type="application/json",
                **beta_headers,
            )
            self.assertEqual(denied.status_code, 403)

        # Em MP_SANDBOX_MODE=True simula aprovação + reembolso 7 dias localmente
        with self.settings(MP_SANDBOX_MODE=True):
            sim = self.client.post(
                "/api/v1/payments/sandbox/simulate-approve",
                data='{"plan_id": "quarterly", "preferred_due_day": 12}',
                content_type="application/json",
                **beta_headers,
            )
            self.assertEqual(sim.status_code, 200)
            sim_data = sim.json()
            self.assertTrue(sim_data["simulated"])
            self.assertEqual(sim_data["status"], "active")
            self.assertEqual(sim_data["plan_type"], "quarterly")
            self.assertEqual(sim_data["preferred_due_day"], 12)
            self.assertTrue(sim_data["refund_eligible"])

            ref = self.client.post(
                "/api/v1/payments/subscription/refund",
                data='{"request_refund": true}',
                content_type="application/json",
                **beta_headers,
            )
            self.assertEqual(ref.status_code, 200)
            self.assertEqual(ref.json()["status"], "refunded")
            self.assertFalse(ref.json()["is_premium"])
