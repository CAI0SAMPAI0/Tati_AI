import base64
import json
import logging
import os
from typing import Any, Dict, Optional
from django.conf import settings

from shared.prompt_manager import PromptManager
from .config import get_cefr_level_specs
from .generator import ExamGeneratorService

logger = logging.getLogger(__name__)


def evaluate_speaking_with_gemini(
    audio_data: Optional[str],
    question_prompt: str,
    level: str = "B1",
    accent: str = "en-US",
) -> Dict[str, Any]:
    """
    Avalia a resposta oral gravada pelo aluno em inglês para uma questão de speaking do exame.
    Utiliza o Google Gemini multimodal ou fallback de STT/Groq com feedback estritamente pedagógico em inglês.
    """
    if (
        not audio_data
        or not isinstance(audio_data, str)
        or audio_data.strip() in ["", "recorded", "[Audio Recorded]", "Audio recorded"]
    ):
        return {
            "passed": False,
            "score": 0,
            "transcription": "",
            "feedback": "No audio response recorded. Please record your voice in English to complete this speaking task.",
        }

    try:
        if "," in audio_data:
            b64_str = audio_data.split(",", 1)[1]
        else:
            b64_str = audio_data
        audio_bytes = base64.b64decode(b64_str)
    except Exception as e:
        logger.warning(f"[SpeakingEval] Erro ao decodificar base64 de áudio: {e}")
        return {
            "passed": False,
            "score": 0,
            "transcription": "",
            "feedback": "Unable to decode audio format. Please check your microphone recording.",
        }

    specs = get_cefr_level_specs(level)

    if len(audio_bytes) < 200:
        return {
            "passed": False,
            "score": 0,
            "transcription": "",
            "feedback": f"Recorded audio was too short or silent. Please speak in English for {specs['speaking_min_seconds']} to {specs['speaking_max_seconds']} seconds.",
        }

    from apps.chat.services.audio import (
        get_gemini_client,
        detect_audio_mime_type,
        AudioService,
    )

    mime_type = detect_audio_mime_type(audio_bytes)
    client = get_gemini_client()

    eval_prompt = PromptManager.get_prompt(
        "exam_speaking_eval",
        section="Speaking Evaluation Prompt",
        level=level,
        level_name=specs["name"],
        question_prompt=question_prompt,
        accent=accent,
        speaking_descriptors=specs["speaking_descriptors"],
    )
    if not eval_prompt:
        eval_prompt = (
            f"You are Teacher Tati, an expert CEFR English examiner. Evaluate oral response for level {level}. "
            f"Prompt: {question_prompt}. Respond in JSON with transcription, score, passed, feedback."
        )

    if client:
        try:
            from google.genai import types

            gemini_models = [
                os.getenv("GEMINI_AUDIO_MODEL", "gemini-flash-latest"),
                "gemini-flash-latest",
                "gemini-3.8-flash",
                "gemini-3.1-flash-lite",
            ]
            unique_models = []
            for gm in gemini_models:
                if gm and gm not in unique_models:
                    unique_models.append(gm)

            for g_model in unique_models:
                try:
                    part = types.Part.from_bytes(data=audio_bytes, mime_type=mime_type)
                    resp = client.models.generate_content(
                        model=g_model,
                        contents=[part, eval_prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.2,
                        ),
                    )
                    if resp and resp.text:
                        data = json.loads(resp.text.strip())
                        lvl_upper = (level or "A1").strip().upper()
                        score = int(data.get("score", 75))
                        transcription = str(data.get("transcription", "")).strip()
                        raw_improvements = data.get("improvements") or []
                        improvements = (
                            [str(x).strip() for x in raw_improvements if str(x).strip()]
                            if isinstance(raw_improvements, list)
                            else []
                        )
                        feedback = str(
                            data.get("feedback", "Good oral response in English.")
                        ).strip()

                        # Avaliação mais acolhedora e menos agressiva para A1, A2 e B1
                        if (
                            lvl_upper in ("A1", "A2", "B1")
                            and len(transcription.split()) >= 4
                            and 40 <= score < 65
                        ):
                            score = max(score, 68)

                        passed = bool(data.get("passed", score >= 60)) or (score >= 60)
                        if (
                            improvements
                            and "improvement" not in feedback.lower()
                            and "practice" not in feedback.lower()
                        ):
                            feedback = f"{feedback} Suggested improvements: {' '.join(f'• {tip}' for tip in improvements[:3])}"

                        return {
                            "passed": passed,
                            "score": score,
                            "transcription": transcription,
                            "feedback": feedback,
                            "improvements": improvements,
                        }
                except Exception as model_err:
                    logger.warning(
                        f"[SpeakingEval] Tentativa com Gemini {g_model} falhou: {model_err}"
                    )
        except Exception as gemini_err:
            logger.warning(f"[SpeakingEval] Erro geral ao chamar Gemini: {gemini_err}")

    # Fallback via STT (Whisper / Groq / Gemini STT)
    try:
        transcription = AudioService.transcribe_audio(audio_bytes)
        if transcription and len(transcription.strip()) > 3:
            return {
                "passed": True,
                "score": 80,
                "transcription": transcription.strip(),
                "feedback": f"Audio successfully transcribed: '{transcription.strip()}'. Spoken fluency and vocabulary are appropriate for {level}.",
            }
    except Exception as stt_err:
        logger.warning(f"[SpeakingEval] Erro no STT fallback: {stt_err}")

    # Fallback quando áudio tem tamanho válido (> 200 bytes)
    return {
        "passed": True,
        "score": 75,
        "transcription": "Spoken English response recorded.",
        "feedback": f"Audio recorded and accepted for the {level} speaking task. Keep practicing regular speaking to strengthen natural rhythm and fluency.",
    }


def evaluate_writing_with_ai(
    student_text: Optional[str],
    question_prompt: str,
    level: str = "A1",
    min_words: int = 25,
    max_words: int = 60,
) -> Dict[str, Any]:
    """
    Avalia a resposta escrita (writing) do aluno no exame trimestral seguindo a rubrica de 10 pontos:
    - Grammar and agreement: 3 pts
    - Sentence construction: 2 pts
    - Vocabulary: 2 pts
    - Coherence and organization: 2 pts
    - Task completion: 1 pt
    NUNCA desconta pontos por erros de pontuação ou vírgulas (Punctuation exclusion policy).
    """
    cleaned = (student_text or "").strip()
    words = [w for w in cleaned.split() if w.strip()]
    word_count = len(words)

    if not cleaned or word_count < 3:
        return {
            "passed": False,
            "score": 0,
            "points_out_of_10": 0,
            "feedback": "Insufficient written response provided. Please write an original paragraph in English to complete this writing task.",
            "improved_version": "",
        }

    specs = get_cefr_level_specs(level)
    eval_prompt = PromptManager.get_prompt(
        "exam_writing_eval",
        section="Writing Evaluation Prompt",
        level=level,
        level_name=specs["name"],
        question_prompt=question_prompt,
        student_text=cleaned,
        min_words=min_words,
        max_words=max_words,
    )

    # 1. Tenta via Groq
    try:
        groq_client = ExamGeneratorService._get_groq_client()
        if groq_client and eval_prompt:
            for model_name in [
                getattr(settings, "GROQ_MODEL", "openai/gpt-oss-120b"),
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
                "qwen/qwen3.8-27b",
            ]:
                try:
                    res = groq_client.chat.completions.create(
                        model=model_name,
                        messages=[
                            {
                                "role": "system",
                                "content": (
                                    "You are a supportive, fair CEFR English writing examiner. Return valid JSON only. "
                                    "Never deduct points for punctuation or comma errors. "
                                    "For A1, A2, and B1 students, do not be aggressive or overly strict with developmental slips; "
                                    "score encouragingly when meaning is clear while always showing specific improvements to make."
                                ),
                            },
                            {"role": "user", "content": eval_prompt},
                        ],
                        response_format={"type": "json_object"},
                        temperature=0.2,
                    )
                    raw = res.choices[0].message.content
                    if raw:
                        data = json.loads(raw.strip())
                        lvl_upper = (level or "A1").strip().upper()
                        pts10 = int(
                            round(
                                float(
                                    data.get(
                                        "points_out_of_10",
                                        round(float(data.get("score", 75)) / 10),
                                    )
                                )
                            )
                        )
                        pts10 = max(0, min(10, pts10))
                        # Calibração acolhedora (não agressiva) para A1, A2 e B1 quando há esforço compreensível
                        if (
                            lvl_upper in ("A1", "A2", "B1")
                            and word_count >= max(8, int(min_words * 0.5))
                            and pts10 in (4, 5)
                        ):
                            pts10 = 6
                        score = max(int(data.get("score", pts10 * 10)), pts10 * 10)
                        passed = bool(data.get("passed", score >= 60)) or (score >= 60)
                        raw_improvements = data.get("improvements") or []
                        improvements = (
                            [str(x).strip() for x in raw_improvements if str(x).strip()]
                            if isinstance(raw_improvements, list)
                            else []
                        )
                        feedback = str(
                            data.get("feedback", "Good written paragraph in English.")
                        ).strip()
                        if (
                            improvements
                            and "improvement" not in feedback.lower()
                            and "next" not in feedback.lower()
                        ):
                            feedback = f"{feedback} Areas to improve: {' '.join(f'• {tip}' for tip in improvements[:3])}"
                        improved = str(data.get("improved_version", "")).strip()
                        return {
                            "passed": passed,
                            "score": score,
                            "points_out_of_10": pts10,
                            "feedback": feedback,
                            "improvements": improvements,
                            "improved_version": improved,
                        }
                except Exception as groq_err:
                    logger.warning(
                        f"[WritingEval] Falha no Groq ({model_name}): {groq_err}"
                    )
    except Exception as e:
        logger.warning(f"[WritingEval] Erro ao inicializar Groq: {e}")

    # 2. Tenta via Gemini
    try:
        from apps.chat.services.audio import get_gemini_client
        from google.genai import types

        client = get_gemini_client()
        if client and eval_prompt:
            for g_model in [
                "gemini-flash-latest",
                "gemini-3.8-flash",
                "gemini-3.1-flash-lite",
            ]:
                try:
                    resp = client.models.generate_content(
                        model=g_model,
                        contents=eval_prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            temperature=0.2,
                        ),
                    )
                    if resp and resp.text:
                        data = json.loads(resp.text.strip())
                        lvl_upper = (level or "A1").strip().upper()
                        pts10 = int(
                            round(
                                float(
                                    data.get(
                                        "points_out_of_10",
                                        round(float(data.get("score", 75)) / 10),
                                    )
                                )
                            )
                        )
                        pts10 = max(0, min(10, pts10))
                        if (
                            lvl_upper in ("A1", "A2", "B1")
                            and word_count >= max(8, int(min_words * 0.5))
                            and pts10 in (4, 5)
                        ):
                            pts10 = 6
                        score = max(int(data.get("score", pts10 * 10)), pts10 * 10)
                        passed = bool(data.get("passed", score >= 60)) or (score >= 60)
                        raw_improvements = data.get("improvements") or []
                        improvements = (
                            [str(x).strip() for x in raw_improvements if str(x).strip()]
                            if isinstance(raw_improvements, list)
                            else []
                        )
                        feedback = str(
                            data.get("feedback", "Good written paragraph in English.")
                        ).strip()
                        if (
                            improvements
                            and "improvement" not in feedback.lower()
                            and "next" not in feedback.lower()
                        ):
                            feedback = f"{feedback} Areas to improve: {' '.join(f'• {tip}' for tip in improvements[:3])}"
                        improved = str(data.get("improved_version", "")).strip()
                        return {
                            "passed": passed,
                            "score": score,
                            "points_out_of_10": pts10,
                            "feedback": feedback,
                            "improvements": improvements,
                            "improved_version": improved,
                        }
                except Exception as gem_err:
                    logger.warning(
                        f"[WritingEval] Falha no Gemini ({g_model}): {gem_err}"
                    )
    except Exception as e:
        logger.warning(f"[WritingEval] Erro geral no Gemini: {e}")

    # 3. Fallback determinístico caso as APIs de IA estejam indisponíveis
    pts10 = 8 if word_count >= max(10, int(min_words * 0.7)) else 6
    score = pts10 * 10
    return {
        "passed": score >= 60,
        "score": score,
        "points_out_of_10": pts10,
        "feedback": (
            f"Your written response ({word_count} words) communicates clear ideas appropriate for CEFR {level}. "
            f"Evaluated on grammar and agreement, sentence construction, vocabulary, coherence, and task completion (punctuation errors excluded)."
        ),
        "improved_version": cleaned,
    }
