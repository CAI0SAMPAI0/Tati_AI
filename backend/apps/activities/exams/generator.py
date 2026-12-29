import json
import logging
import os
import random
import uuid
from typing import Any, Dict, List, Optional
from django.conf import settings
from django.db import connection

from apps.authentication.models import User
from shared.prompt_manager import PromptManager
from ..models import CEFRReference
from .config import (
    CEFR_LEVEL_SPECS,
    CEFR_OFFICIAL_GUIDELINES_URL,
    DYNAMIC_THEMES,
    get_cefr_level_specs,
    get_dynamic_themes,
)
from .fallback_banks import FALLBACK_QUESTION_BANKS

logger = logging.getLogger(__name__)


class ExamGeneratorService:
    """
    Serviço gerador de exames trimestrais baseado nas diretrizes oficiais CEFR
    e nos arquivos pedagógicos já indexados no painel de administração.
    """

    @classmethod
    def _get_groq_client(cls):
        try:
            from apps.chat.services.audio import get_groq_keys
            from groq import Groq

            keys = get_groq_keys()
            if keys:
                return Groq(api_key=keys[0])
        except Exception as e:
            logger.warning(
                f"[ExamGeneratorService] Não foi possível instanciar Groq: {e}"
            )
        return None

    @staticmethod
    def _clean_activity_title(raw_title: str) -> str:
        """Limpa sufixos padronizados de títulos de atividades para uso no prompt em inglês."""
        if not raw_title:
            return ""
        import re as _re

        cleaned = _re.sub(
            r"\s*[–—-]\s*(A1|A2|B1\+?|B1-B2|B2|C1|C2).*$",
            "",
            str(raw_title),
            flags=_re.IGNORECASE,
        )
        return cleaned.strip()

    @classmethod
    def _fetch_level_activities(cls, level: str) -> Dict[str, List[str]]:
        """
        Coleta as atividades reais existentes na plataforma para o nível solicitado
        ESTRITAMENTE nas 4 áreas: grammar, vocabulary, listening e reading.
        Music, Flashcards, Simulations, Games e News NÃO entram.
        """
        lvl = (level or "A1").strip().upper()
        result: Dict[str, List[str]] = {
            "grammar": [],
            "vocabulary": [],
            "listening": [],
            "reading": [],
        }

        try:
            from ..services import ExternalContentService
            from ..services.grammar import GrammarService

            # 1. Grammar: GrammarService + Test-English + LiveWorksheets (estritamente Grammar..Reading)
            g_data = GrammarService.get_grammar(level=lvl)
            for t in g_data.get("topics", []):
                title = t.get("title", "")
                struct = t.get("key_structure", "")
                if title:
                    result["grammar"].append(f"{title} ({struct})" if struct else title)

            for cat in ("grammar", "vocabulary", "listening", "reading"):
                te_items = ExternalContentService.get_test_english_content(
                    lvl, cat
                ).get("items", [])
                if not te_items and lvl == "C2":
                    te_items = ExternalContentService.get_test_english_content(
                        "C1", cat
                    ).get("items", [])
                for it in te_items:
                    title = cls._clean_activity_title(it.get("title", ""))
                    if title and title not in result[cat]:
                        result[cat].append(title)

                lw_items = ExternalContentService.get_liveworksheets_content(
                    lvl, cat
                ).get("items", [])
                for it in lw_items:
                    title = cls._clean_activity_title(it.get("title", ""))
                    if title and title not in result[cat]:
                        result[cat].append(title)

        except Exception as e:
            logger.warning(
                f"[ExamGeneratorService] Erro ao carregar atividades do nível {lvl}: {e}"
            )

        return result

    @classmethod
    def _fetch_cefr_context(
        cls,
        level: str,
        sampled_activities: Optional[Dict[str, List[str]]] = None,
        student_foundation_text: str = "",
    ) -> str:
        """
        Combina as atividades concluídas pelo aluno no nível atual (extraídas via Playwright e salvas no banco,
        com exemplos reais de questões, respostas corretas, textos de Reading e Listening)
        com os documentos de referência CEFR do nível.
        """
        context_snippets = []
        lvl = (level or "A1").strip().upper()

        if student_foundation_text:
            context_snippets.append(student_foundation_text)

        if sampled_activities:
            context_snippets.append(
                f"Syllabus Activity Titles for Level {lvl} (strictly Grammar through Reading):"
            )
            if sampled_activities.get("grammar"):
                context_snippets.append(
                    f"- Level {lvl} Grammar Activities: {'; '.join(sampled_activities['grammar'])}"
                )
            if sampled_activities.get("vocabulary"):
                context_snippets.append(
                    f"- Level {lvl} Vocabulary Activities: {'; '.join(sampled_activities['vocabulary'])}"
                )
            if sampled_activities.get("listening"):
                context_snippets.append(
                    f"- Level {lvl} Listening Activities: {'; '.join(sampled_activities['listening'])}"
                )
            if sampled_activities.get("reading"):
                context_snippets.append(
                    f"- Level {lvl} Reading Activities: {'; '.join(sampled_activities['reading'])}"
                )

        try:
            refs = list(CEFRReference.objects.filter(cefr_level__iexact=lvl)[:3])
            if refs:
                ref_names = [r.filename for r in refs]
                context_snippets.append(
                    f"Official CEFR Reference Documents for level {lvl}: {', '.join(ref_names)}."
                )

                with connection.cursor() as cur:
                    cur.execute(
                        """
                        SELECT substring(content from 1 for 400)
                        FROM cefr_documents
                        WHERE source_file ILIKE %s
                           OR metadata->>'original_name' = ANY(%s)
                        LIMIT 3;
                        """,
                        [f"%{lvl}%", ref_names],
                    )
                    rows = cur.fetchall()
                    for r in rows:
                        if r and r[0]:
                            cleaned_snippet = r[0].replace("\n", " ").strip()
                            context_snippets.append(
                                f"- Pedagogical Reference Excerpt: {cleaned_snippet[:250]}"
                            )
        except Exception as e:
            logger.warning(f"[ExamGeneratorService] Erro ao buscar contexto CEFR: {e}")

        return "\n".join(context_snippets) if context_snippets else f"CEFR Level: {lvl}"

    @classmethod
    def generate_trimestral_questions(
        cls,
        level: str = "A1",
        num_questions: int = 10,
        username: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """
        Gera entre 8 e 15 questões balanceadas (Reading, Grammar, Vocabulary, Listening, Writing, Speaking)
        calibradas para o nível atual do aluno e baseadas nas atividades que o aluno JÁ FEZ
        (estritamente Grammar até Reading, extraídas via Playwright e salvas no banco).
        Music, Flashcards, Simulations, Games e News não entram.
        """
        num_questions = max(8, min(15, num_questions))
        lvl = (level or "A1").strip().upper()
        if lvl not in CEFR_LEVEL_SPECS:
            lvl = "A1"
        specs = CEFR_LEVEL_SPECS[lvl]

        # 1. Verifica e extrai via Playwright as atividades concluídas pelo aluno no nível atual (Grammar..Reading)
        student_foundation_text = ""
        student_titles_by_cat: Dict[str, List[str]] = {
            "grammar": [],
            "vocabulary": [],
            "listening": [],
            "reading": [],
        }
        try:
            from ..services.activity_scraper import ActivityPlaywrightScraper

            foundation = ActivityPlaywrightScraper.build_exam_prompt_foundation(
                username=username,
                level=lvl,
                scrape_missing=True,
            )
            student_foundation_text = foundation.get("prompt_context", "")
            for c_key, t_list in (foundation.get("titles_by_category") or {}).items():
                if c_key in student_titles_by_cat and t_list:
                    student_titles_by_cat[c_key] = [
                        cls._clean_activity_title(t) or t for t in t_list
                    ]
        except Exception as scrape_err:
            logger.warning(
                f"[ExamGeneratorService] Aviso ao construir base Playwright para {username} ({lvl}): {scrape_err}"
            )

        # 1.5 Incorpora atividades específicas da Trilha de Aprendizado do aluno para este exame
        if username:
            try:
                from apps.authentication.models import User

                trail_user = User.objects.filter(username=username).first()
                if trail_user and isinstance(trail_user.weekly_plan, dict):
                    trail_info = trail_user.weekly_plan.get("learning_trail") or {}
                    for ph in trail_info.get("phases", []):
                        if ph.get("status") in ("active", "completed"):
                            for st in ph.get("steps", []):
                                cat_step = (st.get("category") or "").lower()
                                title_step = st.get("title", "")
                                if title_step and cat_step in student_titles_by_cat:
                                    clean_t = (
                                        cls._clean_activity_title(title_step)
                                        or title_step
                                    )
                                    if clean_t not in student_titles_by_cat[cat_step]:
                                        student_titles_by_cat[cat_step].insert(
                                            0, clean_t
                                        )
            except Exception as trail_err:
                logger.warning(
                    f"[ExamGeneratorService] Aviso ao incorporar trilha de {username}: {trail_err}"
                )

        # 2. Complementa apenas com catálogo Grammar..Reading do nível se faltar alguma área
        all_activities = cls._fetch_level_activities(lvl)
        sampled_activities: Dict[str, List[str]] = {}
        for cat in ("grammar", "vocabulary", "listening", "reading"):
            if student_titles_by_cat[cat]:
                sampled_activities[cat] = student_titles_by_cat[cat][:5]
            else:
                items = all_activities.get(cat, [])
                sampled_activities[cat] = (
                    random.sample(items, k=min(4, len(items))) if items else []
                )

        cefr_context = cls._fetch_cefr_context(
            lvl,
            sampled_activities=sampled_activities,
            student_foundation_text=student_foundation_text,
        )

        # Combina as especificações CEFR com as atividades reais de cada modalidade do nível
        grammar_topics = specs["grammar_topics"]
        if sampled_activities["grammar"]:
            grammar_topics = f"{grammar_topics} | Platform {lvl} Grammar Activities: {', '.join(sampled_activities['grammar'])}"

        vocabulary_topics = specs["vocabulary_topics"]
        if sampled_activities["vocabulary"]:
            vocabulary_topics = f"{vocabulary_topics} | Platform {lvl} Vocabulary Activities: {', '.join(sampled_activities['vocabulary'])}"

        reading_descriptors = specs["reading_descriptors"]
        if sampled_activities["reading"]:
            reading_descriptors = f"{reading_descriptors} | Platform {lvl} Reading Activity Topics: {', '.join(sampled_activities['reading'])}"

        listening_descriptors = specs["listening_descriptors"]
        if sampled_activities["listening"]:
            listening_descriptors = f"{listening_descriptors} | Platform {lvl} Listening Activity Topics: {', '.join(sampled_activities['listening'])}"

        # Seleção de temas combinando as atividades de Reading/Listening/Vocabulary do nível + DYNAMIC_THEMES
        activity_theme_pool = (
            sampled_activities["reading"][:4]
            + sampled_activities["listening"][:4]
            + sampled_activities["vocabulary"][:3]
        )
        dynamic_sample = random.sample(DYNAMIC_THEMES, k=min(3, len(DYNAMIC_THEMES)))
        combined_themes = activity_theme_pool[:5] + dynamic_sample
        generation_salt = uuid.uuid4().hex[:8]

        prompt_kwargs = dict(
            lvl=lvl,
            level_name=specs["name"],
            cefr_context=cefr_context,
            reading_min_words=specs["reading_min_words"],
            reading_max_words=specs["reading_max_words"],
            reading_descriptors=reading_descriptors,
            listening_min_words=specs["listening_min_words"],
            listening_max_words=specs["listening_max_words"],
            listening_duration=specs["listening_duration"],
            listening_descriptors=listening_descriptors,
            speaking_min_seconds=specs["speaking_min_seconds"],
            speaking_max_seconds=specs["speaking_max_seconds"],
            speaking_limit_seconds=specs["speaking_limit_seconds"],
            speaking_descriptors=specs["speaking_descriptors"],
            grammar_topics=grammar_topics,
            vocabulary_topics=vocabulary_topics,
            writing_min_words=specs["writing_min_words"],
            writing_max_words=specs["writing_max_words"],
            selected_themes=", ".join(combined_themes),
            generation_salt=generation_salt,
            num_questions=num_questions,
        )

        system_prompt = PromptManager.get_prompt(
            "exam_generator_system",
            section="System Prompt",
            **prompt_kwargs,
        )

        user_prompt = PromptManager.get_prompt(
            "exam_generator_system",
            section="User Prompt",
            **prompt_kwargs,
        )

        # 1. Tenta via Gemini primeiro (janela de 1M tokens, sem limite de 8k TPM e alta velocidade)
        try:
            from apps.chat.services.audio import get_gemini_client
            from google import genai
            from google.genai import types

            client = get_gemini_client()
            if not client:
                gemini_key = (
                    getattr(settings, "GEMINI_API_KEY", None)
                    or os.getenv("GEMINI_API_KEY")
                    or os.getenv("GOOGLE_API_KEY")
                )
                if gemini_key:
                    client = genai.Client(api_key=gemini_key.strip())

            if client:
                for g_model in [
                    "gemini-3.1-flash-lite",
                    "gemini-3.8-flash",
                    "gemini-flash-latest",
                ]:
                    try:
                        response = client.models.generate_content(
                            model=g_model,
                            contents=f"{system_prompt}\n\n{user_prompt}",
                            config=types.GenerateContentConfig(
                                response_mime_type="application/json",
                                temperature=0.7,
                                http_options=types.HttpOptions(timeout=15000),
                            ),
                        )
                        if response and response.text:
                            parsed = json.loads(response.text)
                            questions = parsed.get("questions", [])
                            if questions and len(questions) >= 6:
                                logger.info(
                                    f"[ExamGeneratorService] Exame gerado via Gemini ({g_model}) para nível {lvl} com {len(questions)} questões."
                                )
                                return cls._normalize_questions(
                                    questions, num_questions, lvl
                                )
                    except Exception as gemini_try_err:
                        logger.warning(
                            f"[ExamGeneratorService] Falha no modelo Gemini {g_model}: {gemini_try_err}"
                        )
        except Exception as e:
            logger.warning(f"[ExamGeneratorService] Falha geral no Gemini: {e}")

        # 2. Tenta via Groq (com controle estrito de TPM para nunca estourar limite de 8k tokens)
        groq_client = cls._get_groq_client()
        groq_prompt_kwargs = dict(prompt_kwargs)
        if len(str(groq_prompt_kwargs.get("cefr_context") or "")) > 5500:
            groq_prompt_kwargs["cefr_context"] = str(
                groq_prompt_kwargs["cefr_context"]
            )[:5500]
        groq_system_prompt = PromptManager.get_prompt(
            "exam_generator_system",
            section="System Prompt",
            **groq_prompt_kwargs,
        )
        candidate_models = list(
            dict.fromkeys(
                [
                    getattr(settings, "GROQ_MODEL", "openai/gpt-oss-120b"),
                    "openai/gpt-oss-120b",
                    "openai/gpt-oss-20b",
                ]
            )
        )

        if groq_client:
            for model_name in candidate_models:
                try:
                    res = groq_client.chat.completions.create(
                        model=model_name,
                        messages=[
                            {"role": "system", "content": groq_system_prompt},
                            {"role": "user", "content": user_prompt},
                        ],
                        response_format={"type": "json_object"},
                        max_tokens=2800,
                        temperature=0.7,
                    )
                    raw_content = res.choices[0].message.content
                    if raw_content:
                        parsed = json.loads(raw_content)
                        questions = parsed.get("questions", [])
                        if questions and len(questions) >= 6:
                            logger.info(
                                f"[ExamGeneratorService] Exame gerado via Groq ({model_name}) para nível {lvl} com {len(questions)} questões."
                            )
                            return cls._normalize_questions(
                                questions, num_questions, lvl
                            )
                except Exception as e:
                    logger.warning(
                        f"[ExamGeneratorService] Falha no Groq com {model_name}: {e}"
                    )

        # 3. Fallback Pedagógico Calibrado por Nível (100% em Inglês e sem imagens)
        logger.info(
            f"[ExamGeneratorService] Utilizando fallback estruturado calibrado para o nível {lvl}."
        )
        return cls._generate_fallback_questions(lvl, num_questions)

    @classmethod
    def _normalize_questions(
        cls,
        questions: List[Dict[str, Any]],
        target_count: int,
        level: str,
    ) -> List[Dict[str, Any]]:
        """Garante IDs únicos, valida alternativas, remove imagens e assegura que correct_answer está em options."""
        specs = get_cefr_level_specs(level)
        normalized = []
        used_reading_texts = set()

        for idx, q in enumerate(questions[:target_count], start=1):
            q_id = f"q{idx}"
            q_type = str(q.get("type", "reading")).lower().strip()
            question_text = q.get("question", f"Question {idx}")
            options = q.get("options", [])
            correct = q.get("correct_answer", "")
            explanation = q.get("explanation", "Review the question context carefully.")
            reading_text = q.get("reading_text")
            audio_text = q.get("audio_text")

            # Garantir que textos de reading não se repitam
            if q_type == "reading" and reading_text:
                if reading_text in used_reading_texts:
                    # Encontra texto alternativo do banco de fallback do nível
                    fb_bank = FALLBACK_QUESTION_BANKS.get(
                        level.upper(), FALLBACK_QUESTION_BANKS["A1"]
                    )
                    for fb in fb_bank:
                        if (
                            fb.get("type") == "reading"
                            and fb.get("reading_text") not in used_reading_texts
                        ):
                            reading_text = fb.get("reading_text")
                            question_text = fb.get("question", question_text)
                            options = fb.get("options", options)
                            correct = fb.get("correct_answer", correct)
                            explanation = fb.get("explanation", explanation)
                            break
                used_reading_texts.add(reading_text)

            # Tratamento de options e gabarito por modalidade (multiple-choice vs writing vs speaking)
            if q_type == "writing":
                options = []
                correct = ""
            elif q_type == "speaking":
                if not isinstance(options, list) or len(options) == 0:
                    options = ["Record your voice response in English"]
                correct = options[0]
            else:
                if not isinstance(options, list) or len(options) < 4:
                    options = [
                        correct,
                        "Alternative B",
                        "Alternative C",
                        "Alternative D",
                    ]
                if correct not in options:
                    options[0] = correct
                # Garante que as alternativas sejam embaralhadas para que o gabarito
                # nunca fique previsivelmente fixado na primeira opção (Letra A)
                opts_shuffled = [str(opt) for opt in options]
                random.shuffle(opts_shuffled)
                options = opts_shuffled

            min_sec = (
                int(q.get("min_seconds") or specs["speaking_min_seconds"])
                if q_type == "speaking"
                else None
            )
            max_sec = (
                int(q.get("max_seconds") or specs["speaking_limit_seconds"])
                if q_type == "speaking"
                else None
            )
            min_w = (
                int(q.get("min_words") or specs["writing_min_words"])
                if q_type == "writing"
                else None
            )
            max_w = (
                int(q.get("max_words") or specs["writing_max_words"])
                if q_type == "writing"
                else None
            )

            normalized.append(
                {
                    "id": q_id,
                    "type": q_type,
                    "points": int(q.get("points", 10)),
                    "question": question_text,
                    "options": options if q_type not in ("speaking", "writing") else [],
                    "correct_answer": (
                        correct
                        if q_type not in ("speaking", "writing")
                        else ("" if q_type == "writing" else None)
                    ),
                    "explanation": explanation,
                    "reading_text": reading_text,
                    "audio_text": audio_text,
                    "audio_url": None,
                    "min_seconds": min_sec,
                    "max_seconds": max_sec,
                    "min_words": min_w,
                    "max_words": max_w,
                    "approval_status": q.get("approval_status") or "pending",
                    "admin_notes": q.get("admin_notes") or "",
                    "ai_updated": bool(q.get("ai_updated", False)),
                }
            )

        # Se vieram menos do que o total solicitado, complementa com fallback
        if len(normalized) < target_count:
            fallback_items = cls._generate_fallback_questions(
                level, target_count - len(normalized)
            )
            for f_item in fallback_items:
                f_item["id"] = f"q{len(normalized) + 1}"
                normalized.append(f_item)

        normalized = normalized[:target_count]

        # Garantir obrigatoriamente ao menos 1 questão de writing e 1 de speaking em todo exame
        lvl_key = (level or "A1").strip().upper()
        fb_bank = FALLBACK_QUESTION_BANKS.get(lvl_key, FALLBACK_QUESTION_BANKS["A1"])

        has_writing = any(q.get("type") == "writing" for q in normalized)
        if not has_writing and normalized:
            fb_writing = next(
                (q.copy() for q in fb_bank if q.get("type") == "writing"), None
            )
            if fb_writing:
                writing_item = {
                    "id": "q9",
                    "type": "writing",
                    "points": 10,
                    "question": fb_writing["question"],
                    "options": [],
                    "correct_answer": "",
                    "explanation": fb_writing.get(
                        "explanation", "Evaluated on CEFR written production criteria."
                    ),
                    "reading_text": None,
                    "audio_text": None,
                    "audio_url": None,
                    "min_seconds": None,
                    "max_seconds": None,
                    "min_words": int(
                        fb_writing.get("min_words") or specs["writing_min_words"]
                    ),
                    "max_words": int(
                        fb_writing.get("max_words") or specs["writing_max_words"]
                    ),
                }
                speaking_indices = [
                    i for i, q in enumerate(normalized) if q.get("type") == "speaking"
                ]
                if len(speaking_indices) >= 2:
                    normalized[speaking_indices[0]] = writing_item
                elif len(normalized) >= 2:
                    replace_idx = (
                        len(normalized) - 2
                        if normalized[-1].get("type") == "speaking"
                        else len(normalized) - 1
                    )
                    normalized[replace_idx] = writing_item
                else:
                    normalized[-1] = writing_item

        has_speaking = any(q.get("type") == "speaking" for q in normalized)
        if not has_speaking and len(normalized) >= 2:
            fb_speaking = next(
                (q.copy() for q in fb_bank if q.get("type") == "speaking"), None
            )
            if fb_speaking:
                speaking_item = {
                    "id": f"q{len(normalized)}",
                    "type": "speaking",
                    "points": 10,
                    "question": fb_speaking["question"],
                    "options": [],
                    "correct_answer": None,
                    "explanation": fb_speaking.get(
                        "explanation", "Evaluated on CEFR spoken production criteria."
                    ),
                    "reading_text": None,
                    "audio_text": None,
                    "audio_url": None,
                    "min_seconds": int(
                        fb_speaking.get("min_seconds") or specs["speaking_min_seconds"]
                    ),
                    "max_seconds": int(
                        fb_speaking.get("max_seconds")
                        or specs["speaking_limit_seconds"]
                    ),
                    "min_words": None,
                    "max_words": None,
                }
                replace_idx = (
                    len(normalized) - 1
                    if normalized[-1].get("type") != "writing"
                    else len(normalized) - 2
                )
                normalized[replace_idx] = speaking_item

        # Ordena para manter múltipla escolha primeiro, seguido de writing (q9) e speaking por último (q10)
        mc_items = [
            q for q in normalized if q.get("type") not in ("writing", "speaking")
        ]
        writing_items = [q for q in normalized if q.get("type") == "writing"]
        speaking_items = [q for q in normalized if q.get("type") == "speaking"]
        normalized = mc_items + writing_items + speaking_items

        # Re-indexa IDs sequenciais (q1..qN)
        for idx, item in enumerate(normalized, start=1):
            item["id"] = f"q{idx}"

        return normalized

    @classmethod
    def _generate_fallback_questions(
        cls, level: str, count: int
    ) -> List[Dict[str, Any]]:
        """Fallback pedagógico de alta qualidade 100% em inglês, calibrado por nível CEFR e sem imagens."""
        lvl = (level or "A1").strip().upper()
        if lvl not in FALLBACK_QUESTION_BANKS:
            lvl = "A1"
        raw_bank = [q.copy() for q in FALLBACK_QUESTION_BANKS[lvl]]
        mc_questions = [
            q for q in raw_bank if q.get("type") not in ("writing", "speaking")
        ]
        writing_questions = [q for q in raw_bank if q.get("type") == "writing"]
        speaking_questions = [q for q in raw_bank if q.get("type") == "speaking"]

        random.shuffle(mc_questions)
        specs = get_cefr_level_specs(lvl)

        if count >= 3 and (writing_questions or speaking_questions):
            mc_needed = max(
                0,
                count
                - (1 if writing_questions else 0)
                - (1 if speaking_questions else 0),
            )
            selected = [
                mc_questions[i % len(mc_questions)].copy() for i in range(mc_needed)
            ]
            if writing_questions:
                selected.append(writing_questions[0].copy())
            if speaking_questions:
                selected.append(speaking_questions[0].copy())
        else:
            random.shuffle(raw_bank)
            selected = [raw_bank[i % len(raw_bank)].copy() for i in range(count)]

        items = []
        for idx, t in enumerate(selected[:count]):
            t["id"] = f"q{idx + 1}"
            t["points"] = 10
            t["image_url"] = None
            if t.get("type") == "speaking":
                t["min_seconds"] = specs["speaking_min_seconds"]
                t["max_seconds"] = specs["speaking_limit_seconds"]
            elif t.get("type") == "writing":
                t["min_words"] = specs["writing_min_words"]
                t["max_words"] = specs["writing_max_words"]
                t["options"] = []
                t["correct_answer"] = ""
            else:
                # Embaralha as alternativas para que a resposta correta nunca fique sempre na mesma letra
                if isinstance(t.get("options"), list) and len(t["options"]) > 1:
                    opts_shuffled = list(t["options"])
                    random.shuffle(opts_shuffled)
                    t["options"] = opts_shuffled
            items.append(t)
        return items

    @classmethod
    def improve_single_question_with_ai(
        cls,
        level: str,
        question_obj: Dict[str, Any],
        suggestion: str,
        username: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Reescreve ou aprimora em tempo real uma única questão do exame conforme
        as instruções/sugestões enviadas pelo administrador no Dashboard,
        respeitando o nível CEFR do aluno, as atividades concluídas por ele (Grammar..Reading)
        e mantendo todos os campos voltados ao aluno 100% em inglês.
        """
        lvl = (level or "A1").strip().upper()
        if lvl not in CEFR_LEVEL_SPECS:
            lvl = "A1"
        specs = CEFR_LEVEL_SPECS[lvl]
        q_id = str(question_obj.get("id") or "q1")
        q_type = str(question_obj.get("type") or "grammar").lower().strip()

        student_context = ""
        try:
            from ..services.activity_scraper import ActivityPlaywrightScraper

            foundation = ActivityPlaywrightScraper.build_exam_prompt_foundation(
                username=username,
                level=lvl,
                scrape_missing=False,
            )
            student_context = foundation.get("prompt_context", "")[:2500]
        except Exception:
            pass

        system_msg = (
            "You are a senior CEFR English exam editor. Modify ONLY the provided exam question according to the "
            "administrator's improvement request (which may be written in Portuguese or English). "
            "EVERY STUDENT-FACING FIELD IN YOUR JSON OUTPUT MUST BE WRITTEN 100% IN NATURAL ENGLISH "
            "(never include Portuguese in question, reading_text, audio_text, options, correct_answer, or explanation). "
            "Return valid JSON only with a single updated question object."
        )

        user_msg = f"""Target CEFR Level: {lvl} ({specs['name']})
Question Modality (`type`): {q_type} (keep this exact type unless the admin explicitly asks to change it)
Reading limits (if type=reading): {specs['reading_min_words']} to {specs['reading_max_words']} words in `reading_text`
Listening limits (if type=listening): {specs['listening_min_words']} to {specs['listening_max_words']} words in `audio_text`
Writing limits (if type=writing): {specs['writing_min_words']} to {specs['writing_max_words']} words (`options` must be [], `correct_answer` must be "")
Speaking limits (if type=speaking): {specs['speaking_min_seconds']} to {specs['speaking_limit_seconds']} seconds (`options` must be ["Record your voice response in English"])

Student's Completed Level {lvl} Activities Context (Grammar through Reading ONLY):
{student_context or f"Standard CEFR {lvl} Grammar: {specs['grammar_topics']} | Vocabulary: {specs['vocabulary_topics']}"}

Current Question JSON:
{json.dumps(question_obj, ensure_ascii=False, indent=2)}

Administrator's Improvement / Change Request:
"{suggestion}"

Instructions:
1. Apply the administrator's requested changes accurately and immediately.
2. Keep difficulty strictly calibrated to CEFR {lvl}.
3. If multiple-choice (`reading`, `grammar`, `vocabulary`, `listening`), provide exactly 4 clear options in `options`, ensure `correct_answer` matches one option character-for-character, and include a concise English `explanation`.
4. Return ONLY a JSON object with keys: `id`, `type`, `points`, `question`, `options`, `correct_answer`, `explanation`, `reading_text`, `audio_text`, `min_words`, `max_words`, `min_seconds`, `max_seconds`."""

        updated_raw: Optional[Dict[str, Any]] = None

        # 1. Groq ultra-rápido (~1s) primeiro para edição em tempo real no Dashboard
        groq_client = cls._get_groq_client()
        if groq_client:
            for model_name in list(
                dict.fromkeys(
                    [
                        getattr(settings, "GROQ_MODEL", "openai/gpt-oss-120b"),
                        "openai/gpt-oss-120b",
                        "openai/gpt-oss-20b",
                    ]
                )
            ):
                try:
                    res = groq_client.chat.completions.create(
                        model=model_name,
                        messages=[
                            {"role": "system", "content": system_msg},
                            {"role": "user", "content": user_msg},
                        ],
                        response_format={"type": "json_object"},
                        max_tokens=1200,
                        temperature=0.5,
                    )
                    raw_txt = res.choices[0].message.content
                    if raw_txt:
                        parsed = json.loads(raw_txt.strip())
                        if isinstance(parsed, dict) and "question" in parsed:
                            updated_raw = parsed
                            break
                        if (
                            isinstance(parsed, dict)
                            and isinstance(parsed.get("questions"), list)
                            and parsed["questions"]
                        ):
                            updated_raw = parsed["questions"][0]
                            break
                except Exception as gr_err:
                    logger.warning(
                        f"[ExamGeneratorService] Groq improve_single_question ({model_name}) falhou: {gr_err}"
                    )

        # 2. Fallback Gemini real-time
        if not updated_raw:
            try:
                from apps.chat.services.audio import get_gemini_client
                from google import genai
                from google.genai import types

                client = get_gemini_client()
                if not client:
                    gemini_key = (
                        getattr(settings, "GEMINI_API_KEY", None)
                        or os.getenv("GEMINI_API_KEY")
                        or os.getenv("GOOGLE_API_KEY")
                    )
                    if gemini_key:
                        client = genai.Client(api_key=gemini_key.strip())

                if client:
                    for g_model in [
                        "gemini-3.8-flash",
                        "gemini-flash-latest",
                        "gemini-3.1-flash-lite",
                    ]:
                        try:
                            resp = client.models.generate_content(
                                model=g_model,
                                contents=f"{system_msg}\n\n{user_msg}",
                                config=types.GenerateContentConfig(
                                    response_mime_type="application/json",
                                    temperature=0.5,
                                    http_options=types.HttpOptions(timeout=12000),
                                ),
                            )
                            if resp and resp.text:
                                parsed = json.loads(resp.text.strip())
                                if isinstance(parsed, dict) and "question" in parsed:
                                    updated_raw = parsed
                                    break
                                if (
                                    isinstance(parsed, dict)
                                    and isinstance(parsed.get("questions"), list)
                                    and parsed["questions"]
                                ):
                                    updated_raw = parsed["questions"][0]
                                    break
                        except Exception as g_err:
                            logger.warning(
                                f"[ExamGeneratorService] Gemini improve_single_question ({g_model}) falhou: {g_err}"
                            )
            except Exception as e:
                logger.warning(
                    f"[ExamGeneratorService] Erro Gemini improve_single_question: {e}"
                )

        if not updated_raw:
            raise RuntimeError(
                "Não foi possível atualizar a questão com a IA no momento. Tente novamente em instantes."
            )

        new_type = str(updated_raw.get("type") or q_type).lower().strip()
        new_opts = (
            updated_raw.get("options")
            if isinstance(updated_raw.get("options"), list)
            else []
        )
        new_correct = str(updated_raw.get("correct_answer") or "").strip()

        if new_type == "writing":
            new_opts = []
            new_correct = ""
        elif new_type == "speaking":
            new_opts = []
            new_correct = None
        else:
            if len(new_opts) < 4:
                base_opts = question_obj.get("options") or [
                    "Option A",
                    "Option B",
                    "Option C",
                    "Option D",
                ]
                while len(new_opts) < 4:
                    cand = base_opts[len(new_opts) % len(base_opts)]
                    new_opts.append(
                        f"{cand}"
                        if cand not in new_opts
                        else f"Alternative {len(new_opts) + 1}"
                    )
            new_opts = [str(o).strip() for o in new_opts[:4]]
            if not new_correct:
                new_correct = new_opts[0]
            elif new_correct not in new_opts:
                new_opts[0] = new_correct
            random.shuffle(new_opts)

        return {
            "id": q_id,
            "type": new_type,
            "points": int(
                updated_raw.get("points") or question_obj.get("points") or 10
            ),
            "question": str(
                updated_raw.get("question") or question_obj.get("question") or ""
            ).strip(),
            "options": new_opts,
            "correct_answer": new_correct,
            "explanation": str(
                updated_raw.get("explanation") or question_obj.get("explanation") or ""
            ).strip(),
            "reading_text": (
                updated_raw.get("reading_text") if new_type == "reading" else None
            ),
            "audio_text": (
                updated_raw.get("audio_text") if new_type == "listening" else None
            ),
            "audio_url": None,
            "min_seconds": (
                int(updated_raw.get("min_seconds") or specs["speaking_min_seconds"])
                if new_type == "speaking"
                else None
            ),
            "max_seconds": (
                int(updated_raw.get("max_seconds") or specs["speaking_limit_seconds"])
                if new_type == "speaking"
                else None
            ),
            "min_words": (
                int(updated_raw.get("min_words") or specs["writing_min_words"])
                if new_type == "writing"
                else None
            ),
            "max_words": (
                int(updated_raw.get("max_words") or specs["writing_max_words"])
                if new_type == "writing"
                else None
            ),
            "approval_status": "pending",
            "admin_notes": suggestion,
            "ai_updated": True,
        }
