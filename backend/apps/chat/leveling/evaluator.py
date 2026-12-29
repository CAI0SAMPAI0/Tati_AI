import json
import logging
import os
from typing import Any, Dict

from apps.chat.services.audio import strip_emojis
from shared.ai_keys import get_groq_keys
from shared.prompt_manager import PromptManager

logger = logging.getLogger(__name__)

LEVEL_HIERARCHY = ["A1", "A2", "B1", "B2"]


def calculate_best_level(scores: Dict[str, Dict[str, Any]]) -> str:
    """
    Determina o nível CEFR mais alto com domínio consistente (>= 50% de acerto por nível)
    em progressão sequencial A1 -> A2 -> B1 -> B2.
    """
    placed = "A1"
    for lvl in LEVEL_HIERARCHY:
        entry = scores.get(lvl) or {}
        total = int(entry.get("total", 0) or 0)
        correct = int(entry.get("correct", 0) or 0)
        if total <= 0:
            continue
        if (correct / total) >= 0.5:
            placed = lvl
        else:
            break
    return placed


def evaluate_answer(
    user_name: str,
    question: str,
    question_level: str,
    target: str,
    student_answer: str,
) -> Dict[str, Any]:
    """
    Avalia a resposta do aluno com LLM (Groq / Gemini) retornando JSON estruturado.
    Regra estrita: NENHUM emoji. Feedback conciso de no maximo 2 linhas citando o que o aluno falou.
    """
    prompt = PromptManager.get_prompt(
        "leveling_assessment",
        section="Question Evaluation Prompt",
        question_level=question_level,
        question=question,
        target=target,
        student_answer=student_answer,
    )
    if not prompt:
        prompt = (
            f"You are Teacher Tatiana Duarte (Teacher Tati), evaluating a student's answer in a CEFR English Leveling Assessment.\n"
            f'Question (CEFR Level {question_level}): "{question}"\n'
            f"Target Skills / Grammar: {target}\n"
            f'Student\'s Answer: "{student_answer}"\n\n'
            f"Evaluate whether the student's answer demonstrates sufficient communicative ability and grammatical control for CEFR Level {question_level}."
        )

    keys = get_groq_keys()
    for g_model in ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]:
        for key in keys:
            try:
                from groq import Groq

                client = Groq(api_key=key, timeout=12.0)
                res = client.chat.completions.create(
                    model=g_model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.2,
                    response_format={"type": "json_object"},
                    max_tokens=1000,
                )
                raw_json = res.choices[0].message.content
                data = json.loads(raw_json)
                if isinstance(data, dict):
                    if data.get("pedagogical_feedback"):
                        data["pedagogical_feedback"] = strip_emojis(
                            data["pedagogical_feedback"]
                        ).strip()
                    return data
            except Exception as e:
                logger.warning(
                    f"[Leveling AI] Model {g_model} with key {key[:10]} failed: {e}"
                )

    # Fallback Gemini
    gemini_key = os.getenv("GEMINI_API_KEY") or os.getenv("GEMINI_API_KEY_1")
    if gemini_key:
        try:
            import google.generativeai as genai

            genai.configure(api_key=gemini_key)
            model = genai.GenerativeModel("gemini-1.5-flash")
            res = model.generate_content(prompt + "\nReturn strictly JSON.")
            raw_text = res.text.strip()
            if "```json" in raw_text:
                raw_text = raw_text.split("```json")[1].split("```")[0].strip()
            elif "```" in raw_text:
                raw_text = raw_text.split("```")[1].split("```")[0].strip()
            data = json.loads(raw_text)
            if isinstance(data, dict):
                if data.get("pedagogical_feedback"):
                    data["pedagogical_feedback"] = strip_emojis(
                        data["pedagogical_feedback"]
                    ).strip()
                return data
        except Exception as e:
            logger.warning(f"[Leveling AI] Gemini fallback failed: {e}")

    # Fallback heuristico seguro caso todas as APIs falhem
    clean_ans = student_answer.strip()
    words = clean_ans.split()
    has_text = len(clean_ans) > 3 and len(words) >= 2
    snippet = " ".join(words[:6])
    if has_text:
        pedagogical = (
            f'You mentioned "{snippet}"—good effort! '
            "Try phrasing it in a complete sentence to sound even more natural."
        )
    elif snippet:
        pedagogical = (
            f'You said "{snippet}". '
            "Try to answer with a full English sentence so I can better assess your level."
        )
    else:
        pedagogical = "Try to answer with a complete sentence in English so I can evaluate your level."

    return {
        "is_correct": has_text,
        "mistakes": [] if has_text else ["Answer was too short or incomplete."],
        "corrections": (
            [clean_ans]
            if has_text
            else ["Please provide a complete sentence in English."]
        ),
        "pedagogical_feedback": strip_emojis(pedagogical),
        "needs_follow_up": False,
        "follow_up_question": "",
    }
