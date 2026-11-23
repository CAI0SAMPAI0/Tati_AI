import io
import os
import tempfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings

from apps.activities.models import CEFRReference, Module
from apps.authentication.models import User
from apps.chat.rag.embeddings import EmbeddingService
from apps.chat.rag.rag_service import RAGService
from apps.chat.rag.vector_store import VectorStore
from apps.dashboard.models import RagMaterial, RagMaterialSource
from apps.dashboard.rag_materials_service import RagMaterialsService


class RagMaterialsManagementTestCase(TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmpdir.cleanup)
        self.media_dir = self._tmpdir.name

        # Disable external HF Router & Redis network calls in unit tests for instant deterministic 384d embeddings
        self.env_patcher = patch.dict(os.environ, {"HF_TOKEN": "", "HUGGING_FACE_KEY": ""})
        self.env_patcher.start()
        self.addCleanup(self.env_patcher.stop)

        self.redis_patcher = patch("shared.ai_cache.AICache._get_redis", return_value=None)
        self.redis_patcher.start()
        self.addCleanup(self.redis_patcher.stop)

        # Isolated VectorStore & RAGService per test so disk state stays pristine
        with override_settings(MEDIA_ROOT=self.media_dir):
            self.vector_store = VectorStore(
                index_name="test_rag_materials",
                embedding_service=EmbeddingService(),
            )
            self.rag_service = RAGService(vector_store=self.vector_store)

        self.patcher = patch(
            "apps.dashboard.rag_materials_service._get_rag_service",
            return_value=self.rag_service,
        )
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

        self.teacher = User.objects.create_user(
            username="tatiana_rag_test",
            email="tatiana_rag@example.com",
            password="testpassword123",
            name="Teacher Tatiana",
            role="teacher",
        )

    def test_sync_discovers_foundational_vector_store_cefr_and_drive_with_privacy_guard(self):
        with override_settings(MEDIA_ROOT=self.media_dir):
            # Create CEFRReference + CEFR Module
            CEFRReference.objects.create(
                filename="Cambridge_B1_Grammar.pdf",
                storage_url="https://res.cloudinary.com/demo/raw/upload/cambridge_b1.pdf",
                cefr_level="B1",
                file_type="pdf",
                file_size=12345,
                chunks_indexed=14,
            )
            Module.objects.create(
                title="Travel Survival English",
                description="Essential airport and hotel expressions",
                level="A2",
                levels=["A2", "B1"],
                flashcards=[
                    {"front": "Boarding pass", "back": "Cartão de embarque", "explanation": "Document needed to enter the plane."}
                ],
            )

            # Create Drive mirror with an allowed doc AND a forbidden PESSOAIS folder
            drive_dir = os.path.join(self.media_dir, "drive_mirror")
            os.makedirs(os.path.join(drive_dir, "Grammar"), exist_ok=True)
            os.makedirs(os.path.join(drive_dir, "PESSOAIS"), exist_ok=True)
            with open(os.path.join(drive_dir, "Grammar", "conditionals.md"), "w", encoding="utf-8") as f:
                f.write("Zero, First, Second and Third Conditionals explained with real English examples for Brazilian learners.")
            with open(os.path.join(drive_dir, "PESSOAIS", "senhas.txt"), "w", encoding="utf-8") as f:
                f.write("PRIVATE SECRET DATA THAT MUST NEVER BE INDEXED")

            result = RagMaterialsService.sync_all(
                user=self.teacher,
                include_notion=False,
                include_drive=True,
                broadcast=False,
            )

            self.assertEqual(result["status"], "success")
            self.assertGreaterEqual(result["breakdown"]["vector_store"], 7)
            self.assertEqual(result["breakdown"]["cefr_references"], 1)
            self.assertEqual(result["breakdown"]["cefr_modules"], 1)
            self.assertEqual(result["breakdown"]["google_drive"], 1)

            # Privacy guard: PESSOAIS file must NEVER exist in DB or VectorStore
            self.assertFalse(RagMaterial.objects.filter(title__icontains="senhas").exists())
            self.assertFalse(any("PRIVATE SECRET DATA" in c.text for c in self.rag_service.vector_store.chunks))

            # Drive file was actually indexed into VectorStore
            drive_mat = RagMaterial.objects.get(source=RagMaterialSource.GOOGLE_DRIVE)
            self.assertGreater(drive_mat.chunk_count, 0)

            # Running sync a second time is idempotent (0 new duplicates)
            result2 = RagMaterialsService.sync_all(
                user=self.teacher,
                include_notion=False,
                include_drive=True,
                broadcast=False,
            )
            self.assertEqual(result2["imported_count"], 0)

    def test_create_upload_pause_resume_reindex_test_query_and_delete_lifecycle(self):
        with override_settings(MEDIA_ROOT=self.media_dir):
            # 1. Create via file upload (.md)
            md_bytes = (
                b"Teacher Tatiana Special Guide on Modal Verbs: "
                b"'Must' expresses strong obligation while 'Might' expresses possibility in English."
            )
            uploaded = SimpleUploadedFile("modal_verbs_guide.md", md_bytes, content_type="text/markdown")
            created = RagMaterialsService.create_material(
                title="Modal Verbs Complete Guide",
                source=RagMaterialSource.LOCAL_UPLOAD,
                uploaded_file=uploaded,
                cefr_level="B1",
                notes="Used in B1 speaking classes",
                created_by=self.teacher.username,
            )
            mat_id = created["id"]
            self.assertGreater(created["chunk_count"], 0)
            self.assertEqual(created["cefr_level"], "B1")
            self.assertGreater(self.rag_service.vector_store.count_chunks(material_id=mat_id), 0)

            # 2. Test live retrieval hits our new material
            qres = RagMaterialsService.test_query("Modal Verbs must might obligation")
            self.assertTrue(qres["has_materials"])
            self.assertTrue(any("Modal Verbs" in hit["title"] for hit in qres["results"]))

            # 3. Pause material -> chunks immediately removed from VectorStore
            paused = RagMaterialsService.update_material(mat_id, is_active=False)
            self.assertFalse(paused["is_active"])
            self.assertEqual(paused["chunk_count"], 0)
            self.assertEqual(self.rag_service.vector_store.count_chunks(material_id=mat_id), 0)

            # 4. Re-enable / re-index -> chunks restored cleanly
            resumed = RagMaterialsService.reindex_material(mat_id)
            self.assertTrue(resumed["is_active"])
            self.assertGreater(resumed["chunk_count"], 0)
            self.assertGreater(self.rag_service.vector_store.count_chunks(material_id=mat_id), 0)

            # 5. Privacy check on upload
            forbidden = SimpleUploadedFile("PESSOAIS_notes.txt", b"secret", content_type="text/plain")
            with self.assertRaises(ValueError):
                RagMaterialsService.create_material(
                    title="Private doc",
                    uploaded_file=forbidden,
                )

            # 6. Delete material -> DB row, local file AND vector chunks all purged
            local_path = RagMaterial.objects.get(id=mat_id).metadata_info["local_path"]
            self.assertTrue(os.path.exists(local_path))
            del_res = RagMaterialsService.delete_material(mat_id)
            self.assertTrue(del_res["success"])
            self.assertGreater(del_res["removed_chunks"], 0)
            self.assertFalse(RagMaterial.objects.filter(id=mat_id).exists())
            self.assertEqual(self.rag_service.vector_store.count_chunks(material_id=mat_id), 0)
            self.assertFalse(os.path.exists(local_path))

    def test_create_manual_text_note_and_edit_content_reindexes(self):
        with override_settings(MEDIA_ROOT=self.media_dir):
            created = RagMaterialsService.create_material(
                title="Pronunciation Tip: TH Sound",
                source=RagMaterialSource.CEFR,
                text_content="Place the tip of your tongue gently between your teeth for voiced and voiceless TH sounds like think and this.",
                cefr_level="A1",
            )
            mat_id = created["id"]
            self.assertGreater(created["chunk_count"], 0)

            updated = RagMaterialsService.update_material(
                mat_id,
                title="Pronunciation Tip: Voiced & Voiceless TH",
                text_content="Updated pronunciation guide for TH: think, thank, through (voiceless) vs this, that, breathe (voiced).",
            )
            self.assertEqual(updated["title"], "Pronunciation Tip: Voiced & Voiceless TH")
            self.assertGreater(updated["chunk_count"], 0)
            # Verify the vector store has the UPDATED text and NOT stale text
            chunks = [c for c in self.rag_service.vector_store.chunks if (c.metadata or {}).get("material_id") == mat_id]
            self.assertEqual(len(chunks), 1)
            self.assertIn("breathe (voiced)", chunks[0].text)

    def test_http_endpoints_list_sync_update_delete_and_test_query(self):
        import json
        from apps.authentication.security import create_access_token

        token = create_access_token({"sub": self.teacher.username})
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

        with override_settings(MEDIA_ROOT=self.media_dir):
            # 1. GET /dashboard/rag-materials auto-syncs foundational guides & caches cleanly
            resp = self.client.get("/dashboard/rag-materials", **headers)
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertGreaterEqual(data["total"], 7)
            self.assertIn("stats", data)

            # 2. Second GET hits cache with 200
            resp_cached = self.client.get("/dashboard/rag-materials", **headers)
            self.assertEqual(resp_cached.status_code, 200)
            self.assertEqual(resp_cached.json()["total"], data["total"])

            # 3. POST /dashboard/rag-materials (manual note)
            create_resp = self.client.post(
                "/dashboard/rag-materials",
                data={
                    "title": "Idioms for Business Calls",
                    "source": "LOCAL_UPLOAD",
                    "cefr_level": "B2",
                    "text_content": "Touch base means to briefly contact someone. Circle back means to return to a topic later.",
                },
                **headers,
            )
            self.assertEqual(create_resp.status_code, 200)
            mat_id = create_resp.json()["material"]["id"]

            # 4. POST /dashboard/rag-materials/test-query
            q_resp = self.client.post(
                "/dashboard/rag-materials/test-query",
                data=json.dumps({"query": "touch base circle back business", "top_k": 3}),
                content_type="application/json",
                **headers,
            )
            self.assertEqual(q_resp.status_code, 200)
            self.assertTrue(q_resp.json()["has_materials"])

            # 5. PUT /dashboard/rag-materials/{id}
            upd_resp = self.client.put(
                f"/dashboard/rag-materials/{mat_id}",
                data=json.dumps({"title": "Business Call Idioms B2", "is_active": False}),
                content_type="application/json",
                **headers,
            )
            self.assertEqual(upd_resp.status_code, 200)
            self.assertFalse(upd_resp.json()["material"]["is_active"])

            # 6. DELETE /dashboard/rag-materials/{id}
            del_resp = self.client.delete(f"/dashboard/rag-materials/{mat_id}", **headers)
            self.assertEqual(del_resp.status_code, 200)
            self.assertTrue(del_resp.json()["success"])

    def test_google_drive_streaming_sync_with_page_citations_and_privacy_guard(self):
        from apps.chat.rag.drive_ingest import PublicDriveCrawler
        from apps.chat.rag.models import DocumentChunk
        from apps.dashboard.models import RagChunk

        fake_entries = [
            {
                "id": "fld_grammar",
                "name": "Books and Grammars",
                "type": "folder",
                "extension": "",
                "url": "https://drive.google.com/drive/folders/fld_grammar",
                "is_forbidden": False,
                "is_media_only": False,
                "is_indexable": False,
                "recommended": True,
            },
            {
                "id": "fld_pessoais",
                "name": "PESSOAIS",
                "type": "folder",
                "extension": "",
                "url": "https://drive.google.com/drive/folders/fld_pessoais",
                "is_forbidden": True,
                "is_media_only": False,
                "is_indexable": False,
                "recommended": False,
            },
            {
                "id": "fld_audios",
                "name": "Audios Oxford",
                "type": "folder",
                "extension": "",
                "url": "https://drive.google.com/drive/folders/fld_audios",
                "is_forbidden": False,
                "is_media_only": True,
                "is_indexable": False,
                "recommended": False,
            },
        ]

        fake_discovered = [
            {
                "id": "file_giu_adv",
                "name": "English Grammar in Use - Advanced.pdf",
                "extension": ".pdf",
                "url": "https://drive.google.com/file/d/file_giu_adv/view",
                "folder_path": "Books and Grammars / Grammar in Use",
                "relative_path": "Books and Grammars/Grammar in Use/English Grammar in Use - Advanced.pdf",
            }
        ]

        tmp_pdf_path = os.path.join(self.media_dir, "fake_drive.pdf")
        with open(tmp_pdf_path, "wb") as f:
            f.write(b"%PDF-1.4 fake content")

        fake_chunks = [
            DocumentChunk(
                id="giu_p42_0",
                text="Unit 42: Passive voice with reporting verbs such as 'is believed to' and 'is thought to have'.",
                source="gdrive:file_giu_adv",
                title="English Grammar in Use - Advanced",
                doc_type="pdf",
                page=42,
            )
        ]

        with override_settings(MEDIA_ROOT=self.media_dir):
            with patch.object(PublicDriveCrawler, "list_folder_entries", return_value=fake_entries):
                # Even if caller attempts to pass PESSOAIS folder id, it is strictly rejected
                res_folders = RagMaterialsService.list_drive_subfolders(
                    folder_url_or_id="https://drive.google.com/drive/folders/11V1PBdnTc51UC2giYb8kUwKuzgpodlMY?usp=sharing",
                    save_selection=["fld_grammar", "fld_pessoais"],
                )
                self.assertEqual(res_folders["selected_folder_ids"], ["fld_grammar"])
                self.assertEqual(res_folders["blocked_count"], 1)

            with (
                patch.object(PublicDriveCrawler, "discover_indexable_files", return_value=fake_discovered),
                patch.object(PublicDriveCrawler, "download_file_to_temp", return_value=(tmp_pdf_path, 6547346)),
                patch("apps.chat.rag.ingestion.DocumentIngestion.ingest_file", return_value=fake_chunks),
            ):
                sync_res = RagMaterialsService.run_drive_sync(
                    selected_folder_ids=["fld_grammar"],
                    max_files=10,
                )
                self.assertEqual(sync_res["status"], "completed")
                self.assertEqual(sync_res["indexed_files"], 1)
                self.assertEqual(sync_res["total_chunks_added"], 1)
                # Temp file MUST be deleted immediately after streaming extraction (0 disk bloat)
                self.assertFalse(os.path.exists(tmp_pdf_path))

                # Material & RagChunk persisted with exact page=42
                mat = RagMaterial.objects.get(source_identifier="gdrive:file_giu_adv")
                self.assertEqual(mat.source, RagMaterialSource.GOOGLE_DRIVE)
                self.assertEqual(mat.chunk_count, 1)
                self.assertEqual(RagChunk.objects.filter(material=mat, page=42).count(), 1)

                # Test RAG Query finds the Drive PDF and returns exact PDF page 42 citation!
                qres = RagMaterialsService.test_query("passive voice reporting verbs believed thought")
                self.assertTrue(qres["has_materials"])
                hit = next((h for h in qres["results"] if "English Grammar in Use" in h["title"]), None)
                self.assertIsNotNone(hit)
                self.assertEqual(hit["page"], 42)
                self.assertIn("pág. 42", hit["citation"])

                # Pausing Drive material hides it from search WITHOUT deleting its RagChunk rows!
                RagMaterialsService.update_material(str(mat.id), is_active=False)
                self.assertEqual(RagChunk.objects.filter(material=mat).count(), 1)
                qres_paused = RagMaterialsService.test_query("passive voice reporting verbs believed thought")
                self.assertFalse(any("English Grammar in Use" in h["title"] for h in qres_paused["results"]))

                # Re-enabling makes page 42 searchable immediately again!
                RagMaterialsService.update_material(str(mat.id), is_active=True)
                qres_resumed = RagMaterialsService.test_query("passive voice reporting verbs believed thought")
                self.assertTrue(any(h["page"] == 42 for h in qres_resumed["results"]))
