import os
import subprocess
import tempfile
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase

from apps.activities.tasks import _should_offload_hub_to_colab
from shared.colab_runner import (
    COLAB_LOCK_KEY,
    ColabRunner,
    ColabUnavailableError,
    get_colab_script_path,
)


class ColabRunnerTests(SimpleTestCase):
    def setUp(self):
        cache.delete(COLAB_LOCK_KEY)

    def tearDown(self):
        cache.delete(COLAB_LOCK_KEY)

    def test_disabled_by_default(self):
        with patch.dict(os.environ, {"COLAB_CLI_ENABLED": "false"}, clear=False):
            self.assertFalse(ColabRunner.is_available())

    def test_enabled_without_binary_returns_false(self):
        with patch.dict(os.environ, {"COLAB_CLI_ENABLED": "true"}, clear=False):
            with patch("shared.colab_runner.shutil.which", return_value=None):
                self.assertFalse(ColabRunner.is_available())

    def test_ephemeral_job_happy_path_cpu_high_mem_and_teardown(self):
        with tempfile.TemporaryDirectory() as tmp:
            script_file = os.path.join(tmp, "job.py")
            input_file = os.path.join(tmp, "input.pdf")
            output_file = os.path.join(tmp, "out.tar.gz")
            with open(script_file, "w", encoding="utf-8") as f:
                f.write("print('ok')")
            with open(input_file, "wb") as f:
                f.write(b"%PDF-1.4 sample")

            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                if "download" in cmd:
                    with open(output_file, "wb") as out_f:
                        out_f.write(b"bundle-bytes")
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

            with patch.dict(
                os.environ,
                {"COLAB_CLI_ENABLED": "true", "COLAB_AUTH_MODE": "", "GOOGLE_APPLICATION_CREDENTIALS": ""},
                clear=False,
            ):
                with patch("shared.colab_runner.shutil.which", return_value="/usr/local/bin/colab"):
                    with patch("shared.colab_runner.subprocess.run", side_effect=fake_run):
                        res = ColabRunner.run_ephemeral_job(
                            job_name="hub-test",
                            script_path=script_file,
                            uploads={input_file: "/content/source.pdf"},
                            remote_output_path="/content/hub_output.tar.gz",
                            local_output_path=output_file,
                            gpu=None,
                            high_mem=True,
                        )

            self.assertEqual(res.accelerator, "CPU:high-mem")
            self.assertTrue(os.path.exists(res.output_path))
            # Verifica ciclo completo: new --high-mem -> upload -> exec -> download -> stop
            subcommands = [c[1] for c in calls]
            self.assertEqual(subcommands, ["new", "upload", "exec", "download", "stop"])
            self.assertIn("--high-mem", calls[0])
            self.assertNotIn("--gpu", calls[0])
            # Lock deve estar liberado ao final
            self.assertIsNone(cache.get(COLAB_LOCK_KEY))

    def test_gpu_job_stops_vm_even_on_exec_timeout_and_alerts_telegram(self):
        with tempfile.TemporaryDirectory() as tmp:
            script_file = os.path.join(tmp, "cefr.py")
            input_file = os.path.join(tmp, "book.pdf")
            output_file = os.path.join(tmp, "cefr_chunks.json")
            with open(script_file, "w", encoding="utf-8") as f:
                f.write("print('ocr')")
            with open(input_file, "wb") as f:
                f.write(b"%PDF-1.4 scanned")

            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                if cmd[1] == "exec":
                    raise subprocess.TimeoutExpired(cmd=cmd, timeout=10)
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

            with patch.dict(
                os.environ,
                {"COLAB_CLI_ENABLED": "true", "COLAB_AUTH_MODE": "", "GOOGLE_APPLICATION_CREDENTIALS": ""},
                clear=False,
            ):
                with patch("shared.colab_runner.shutil.which", return_value="/usr/local/bin/colab"):
                    with patch("shared.colab_runner.subprocess.run", side_effect=fake_run):
                        with patch("shared.colab_runner.send_colab_telegram_alert") as mock_alert:
                            with self.assertRaises(ColabUnavailableError):
                                ColabRunner.run_ephemeral_job(
                                    job_name="cefr-ocr",
                                    script_path=script_file,
                                    uploads={input_file: "/content/cefr_source.pdf"},
                                    remote_output_path="/content/cefr_chunks.json",
                                    local_output_path=output_file,
                                    gpu="T4",
                                    high_mem=True,
                                    timeout_sec=10,
                                )

            # Garante que `colab stop` FOI chamado no finally mesmo após timeout!
            self.assertEqual([c[1] for c in calls], ["new", "upload", "exec", "stop"])
            self.assertIn("--gpu", calls[0])
            self.assertIn("T4", calls[0])
            mock_alert.assert_called_once()
            self.assertIsNone(cache.get(COLAB_LOCK_KEY))

    def test_auth_error_detected_and_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            script_file = os.path.join(tmp, "job.py")
            with open(script_file, "w", encoding="utf-8") as f:
                f.write("print(1)")

            def fake_run(cmd, **kwargs):
                return subprocess.CompletedProcess(
                    cmd, 1, stdout="", stderr="Error 401: Not authenticated. Login required."
                )

            with patch.dict(
                os.environ,
                {"COLAB_CLI_ENABLED": "true", "COLAB_AUTH_MODE": "", "GOOGLE_APPLICATION_CREDENTIALS": ""},
                clear=False,
            ):
                with patch("shared.colab_runner.shutil.which", return_value="/usr/local/bin/colab"):
                    with patch("shared.colab_runner.subprocess.run", side_effect=fake_run):
                        with patch("shared.colab_runner.send_colab_telegram_alert") as mock_alert:
                            with self.assertRaises(ColabUnavailableError) as ctx:
                                ColabRunner.run_ephemeral_job(
                                    job_name="hub-render",
                                    script_path=script_file,
                                    uploads={},
                                    remote_output_path="/content/x",
                                    local_output_path=os.path.join(tmp, "x"),
                                )
            self.assertTrue(ctx.exception.is_auth_or_quota)
            mock_alert.assert_called_once()
            self.assertIn("autenticação/cota", mock_alert.call_args[0][0])

    def test_hub_offload_routing_thresholds(self):
        with tempfile.TemporaryDirectory() as tmp:
            small_pdf = os.path.join(tmp, "small.pdf")
            docx_file = os.path.join(tmp, "slides.pptx")
            with open(small_pdf, "wb") as f:
                f.write(b"x" * 1024)
            with open(docx_file, "wb") as f:
                f.write(b"x" * 1024)

            with patch("shared.colab_runner.ColabRunner.is_available", return_value=True):
                with patch("apps.activities.tasks.hub_sync._count_pdf_pages_fast", return_value=5):
                    use_colab, pages, _ = _should_offload_hub_to_colab(small_pdf, ".pdf")
                    self.assertFalse(use_colab)
                    self.assertEqual(pages, 5)

                with patch("apps.activities.tasks.hub_sync._count_pdf_pages_fast", return_value=42):
                    use_colab, pages, _ = _should_offload_hub_to_colab(small_pdf, ".pdf")
                    self.assertTrue(use_colab)
                    self.assertEqual(pages, 42)

                # DOCX / PPTX sempre vão para o Colab quando habilitado (evita LibreOffice na VPS)
                use_colab_pptx, _, _ = _should_offload_hub_to_colab(docx_file, ".pptx")
                self.assertTrue(use_colab_pptx)

    def test_bundled_colab_job_scripts_exist(self):
        self.assertTrue(os.path.isfile(get_colab_script_path("hub_render_job.py")))
        self.assertTrue(os.path.isfile(get_colab_script_path("cefr_extract_job.py")))
        self.assertTrue(os.path.isfile(get_colab_script_path("cefr_embed_job.py")))
        self.assertTrue(os.path.isfile(get_colab_script_path("flashcard_images_job.py")))

    def test_embedding_service_uses_384d_bge_small_default_and_pgvector_format(self):
        from apps.chat.rag.embeddings import EmbeddingService

        svc = EmbeddingService()
        self.assertEqual(svc.model_name, "BAAI/bge-small-en-v1.5")
        with patch.dict(os.environ, {"HF_TOKEN": "", "HUGGING_FACE_KEY": ""}, clear=False):
            vec = svc.get_embedding("boarding pass at the airport gate")
        self.assertEqual(len(vec), 384)
        norm = sum(x * x for x in vec) ** 0.5
        self.assertAlmostEqual(norm, 1.0, places=3)
        lit = EmbeddingService.format_pgvector(vec[:3])
        self.assertTrue(lit.startswith("[") and lit.endswith("]"))
        self.assertEqual(lit.count(","), 2)

    def test_watermark_fast_cache_returns_valid_webp(self):
        import io
        from PIL import Image
        from apps.activities.services.secure_documents import (
            apply_watermark,
            apply_watermark_cached,
            _WM_MASK_CACHE,
        )

        buf = io.BytesIO()
        Image.new("RGB", (600, 800), (255, 255, 255)).save(buf, format="WEBP", quality=75)
        raw = buf.getvalue()

        out1 = apply_watermark(raw, "student@tati.ai")
        self.assertTrue(out1[:4] == b"RIFF")
        self.assertIn(("student@tati.ai", 600, 800), _WM_MASK_CACHE)

        out2 = apply_watermark_cached(
            raw, "student@tati.ai", content_id="test-doc-wm", page_index=1
        )
        out3 = apply_watermark_cached(
            raw, "student@tati.ai", content_id="test-doc-wm", page_index=1
        )
        self.assertEqual(out2, out3)

    def test_build_didactic_flashcard_prompt_guards_food_from_medical(self):
        from types import SimpleNamespace
        from apps.activities.tasks import _build_didactic_flashcard_prompt

        food_card = SimpleNamespace(front="Healthy diet", back="Dieta saudável", topic="Nutrition")
        prompt = _build_didactic_flashcard_prompt(food_card)
        self.assertIn("no medical equipment", prompt.lower())
        self.assertIn("no text", prompt.lower())

        gen_card = SimpleNamespace(front="Boarding pass", back="", topic="Travel")
        prompt2 = _build_didactic_flashcard_prompt(gen_card)
        self.assertIn("boarding pass", prompt2.lower())
        self.assertIn("strictly no text", prompt2.lower())

    def test_ai_metrics_summary_and_prometheus_format(self):
        from shared.ai_metrics import (
            AI_METRICS_INDEX_KEY,
            get_ai_metrics_summary,
            record_ai_call,
            render_prometheus_metrics,
        )

        cache.delete(AI_METRICS_INDEX_KEY)
        record_ai_call(
            feature="chat_quick_reply",
            provider="groq",
            model="openai/gpt-oss-120b",
            latency_ms=320.5,
            input_tokens=100,
            output_tokens=50,
            ok=True,
        )
        summary = get_ai_metrics_summary()
        self.assertGreaterEqual(summary["total_calls"], 1)
        self.assertGreaterEqual(summary["total_tokens"], 150)

        prom_text = render_prometheus_metrics()
        self.assertIn("tati_ai_llm_calls_total", prom_text)
        self.assertIn("tati_ai_colab_available", prom_text)
        self.assertIn("tati_ai_backup_last_success_timestamp", prom_text)

    def test_backup_status_roundtrip(self):
        from shared.backup_drive import read_backup_status, write_backup_status

        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {"MEDIA_ROOT": tmp}, clear=False):
                with self.settings(MEDIA_ROOT=tmp):
                    write_backup_status(
                        {
                            "status": "ok",
                            "drive_uploaded": True,
                            "db_size_bytes": 4096,
                            "completed_at_ts": 1795200000,
                        }
                    )
                    st = read_backup_status()
                    self.assertEqual(st["status"], "ok")
                    self.assertTrue(st["drive_uploaded"])
                    self.assertEqual(st["db_size_bytes"], 4096)

    def test_custom_colab_prompt_and_manual_batch_task(self):
        import io
        import tarfile
        from PIL import Image
        from apps.activities.tasks import (
            _build_custom_colab_prompt,
            generate_custom_flashcard_images_colab_task,
        )

        p_custom = _build_custom_colab_prompt(custom_prompt="A smiling barista handing a cappuccino", front="Barista")
        self.assertIn("smiling barista", p_custom)
        self.assertIn("strictly no text", p_custom.lower())

        buf = io.BytesIO()
        Image.new("RGB", (64, 64), (100, 180, 220)).save(buf, format="WEBP", quality=75)
        webp_bytes = buf.getvalue()

        def fake_colab_job(**kwargs):
            import json as _json
            prompts_path = next(iter(kwargs["uploads"].keys()))
            with open(prompts_path, "r", encoding="utf-8") as f:
                data = _json.load(f)
            out_tar = kwargs["local_output_path"]
            with tarfile.open(out_tar, "w:gz") as tar:
                for it in data["items"]:
                    info = tarfile.TarInfo(name=f"{it['id']}.webp")
                    info.size = len(webp_bytes)
                    tar.addfile(info, io.BytesIO(webp_bytes))
            return MagicMock()

        job_id = "manualjob12345"
        with tempfile.TemporaryDirectory() as tmp:
            with self.settings(MEDIA_ROOT=tmp):
                with patch("shared.colab_runner.ColabRunner.is_available", return_value=True):
                    with patch("shared.colab_runner.ColabRunner.run_ephemeral_job", side_effect=fake_colab_job):
                        with patch.dict(os.environ, {"CLOUDINARY_URL": "", "CLOUDINARY_CLOUD_NAME": "", "API_URL": "https://api.test"}, clear=False):
                            res = generate_custom_flashcard_images_colab_task(
                                job_id=job_id,
                                items=[
                                    {"key": "0", "prompt": "Red London double-decker bus", "front": "Bus"},
                                    {"key": "1", "prompt": "", "front": "Airport"},
                                ],
                            )
            self.assertTrue(res["success"])
            self.assertEqual(res["updated"], 2)
            cached = cache.get(f"tati:colab:fc_img_job:{job_id}")
            self.assertEqual(cached["status"], "ready")
            self.assertTrue(cached["results"]["0"].startswith("https://api.test/media/flashcard_images/"))
            self.assertTrue(cached["results"]["1"].startswith("https://api.test/media/flashcard_images/"))

    def test_adc_auth_mode_passes_global_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            script_file = os.path.join(tmp, "job.py")
            output_file = os.path.join(tmp, "out.tar.gz")
            with open(script_file, "w", encoding="utf-8") as f:
                f.write("print('ok')")

            calls = []

            def fake_run(cmd, **kwargs):
                calls.append(cmd)
                if "download" in cmd:
                    with open(output_file, "wb") as out_f:
                        out_f.write(b"ok")
                return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

            with patch.dict(
                os.environ,
                {"COLAB_CLI_ENABLED": "true", "COLAB_AUTH_MODE": "adc"},
                clear=False,
            ):
                with patch("shared.colab_runner.shutil.which", return_value="/usr/local/bin/colab"):
                    with patch("shared.colab_runner.subprocess.run", side_effect=fake_run):
                        ColabRunner.run_ephemeral_job(
                            job_name="adc-test",
                            script_path=script_file,
                            uploads={},
                            remote_output_path="/content/out.tar.gz",
                            local_output_path=output_file,
                        )

            self.assertEqual(len(calls), 4)  # new, exec, download, stop
            for cmd in calls:
                self.assertEqual(cmd[1:3], ["--auth", "adc"])
            self.assertEqual([c[3] for c in calls], ["new", "exec", "download", "stop"])
