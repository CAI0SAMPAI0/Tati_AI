import asyncio
import difflib
import logging
import os
from typing import List, Optional
from asgiref.sync import async_to_sync

from shared.prompt_manager import PromptManager

logger = logging.getLogger(__name__)


class SpeechService:
    PT_MARKERS = {
        "tudo",
        "voce",
        "você",
        "nao",
        "não",
        "sim",
        "como",
        "esta",
        "está",
        "muito",
        "obrigado",
        "oi",
        "ola",
        "olá",
        "beleza",
        "legal",
        "que",
        "mais",
        "para",
        "com",
        "mas",
        "bem",
        "falar",
        "tipo",
        "né",
    }

    @classmethod
    def _calibrate_pronunciation_score(
        cls,
        raw_score: float,
        words_out: List[dict],
        has_portuguese: bool,
    ) -> float:
        """
        Calibra pedagogicamente a pontuação geral da pronúncia:
        - Se contiver português: teto de 30% (fala em português não deve pontuar alto).
        - Se todas as palavras forem corretas e com notas altas (>= 90%) ou média >= 95%:
          a nota geral DEVE ser no mínimo a média das palavras (evitando que 100% nas palavras resulte em 65%).
        - Se média >= 60%: a nota geral não pode ser desproporcionalmente esmagada por um deslize isolado
          (piso de 88% da média).
        """
        if not words_out:
            return round(max(0.0, min(100.0, raw_score)), 1)
        if has_portuguese:
            return round(min(raw_score, 30.0), 1)

        scores = [float(w.get("score", 0.0)) for w in words_out]
        avg_word = sum(scores) / len(scores)
        min_word = min(scores)
        all_correct = all(w.get("accuracy", "") == "correct" for w in words_out)
        all_high = all(s >= 90.0 for s in scores)
        all_good = all(s >= 80.0 for s in scores)

        # 1. Caso perfeito / quase perfeito (ex: 100% em todas ou média >= 95%):
        if (all_correct and all_high) or avg_word >= 95.0:
            calibrated = max(raw_score, round(avg_word, 1))

        # 2. Caso excelente (ex: Tatiana: média >= 85% ou todas as palavras >= 80%):
        # A nota não pode ser deflacionada para a faixa amarela (< 85) e nem ficar abaixo da menor palavra/média
        elif (avg_word >= 85.0 or all_good) and (
            raw_score < 85.0 or raw_score < min_word
        ):
            calibrated = max(raw_score, round(avg_word, 1))

        # 3. Deflação anômala: nota geral menor que a pior palavra quando todas >= 75%
        elif min_word >= 75.0 and raw_score < min_word:
            calibrated = max(raw_score, round(avg_word, 1))

        # 4. Salvaguarda geral proporcional (piso de 88% da média quando média >= 60%)
        elif avg_word >= 60.0:
            min_score = round(avg_word * 0.88, 1)
            calibrated = max(raw_score, min_score)
        else:
            calibrated = raw_score

        return round(max(0.0, min(100.0, calibrated)), 1)

    @classmethod
    async def verify_pronunciation_async(
        cls,
        target: Optional[str] = None,
        spoken: Optional[str] = None,
        threshold: float = 70.0,
        audio_b64: Optional[str] = None,
        reference_text: Optional[str] = None,
        accent: str = "en-US",
        mode: Optional[str] = None,
    ) -> dict:
        import re
        from apps.chat.services.audio import AudioService

        target_phrase = (reference_text or target or "").strip()
        spoken_phrase = (spoken or "").strip()

        # 🌟 1. Avaliação fonética e gramatical direta via Google Gemini
        if audio_b64:
            try:
                import base64
                from apps.chat.services.audio import detect_audio_mime_type

                raw_b64 = audio_b64.split(",")[-1] if "," in audio_b64 else audio_b64
                audio_bytes = base64.b64decode(raw_b64, validate=True)
                mime_type = detect_audio_mime_type(audio_bytes)

                import time as _t
                from shared.ai_metrics import record_ai_call

                _p_t0 = _t.perf_counter()
                gemini_res = await cls._evaluate_with_gemini_async(
                    audio_bytes=audio_bytes,
                    mime_type=mime_type,
                    target_phrase=target_phrase,
                    accent=accent,
                    mode=mode,
                )
                record_ai_call(
                    feature="pronunciation",
                    provider="gemini",
                    model=os.getenv("GEMINI_AUDIO_MODEL", "gemini-2.5-flash"),
                    latency_ms=(_t.perf_counter() - _p_t0) * 1000.0,
                    ok=bool(gemini_res),
                )

                if gemini_res and isinstance(gemini_res, dict):
                    words_out = [
                        {
                            "word": w.get("word", ""),
                            "score": float(w.get("score", 0.0)),
                            "accuracy": w.get("accuracy", "correct"),
                            "tip": w.get("tip"),
                        }
                        for w in gemini_res.get("words", [])
                    ]
                    score = float(gemini_res.get("score", 0.0))

                    # ⚖️ Proteção de proporcionalidade pedagógica no score:
                    if words_out:
                        has_portuguese = any(
                            (w.get("tip") and "português" in w["tip"].lower())
                            or (
                                re.sub(r"[^\w]", "", w.get("word", "").lower())
                                in cls.PT_MARKERS
                            )
                            for w in words_out
                        )
                        calibrated_score = cls._calibrate_pronunciation_score(
                            score, words_out, has_portuguese
                        )
                        if calibrated_score != score:
                            logger.info(
                                f"[SpeechService] Calibrating score from {score} to {calibrated_score} "
                                f"(word avg: {sum(w['score'] for w in words_out) / len(words_out):.1f})"
                            )
                            score = calibrated_score

                    is_correct = score >= threshold
                    feedback = gemini_res.get("feedback") or "Boa tentativa!"

                    # Remove alucinações sobre gravação incompleta ou áudio cortado quando a fala foi reconhecida
                    if any(
                        phrase in feedback.lower()
                        for phrase in [
                            "áudio cortou",
                            "audio cortou",
                            "gravação foi incompleta",
                            "gravacao foi incompleta",
                            "áudio incompleto",
                            "audio incompleto",
                        ]
                    ):
                        clean_fb = re.sub(
                            r"(?:Hello!\s*)?(?:Teacher Tati aqui\.\s*)?(?:O áudio cortou no final ou a gravação foi incompleta|O áudio cortou|A gravação foi incompleta),?\s*(?:mas\s*)?",
                            "",
                            feedback,
                            flags=re.IGNORECASE,
                        ).strip()
                        if clean_fb:
                            feedback = clean_fb[0].upper() + clean_fb[1:]
                        else:
                            feedback = "Excelente pronúncia! Frase clara, natural e bem articulada."

                    if score >= 85.0 and any(
                        m in feedback.lower()
                        for m in [
                            "boa tentativa",
                            "continue praticando o ritmo",
                            "soou confusa",
                            "bom esforço",
                        ]
                    ):
                        feedback = "Excelente pronúncia! Muito clara, natural e bem articulada."
                    pedagogical_tip = gemini_res.get("pedagogical_tip") or ""
                    suggested_sentence = gemini_res.get("suggested_sentence") or ""
                    transcription = gemini_res.get("transcription") or ""

                    correct_audio = ""
                    tts_text = target_phrase or suggested_sentence or transcription
                    if tts_text:
                        try:
                            correct_audio = await AudioService.text_to_speech_async(
                                tts_text, accent=accent
                            )
                        except Exception as tts_err:
                            logger.warning(
                                f"Error generating correct audio TTS: {tts_err}"
                            )

                    return {
                        "score": score,
                        "transcription": transcription,
                        "words": words_out,
                        "feedback": feedback,
                        "pedagogical_tip": pedagogical_tip,
                        "suggested_sentence": suggested_sentence,
                        "correct_audio": correct_audio,
                        "target": target_phrase or suggested_sentence,
                        "recognized": transcription,
                        "is_correct": is_correct,
                        "metadata": {
                            "accuracy_score": score,
                            "fluency_score": score,
                            "evaluator": "gemini-multimodal",
                            "free_speech": not bool(target_phrase),
                            "suggested_sentence": suggested_sentence,
                        },
                    }
            except Exception as e:
                logger.warning(
                    f"[SpeechService] Erro no fluxo Gemini multimodal, usando fallback: {e}"
                )

        # 🔄 2. Fallback resiliente (caso não haja áudio ou o Gemini esteja inacessível)
        if audio_b64 and not spoken_phrase:
            try:
                spoken_phrase = (
                    await AudioService.transcribe_audio_async(
                        audio_b64,
                        prompt=(
                            f"English pronunciation practice of sentence: {target_phrase}"
                            if target_phrase
                            else "English speech verbatim transcription."
                        ),
                        language="en",
                    )
                    or ""
                )
            except Exception as e:
                logger.warning(f"Error transcribing pronunciation audio: {e}")
                spoken_phrase = ""

        clean_target = re.sub(r"[^\w\s]", "", target_phrase.lower()).strip()
        clean_spoken = re.sub(r"[^\w\s]", "", spoken_phrase.lower()).strip()

        target_words = (
            target_phrase.split()
            if target_phrase
            else (spoken_phrase.split() if spoken_phrase else [])
        )
        spoken_words = spoken_phrase.split() if spoken_phrase else []

        words_out = []
        for tw in target_words:
            clean_tw = re.sub(r"[^\w\s]", "", tw.lower())
            best_match = 0.0
            for sw in spoken_words:
                clean_sw = re.sub(r"[^\w\s]", "", sw.lower())
                m = difflib.SequenceMatcher(None, clean_tw, clean_sw).ratio()
                if m > best_match:
                    best_match = m

            w_score = round(best_match * 100, 1)
            words_out.append(
                {
                    "word": tw,
                    "score": w_score,
                    "accuracy": "correct" if w_score >= 65.0 else "incorrect",
                    "tip": None,
                }
            )

        # Detecção de marcadores em português e frases desconexas no fallback
        spoken_tokens_lower = set(clean_spoken.split())
        has_pt_word = bool(spoken_tokens_lower.intersection(cls.PT_MARKERS))

        feedback = ""
        pedagogical_tip = ""
        suggested_sentence = ""

        if clean_target and clean_spoken:
            ratio = difflib.SequenceMatcher(None, clean_target, clean_spoken).ratio()
            score = round(ratio * 100, 1)
            if has_pt_word:
                score = min(score, 30.0)
        elif not clean_target and clean_spoken:
            if has_pt_word:
                score = 25.0
                feedback = "Atenção: você usou palavras em português na sua fala livre! Tente formular a frase 100% em inglês."
                pedagogical_tip = "Evite misturar termos como 'tudo' ou 'né' em frases em inglês para que sua fala soe natural e compreensível."
            elif len(spoken_words) < 2:
                score = 50.0
                feedback = "Fala muito curta. Pratique frases completas em inglês para uma avaliação fonética mais detalhada."
            else:
                avg_spoken = (
                    (sum(w["score"] for w in words_out) / len(words_out))
                    if words_out
                    else 85.0
                )
                score = round(avg_spoken, 1)
                feedback = "Excelente fala livre! Vocabulário em inglês bem articulado."
        else:
            score = 0.0
            feedback = "Áudio não compreendido com clareza. Tente falar novamente."

        # ⚖️ Proteção e calibração pedagógica no fallback
        if words_out:
            calibrated_score = cls._calibrate_pronunciation_score(
                score, words_out, has_pt_word
            )
            if calibrated_score != score:
                logger.info(
                    f"[SpeechService Fallback] Calibrating score from {score} to {calibrated_score} "
                    f"(word avg: {sum(w['score'] for w in words_out) / len(words_out):.1f})"
                )
                score = calibrated_score

        is_correct = score >= threshold

        if not feedback or (
            score >= 90.0
            and any(
                m in feedback.lower()
                for m in ["boa tentativa", "continue praticando", "soou confusa"]
            )
        ):
            if score >= 85:
                feedback = "Excelente pronúncia! Muito clara, natural e bem articulada."
            elif score >= 60:
                feedback = "Boa tentativa! Continue praticando o ritmo e a pronúncia das palavras."
            else:
                feedback = "A frase soou confusa ou divergiu do esperado. Ouça o áudio da Teacher Tati e repita."

        correct_audio = ""
        tts_text = target_phrase or suggested_sentence or spoken_phrase
        if tts_text:
            try:
                correct_audio = await AudioService.text_to_speech_async(
                    tts_text, accent=accent
                )
            except Exception as e:
                logger.warning(f"Error generating correct audio TTS: {e}")

        return {
            "score": score,
            "transcription": spoken_phrase,
            "words": words_out,
            "feedback": feedback,
            "pedagogical_tip": pedagogical_tip,
            "suggested_sentence": suggested_sentence,
            "correct_audio": correct_audio,
            "target": target_phrase or suggested_sentence,
            "recognized": spoken_phrase,
            "is_correct": is_correct,
            "metadata": {
                "accuracy_score": score,
                "fluency_score": max(40.0, score),
                "free_speech": not bool(target_phrase),
            },
        }

    @classmethod
    def verify_pronunciation(
        cls,
        target: Optional[str] = None,
        spoken: Optional[str] = None,
        threshold: float = 70.0,
        audio_b64: Optional[str] = None,
        reference_text: Optional[str] = None,
        accent: str = "en-US",
        mode: Optional[str] = None,
    ) -> dict:
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                import concurrent.futures

                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    future = pool.submit(
                        lambda: asyncio.run(
                            cls.verify_pronunciation_async(
                                target=target,
                                spoken=spoken,
                                threshold=threshold,
                                audio_b64=audio_b64,
                                reference_text=reference_text,
                                accent=accent,
                                mode=mode,
                            )
                        )
                    )
                    return future.result(timeout=30)
            else:
                return async_to_sync(cls.verify_pronunciation_async)(
                    target=target,
                    spoken=spoken,
                    threshold=threshold,
                    audio_b64=audio_b64,
                    reference_text=reference_text,
                    accent=accent,
                    mode=mode,
                )
        except Exception as e:
            logger.error(
                f"[SpeechService] Erro ao verificar pronúncia: {e}", exc_info=True
            )
            target_str = (reference_text or target or "").strip()
            return {
                "score": 0.0,
                "transcription": spoken or "",
                "words": [],
                "feedback": "Could not evaluate pronunciation at this moment. Please try again.",
                "pedagogical_tip": "",
                "suggested_sentence": "",
                "correct_audio": "",
                "target": target_str,
                "recognized": spoken or "",
                "is_correct": False,
                "metadata": {"accuracy_score": 0.0, "fluency_score": 0.0},
            }

    @classmethod
    async def _evaluate_with_gemini_async(
        cls,
        audio_bytes: bytes,
        mime_type: str,
        target_phrase: str = "",
        accent: str = "en-US",
        mode: Optional[str] = None,
    ) -> Optional[dict]:
        from apps.chat.services.audio import get_gemini_client
        import json

        client = get_gemini_client(fresh=True)
        if not client:
            return None

        clean_target = (target_phrase or "").strip()
        if mode == "write" and clean_target:
            base_prompt = PromptManager.get_prompt(
                "pronunciation_write", target_phrase=clean_target
            )
        elif clean_target:
            base_prompt = PromptManager.get_prompt(
                "pronunciation_teacher", target_phrase=clean_target
            )
        else:
            base_prompt = PromptManager.get_prompt("pronunciation_free_speech")

        if accent and accent != "en-US":
            base_prompt += f"\n\nObservação de sotaque preferido pelo aluno: {accent}. Adapte a tolerância fonética ao dialeto correspondente."

        # Prioriza modelo rápido com timeout curto (4.0s) para evitar atraso (fallback Whisper assume se falhar)
        primary_model = os.getenv("GEMINI_AUDIO_MODEL", "gemini-3.5-flash-lite")
        models_to_try = [primary_model] if primary_model else ["gemini-3.5-flash-lite"]

        for model in models_to_try:
            try:
                from google.genai import types

                prompt = base_prompt
                contents = [
                    types.Part.from_bytes(data=audio_bytes, mime_type=mime_type),
                    prompt,
                ]
                config = types.GenerateContentConfig(
                    temperature=0.2,
                    response_mime_type="application/json",
                )
                resp = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    ),
                    timeout=4.0,
                )

                if resp and resp.text:
                    parsed = json.loads(resp.text.strip())
                    if isinstance(parsed, dict) and "score" in parsed:
                        return parsed
            except Exception as e:
                err_str = str(e).lower()
                logger.warning(
                    f"[SpeechService] Tentativa Gemini multimodal ({model}) falhou ({type(e).__name__}): {e}"
                )
                # Se for erro de quota (429/RESOURCE_EXHAUSTED) ou timeout, sai imediatamente para fallback Whisper
                if (
                    "429" in err_str
                    or "quota" in err_str
                    or "resource_exhausted" in err_str
                    or isinstance(e, asyncio.TimeoutError)
                ):
                    logger.info(
                        "[SpeechService] Gemini indisponível/sem cota. Indo direto para Whisper."
                    )
                    break
        return None
