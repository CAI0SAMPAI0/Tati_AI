import base64
from unittest.mock import MagicMock, patch

from django.core import mail
from django.test import TestCase, override_settings

from apps.notifications.services import (
    BrevoEmailService,
    EmailService,
    _html_to_plain_text,
    _normalize_smtp_host,
    _resolve_smtp_from_header,
)


class EmailSmtpAndFallbackTests(TestCase):
    def test_helpers_normalize_host_and_from_header(self):
        self.assertEqual(_normalize_smtp_host("://gmail.com"), "smtp.gmail.com")
        self.assertEqual(_normalize_smtp_host("gmail.com"), "smtp.gmail.com")
        self.assertEqual(_normalize_smtp_host('"smtp.gmail.com"'), "smtp.gmail.com")
        self.assertEqual(_normalize_smtp_host("smtp://smtp.gmail.com/"), "smtp.gmail.com")
        self.assertEqual(
            _resolve_smtp_from_header("Taty Hub", "tatyhubsystem@gmail.com"),
            "Taty Hub <tatyhubsystem@gmail.com>",
        )
        self.assertEqual(
            _resolve_smtp_from_header("Taty Hub <tatyhubsystem@gmail.com>", "tatyhubsystem@gmail.com"),
            "Taty Hub <tatyhubsystem@gmail.com>",
        )
        self.assertEqual(
            _resolve_smtp_from_header("other@example.com", "tatyhubsystem@gmail.com"),
            "Taty Hub <other@example.com>",
        )
        self.assertIn("Linha 1", _html_to_plain_text("<p>Linha 1</p><br><div>Linha 2</div>"))
        self.assertIs(EmailService, BrevoEmailService)

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
        EMAIL_HOST="smtp.gmail.com",
        EMAIL_PORT=587,
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
        EMAIL_HOST_USER="tatyhubsystem@gmail.com",
        EMAIL_HOST_PASSWORD="fake-app-password",
        DEFAULT_FROM_EMAIL="Taty Hub",
    )
    def test_gmail_smtp_primary_delivery_with_html_and_pdf_attachment(self):
        mail.outbox = []
        html = BrevoEmailService.build_standard_email_html(
            recipient_name="Caio Sampaio",
            title_header="Teste SMTP Gmail",
            subtitle_header="Taty's English Class",
            body_paragraphs=["Teste de entrega primária via Gmail SMTP."],
        )
        pdf_bytes = b"%PDF-1.4\n%fake-pdf\n"
        attachments = [
            {
                "name": "relatorio.pdf",
                "content": base64.b64encode(pdf_bytes).decode("ascii"),
            }
        ]

        with patch("apps.notifications.services.httpx.Client") as mock_http:
            result = BrevoEmailService.send_email_detailed(
                to_email="caio@example.com",
                subject="Assunto Teste",
                html_content=html,
                recipient_name="Caio Sampaio",
                attachments=attachments,
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["provider"], "Gmail SMTP")
        self.assertEqual(result["sender_email"], "Taty Hub <tatyhubsystem@gmail.com>")
        mock_http.assert_not_called()

        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["caio@example.com"])
        self.assertEqual(sent.from_email, "Taty Hub <tatyhubsystem@gmail.com>")
        self.assertEqual(sent.subject, "Assunto Teste")
        self.assertTrue(any(mime == "text/html" for _, mime in sent.alternatives))
        self.assertEqual(len(sent.attachments), 1)
        att_name, att_data, att_mime = sent.attachments[0]
        self.assertEqual(att_name, "relatorio.pdf")
        self.assertEqual(att_data, pdf_bytes)
        self.assertEqual(att_mime, "application/pdf")

    @override_settings(
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST="smtp.gmail.com",
        EMAIL_PORT=587,
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
        EMAIL_HOST_USER="tatyhubsystem@gmail.com",
        EMAIL_HOST_PASSWORD="fake-app-password",
        DEFAULT_FROM_EMAIL="Taty Hub",
    )
    def test_automatic_fallback_to_brevo_when_gmail_smtp_fails(self):
        mock_brevo_resp = MagicMock()
        mock_brevo_resp.status_code = 201
        mock_brevo_resp.text = '{"messageId": "brevo-fallback-123"}'

        mock_client = MagicMock()
        mock_client.__enter__.return_value.post.return_value = mock_brevo_resp

        with (
            patch(
                "django.core.mail.get_connection",
                side_effect=ConnectionRefusedError("SMTP timeout"),
            ),
            patch(
                "apps.notifications.services.get_brevo_api_key",
                return_value="xkeysib-test-brevo-fallback-key-123456",
            ),
            patch(
                "apps.notifications.services.get_verified_sender_email",
                return_value="verified@tatyhub.com",
            ),
            patch("apps.notifications.services.httpx.Client", return_value=mock_client),
        ):
            result = BrevoEmailService.send_email_detailed(
                to_email="caio@example.com",
                subject="Fallback Test",
                html_content="<p>Hello Fallback</p>",
                recipient_name="Caio",
            )

        self.assertTrue(result["success"])
        self.assertEqual(result["provider"], "Brevo")
        self.assertEqual(result["sender_email"], "verified@tatyhub.com")
        self.assertEqual(len(result["attempts"]), 2)
        self.assertEqual(result["attempts"][0]["provider"], "Gmail SMTP")
        self.assertIn("SMTP timeout", result["attempts"][0]["error"])
        self.assertEqual(result["attempts"][1]["provider"], "Brevo HTTP API (Fallback)")
        self.assertEqual(result["attempts"][1]["status_code"], 201)

    def test_unified_2fa_template_structure_across_email_types(self):
        # 1. Padrão genérico com alert + metadata
        std_html = BrevoEmailService.build_standard_email_html(
            recipient_name="Caio",
            title_header="Notificação Padrão",
            subtitle_header="Taty's English Class",
            body_paragraphs=["Parágrafo principal."],
            highlight_card_html='<div style="background: #f3f4f6; border-radius: 14px; padding: 18px;">Card</div>',
            action_url="https://tati-ai.vercel.app/home",
            action_label="Abrir App",
            alert_html="<strong>Atenção:</strong> alerta de segurança.",
            metadata_lines=["<strong>Conta:</strong> caio.sampaio"],
        )
        for token in (
            "border: 1px solid #e5e7eb",
            "border-radius: 16px",
            "background-color: #ffffff",
            "background: #fef2f2",
            "caio.sampaio",
            "Abrir App",
        ):
            self.assertIn(token, std_html)

        # 2. Relatório CEFR Leveling segue o mesmo padrão do card 2FA
        from apps.chat.leveling_service import LevelingService

        cefr_html = LevelingService.build_email_html(
            student_name="Caio Sampaio",
            new_level="B2",
            old_level="B1",
            scores={"A1": {"correct": 2, "total": 2}, "B2": {"correct": 2, "total": 2}},
            qa_list=[
                {
                    "index": 1,
                    "level": "B2",
                    "question": "Explain a complex idea in English.",
                    "user_answer": "I think remote work improves productivity.",
                    "is_correct": True,
                    "mistakes": [],
                    "corrections": [],
                    "feedback": "Very clear!",
                }
            ],
        )
        self.assertIn("border: 1px solid #e5e7eb", cefr_html)
        self.assertIn("border-radius: 16px", cefr_html)
        self.assertIn("background: #f3f4f6", cefr_html)
        self.assertIn("B2", cefr_html)
