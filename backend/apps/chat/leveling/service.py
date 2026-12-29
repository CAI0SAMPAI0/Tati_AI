import json
import logging
import os
import random
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from django.core.cache import cache

from apps.authentication.models import User
from apps.chat.services.audio import AudioService, strip_emojis
from apps.chat.models import Conversation, Message
from apps.users.services import StreakService, XPService
from .emails import build_email_html, send_leveling_report_email
from .evaluator import calculate_best_level, evaluate_answer
from .public_flow import (
    DEFAULT_FALLBACK_QUESTIONS,
    process_public_leveling_step as _process_public_leveling_step,
    start_public_leveling_session as _start_public_leveling_session,
    submit_public_leveling as _submit_public_leveling,
)
from .report_pdf import generate_pdf_report

logger = logging.getLogger(__name__)

# Load diagnostic questions (leveling_data.json sits in apps/chat/)
DATA_FILE = os.path.join(
    os.path.dirname(os.path.dirname(__file__)), "leveling_data.json"
)


def load_leveling_questions() -> Dict[str, List[Dict[str, Any]]]:
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"[Leveling] Error reading leveling_data.json: {e}")
    return {}


LEVELING_QUESTIONS_BANK = load_leveling_questions()
QUESTIONS_PER_LEVEL_MIN = 3
QUESTIONS_PER_LEVEL_MAX = 5


class LevelingService:
    @staticmethod
    def _resolve_session_accent(
        fresh_user: User,
        accent: Optional[str],
        session: Optional[dict] = None,
    ) -> str:
        session_accent = accent
        if not session_accent or str(session_accent).lower() in ["default", ""]:
            prof = getattr(fresh_user, "profile", None)
            session_accent = (
                (prof.get("preferred_accent") if isinstance(prof, dict) else None)
                or (prof.get("accent") if isinstance(prof, dict) else None)
                or (session.get("accent") if isinstance(session, dict) else None)
                or "en-US"
            )
        return session_accent or "en-US"

    @staticmethod
    def is_leveling_conversation(user: User, conversation_id: str) -> bool:
        """
        Verifica com seguranca se a conversa e uma sessao de nivelamento ativa.
        Recarrega o perfil direto do banco para evitar instancias em memoria defasadas no WebSocket.
        """
        if not user or not conversation_id:
            return False
        try:
            conv = Conversation.objects.filter(id=conversation_id).first()
            if not conv or not (
                conv.title.startswith("CEFR Leveling")
                or "leveling" in conv.title.lower()
            ):
                return False

            user_profile = (
                User.objects.filter(username=user.username)
                .values_list("profile", flat=True)
                .first()
            )
            if isinstance(user_profile, dict):
                active = user_profile.get("active_leveling")
                if (
                    isinstance(active, dict)
                    and active.get("conversation_id") == conversation_id
                ):
                    return not active.get("completed", False)

            if hasattr(user, "profile") and isinstance(user.profile, dict):
                active = user.profile.get("active_leveling")
                if (
                    isinstance(active, dict)
                    and active.get("conversation_id") == conversation_id
                ):
                    return not active.get("completed", False)
        except Exception as e:
            logger.error(f"[Leveling] Error checking is_leveling_conversation: {e}")
        return False

    @staticmethod
    def start_leveling_session(
        user: User,
        total_questions: Optional[int] = None,
        count_per_level: Optional[int] = None,
        accent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Inicia uma nova sessao de nivelamento com Teacher Tati.
        Seleciona perguntas aleatorias equilibradas entre os niveis CEFR (A1, A2, B1, B2).
        """
        bank = LEVELING_QUESTIONS_BANK or load_leveling_questions()
        selected_questions: List[Dict[str, Any]] = []

        if total_questions:
            total_q_target = max(4, min(24, int(total_questions)))
            base_count = total_q_target // 4
            remainder = total_q_target % 4
        elif count_per_level:
            base_count = max(1, min(6, int(count_per_level)))
            remainder = 0
        else:
            base_count = 2
            remainder = 0

        levels = ["A1", "A2", "B1", "B2"]
        extra_allocations = (
            set(random.sample(levels, remainder)) if remainder > 0 else set()
        )

        for lvl in levels:
            pool = bank.get(lvl, [])
            count = base_count + (1 if lvl in extra_allocations else 0)
            if pool:
                sampled = random.sample(pool, min(count, len(pool)))
                selected_questions.extend(sampled)

        random.shuffle(selected_questions)

        if not selected_questions:
            selected_questions = list(DEFAULT_FALLBACK_QUESTIONS)

        now_str = datetime.now(timezone.utc).isoformat()
        conv_id = str(uuid.uuid4())

        fresh_user = User.objects.filter(username=user.username).first() or user
        user_accent = LevelingService._resolve_session_accent(fresh_user, accent)

        conv = Conversation.objects.create(
            id=conv_id,
            username=user.username,
            title="CEFR Leveling Assessment - Teacher Tati",
            model="groq/openai/gpt-oss-20b",
            is_simulation=False,
            created_at=now_str,
            updated_at=now_str,
        )

        total_q = len(selected_questions)
        session_data = {
            "conversation_id": conv_id,
            "questions": selected_questions,
            "current_index": 0,
            "total_questions": total_q,
            "scores": {
                "A1": {
                    "correct": 0,
                    "total": sum(
                        1 for q in selected_questions if q.get("level") == "A1"
                    ),
                },
                "A2": {
                    "correct": 0,
                    "total": sum(
                        1 for q in selected_questions if q.get("level") == "A2"
                    ),
                },
                "B1": {
                    "correct": 0,
                    "total": sum(
                        1 for q in selected_questions if q.get("level") == "B1"
                    ),
                },
                "B2": {
                    "correct": 0,
                    "total": sum(
                        1 for q in selected_questions if q.get("level") == "B2"
                    ),
                },
            },
            "answers": [],
            "completed": False,
            "started_at": now_str,
            "current_follow_ups": 0,
            "current_answers": [],
            "accent": user_accent,
        }

        if not isinstance(fresh_user.profile, dict):
            fresh_user.profile = {}
        fresh_user.profile = dict(fresh_user.profile)
        fresh_user.profile["active_leveling"] = session_data
        fresh_user.save(update_fields=["profile"])

        first_q = selected_questions[0]
        student_name = fresh_user.name or fresh_user.username

        opening_text = (
            f"Hello {student_name}! Welcome to your CEFR English Leveling Challenge.\n\n"
            f"I have prepared {total_q} questions to discover your exact proficiency level (A1 to B2). Answer naturally in English! (Type /finish anytime to conclude).\n\n"
            f"---\n"
            f"**Question 1/{total_q}**:\n"
            f"**{first_q['question']}**"
        )
        opening_text = strip_emojis(opening_text)

        audio_b64 = AudioService.text_to_speech(opening_text, accent=user_accent)

        Message.objects.create(
            session_id=conv_id,
            username=fresh_user.username,
            role="assistant",
            content=opening_text,
            audio_b64=audio_b64,
        )

        return {
            "conversation_id": conv_id,
            "title": conv.title,
            "message": opening_text,
            "reply": opening_text,
            "audio_b64": audio_b64,
            "audio": audio_b64,
            "accent": user_accent,
            "is_leveling": True,
            "current_question": 1,
            "total_questions": total_q,
            "question_text": first_q["question"],
        }

    @staticmethod
    def _award_daily_leveling_xp(user: User) -> bool:
        """
        O usuário pode ganhar pontos apenas 1 vez ao dia fazendo o teste CEFR (25 XP).
        """
        try:
            today_str = datetime.now(ZoneInfo("America/Sao_Paulo")).date().isoformat()
            daily_key = f"daily_cefr_xp_{user.username}_{today_str}"
            if cache.add(daily_key, "1", timeout=86400):
                XPService.award_xp(user, 25, "Desafio de Nivelamento CEFR (Diário)")
                logger.info(
                    f"[Leveling XP] +25 XP concedido a {user.username} pelo Desafio CEFR."
                )
                return True
            logger.info(
                f"[Leveling XP] Aluno {user.username} já recebeu os 25 XP do Desafio CEFR hoje."
            )
            return False
        except Exception as e:
            logger.error(f"[Leveling XP] Erro ao pontuar XP diário do CEFR: {e}")
            return False

    @classmethod
    def _finalize_authenticated_session(
        cls,
        fresh_user: User,
        conversation_id: str,
        session: dict,
        session_accent: str,
        *,
        early_finish: bool = False,
        answered_count: Optional[int] = None,
        total_q: int = 8,
        last_feedback: str = "",
    ) -> Dict[str, Any]:
        scores = session.get("scores", {})
        old_level = fresh_user.level or "A1"
        best_level = calculate_best_level(scores)

        fresh_user.level = best_level

        now_iso = datetime.now(timezone.utc).isoformat()
        session["completed"] = True
        session["completed_at"] = now_iso
        session["assigned_level"] = best_level
        session["old_level"] = old_level
        if early_finish:
            session["early_finish"] = True
            session["answered_count"] = answered_count or 0

        if "leveling_history" not in fresh_user.profile or not isinstance(
            fresh_user.profile.get("leveling_history"), list
        ):
            fresh_user.profile["leveling_history"] = []
        fresh_user.profile["leveling_history"].append(session)
        fresh_user.profile["active_leveling"] = None
        fresh_user.save(update_fields=["level", "profile"])

        cls._award_daily_leveling_xp(fresh_user)
        StreakService.record_activity(fresh_user)

        student_display = fresh_user.name or fresh_user.username
        pdf_bytes = cls.generate_pdf_report(
            student_name=student_display,
            date_str=datetime.now().strftime("%B %d, %Y"),
            old_level=old_level,
            new_level=best_level,
            scores_by_level=scores,
            qa_list=session.get("answers", []),
        )

        student_email = fresh_user.email
        email_sent = send_leveling_report_email(
            student_email=student_email,
            student_name=student_display,
            new_level=best_level,
            old_level=old_level,
            scores=scores,
            qa_list=session.get("answers", []),
            pdf_bytes=pdf_bytes,
            filename_slug=fresh_user.username,
            html_builder=cls.build_email_html,
            log_prefix="[Leveling]",
        )

        email_notice = (
            f"A detailed diagnostic PDF report has been sent to your email ({student_email}) with your scores, mistakes, and corrections in English."
            if student_email
            else "Update your email in your profile to receive diagnostic reports directly in your inbox."
        )

        if early_finish:
            curr_idx = answered_count or 0
            final_reply = (
                f"You have finished the Leveling Assessment early using /finish.\n\n"
                f"---\n"
                f"**Leveling Assessment Summary for {student_display}**:\n\n"
                f"• Questions completed: {curr_idx} of {total_q}\n"
                f"• Questions skipped: {total_q - curr_idx} (marked as 0)\n\n"
                f"**Your Performance by Level:**\n"
                f"• Level A1: {scores.get('A1', {}).get('correct', 0)}/{scores.get('A1', {}).get('total', 0)} correct\n"
                f"• Level A2: {scores.get('A2', {}).get('correct', 0)}/{scores.get('A2', {}).get('total', 0)} correct\n"
                f"• Level B1: {scores.get('B1', {}).get('correct', 0)}/{scores.get('B1', {}).get('total', 0)} correct\n"
                f"• Level B2: {scores.get('B2', {}).get('correct', 0)}/{scores.get('B2', {}).get('total', 0)} correct\n\n"
                f"**Your Assessed CEFR Level: {best_level}**\n"
                f"Your profile in Teacher Tati AI has been updated to **{best_level}**.\n\n"
                f"{email_notice}\n\n"
                f"Good effort! You can practice in normal chat or take another assessment whenever you are ready."
            )
        else:
            final_reply = (
                f"{last_feedback}\n\n"
                f"---\n"
                f"**Congratulations, {student_display}! You have completed your Leveling Assessment!**\n\n"
                f"**Your Performance by Level:**\n"
                f"• Level A1: {scores.get('A1', {}).get('correct', 0)}/{scores.get('A1', {}).get('total', 0)} correct\n"
                f"• Level A2: {scores.get('A2', {}).get('correct', 0)}/{scores.get('A2', {}).get('total', 0)} correct\n"
                f"• Level B1: {scores.get('B1', {}).get('correct', 0)}/{scores.get('B1', {}).get('total', 0)} correct\n"
                f"• Level B2: {scores.get('B2', {}).get('correct', 0)}/{scores.get('B2', {}).get('total', 0)} correct\n\n"
                f"**Your new CEFR Level is: {best_level}**\n"
                f"Your profile in Teacher Tati AI has been updated to **{best_level}**.\n\n"
                f"{email_notice}\n\n"
                f"I am so proud of your dedication! Keep practicing with me every day to reach your next fluency goal."
            )

        final_reply = strip_emojis(final_reply)
        audio_b64 = AudioService.text_to_speech(final_reply, accent=session_accent)

        Message.objects.create(
            session_id=conversation_id,
            username=fresh_user.username,
            role="assistant",
            content=final_reply,
            audio_b64=audio_b64,
        )

        Conversation.objects.filter(id=conversation_id).update(
            updated_at=datetime.now(timezone.utc).isoformat()
        )

        return {
            "ok": True,
            "reply": final_reply,
            "audio_b64": audio_b64,
            "audio": audio_b64,
            "accent": session_accent,
            "is_leveling": True,
            "completed": True,
            "new_level": best_level,
            "scores": scores,
            "email_sent": email_sent,
        }

    @classmethod
    def finish_leveling_early(
        cls, user: User, conversation_id: str, accent: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Encerra antecipadamente o teste de nivelamento quando o aluno envia /finish.
        Avalia com base no que foi respondido ate o momento e pontua as restantes como 0 / nao respondidas.
        Gera relatorio em PDF, envia e-mail e atualiza o nivel do aluno.
        """
        fresh_user = User.objects.filter(username=user.username).first() or user
        profile = getattr(fresh_user, "profile", {}) or {}
        session = profile.get("active_leveling")
        session_accent = cls._resolve_session_accent(fresh_user, accent, session)

        if not isinstance(session, dict) or session.get("completed"):
            return {
                "ok": False,
                "reply": "No active leveling assessment found to finish.",
                "audio_b64": "",
                "accent": session_accent,
                "is_leveling": False,
            }

        session_conv_id = str(session.get("conversation_id") or "").strip()
        target_conv_id = str(conversation_id or "").strip() or session_conv_id
        if session_conv_id and target_conv_id != session_conv_id:
            return {
                "ok": False,
                "reply": "Active leveling session does not match the specified conversation.",
                "audio_b64": "",
                "accent": session_accent,
                "is_leveling": False,
            }
        if (
            target_conv_id
            and not Conversation.objects.filter(
                id=target_conv_id, username=fresh_user.username
            ).exists()
        ):
            return {
                "ok": False,
                "reply": "Conversation not found for this user.",
                "audio_b64": "",
                "accent": session_accent,
                "is_leveling": False,
            }
        conversation_id = target_conv_id

        total_q = session.get("total_questions", 8)
        questions = session.get("questions", [])
        curr_idx = session.get("current_index", 0)

        for rem_idx in range(curr_idx, total_q):
            if rem_idx < len(questions):
                rem_q = questions[rem_idx]
                session["answers"].append(
                    {
                        "index": rem_idx + 1,
                        "question_id": rem_q.get("id", f"Q_{rem_idx+1}"),
                        "level": rem_q.get("level", "A1"),
                        "question": rem_q.get("question", ""),
                        "user_answer": "[Not answered - Finished early via /finish]",
                        "is_correct": False,
                        "mistakes": ["Question skipped due to early conclusion."],
                        "corrections": [],
                        "feedback": "Skipped.",
                    }
                )

        return cls._finalize_authenticated_session(
            fresh_user=fresh_user,
            conversation_id=conversation_id,
            session=session,
            session_accent=session_accent,
            early_finish=True,
            answered_count=curr_idx,
            total_q=total_q,
        )

    @classmethod
    def process_leveling_step(
        cls,
        user: User,
        conversation_id: str,
        user_text: str,
        accent: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Processa uma resposta do aluno no teste de nivelamento.
        Avalia gramatica/vocabulario com IA, pontua o nivel e faz a pergunta seguinte ou conclui o teste.
        """
        Message.objects.create(
            session_id=conversation_id,
            username=user.username,
            role="user",
            content=user_text,
        )

        fresh_user = User.objects.filter(username=user.username).first() or user
        profile = getattr(fresh_user, "profile", {}) or {}

        if not isinstance(profile, dict) or "active_leveling" not in profile:
            return {
                "reply": "No active leveling session found. Starting a regular chat.",
                "audio_b64": "",
                "is_leveling": False,
            }

        session = profile["active_leveling"]
        session_accent = cls._resolve_session_accent(fresh_user, accent, session)
        if isinstance(session, dict):
            session["accent"] = session_accent
            fresh_user.profile["active_leveling"] = session
            fresh_user.save(update_fields=["profile"])

        if not isinstance(session, dict) or session.get("completed"):
            return {
                "reply": "Your leveling test has already been completed! Great job!",
                "audio_b64": "",
                "accent": session_accent,
                "is_leveling": False,
            }

        clean_input = user_text.strip().lower()
        if clean_input in [
            "/finish",
            "/fim",
            "/encerrar",
            "/end",
            "/stop",
            "finish",
            "fim",
        ] or clean_input.startswith("/finish"):
            return cls.finish_leveling_early(
                fresh_user, conversation_id, accent=session_accent
            )

        questions = session.get("questions", [])
        curr_idx = session.get("current_index", 0)
        total_q = session.get("total_questions", len(questions))

        if curr_idx >= len(questions):
            return {
                "reply": "Your leveling test has already been completed! Great job!",
                "audio_b64": "",
                "is_leveling": False,
            }

        curr_q = questions[curr_idx]
        q_level = curr_q.get("level", "A1")
        q_text = curr_q.get("question", "")
        q_target = curr_q.get("target", "")

        evaluation = cls._evaluate_answer(
            user_name=fresh_user.name or fresh_user.username,
            question=q_text,
            question_level=q_level,
            target=q_target,
            student_answer=user_text.strip(),
        )

        is_correct = evaluation.get("is_correct", False)
        mistakes = evaluation.get("mistakes", [])
        corrections = evaluation.get("corrections", [])
        feedback = evaluation.get("pedagogical_feedback", "")

        session["current_follow_ups"] = 0
        session["current_answers"] = []

        if is_correct and q_level in session["scores"]:
            session["scores"][q_level]["correct"] += 1

        StreakService.record_activity(fresh_user)

        session["answers"].append(
            {
                "index": curr_idx + 1,
                "question_id": curr_q.get("id", f"{q_level}_{curr_idx+1}"),
                "level": q_level,
                "question": q_text,
                "user_answer": user_text.strip(),
                "is_correct": is_correct,
                "mistakes": mistakes,
                "corrections": corrections,
                "feedback": feedback,
            }
        )

        next_idx = curr_idx + 1
        session["current_index"] = next_idx

        if next_idx < total_q:
            next_q = questions[next_idx]
            reply_text = (
                f"{feedback}\n\n"
                f"---\n"
                f"**Question {next_idx + 1}/{total_q}**:\n"
                f"**{next_q['question']}**"
            )
            reply_text = strip_emojis(reply_text)

            fresh_user.profile["active_leveling"] = session
            fresh_user.save(update_fields=["profile"])

            audio_b64 = AudioService.text_to_speech(reply_text, accent=session_accent)
            Message.objects.create(
                session_id=conversation_id,
                username=fresh_user.username,
                role="assistant",
                content=reply_text,
                audio_b64=audio_b64,
            )

            Conversation.objects.filter(id=conversation_id).update(
                updated_at=datetime.now(timezone.utc).isoformat()
            )

            return {
                "ok": True,
                "reply": reply_text,
                "audio_b64": audio_b64,
                "audio": audio_b64,
                "accent": session_accent,
                "is_leveling": True,
                "completed": False,
                "current_question": next_idx + 1,
                "total_questions": total_q,
            }

        return cls._finalize_authenticated_session(
            fresh_user=fresh_user,
            conversation_id=conversation_id,
            session=session,
            session_accent=session_accent,
            early_finish=False,
            total_q=total_q,
            last_feedback=feedback,
        )

    @staticmethod
    def _evaluate_answer(
        user_name: str,
        question: str,
        question_level: str,
        target: str,
        student_answer: str,
    ) -> Dict[str, Any]:
        return evaluate_answer(
            user_name=user_name,
            question=question,
            question_level=question_level,
            target=target,
            student_answer=student_answer,
        )

    @staticmethod
    def generate_pdf_report(
        student_name: str,
        date_str: str,
        old_level: str,
        new_level: str,
        scores_by_level: dict,
        qa_list: list,
    ) -> bytes:
        return generate_pdf_report(
            student_name=student_name,
            date_str=date_str,
            old_level=old_level,
            new_level=new_level,
            scores_by_level=scores_by_level,
            qa_list=qa_list,
        )

    @staticmethod
    def build_email_html(
        student_name: str,
        new_level: str,
        old_level: str,
        scores: dict,
        qa_list: list,
    ) -> str:
        return build_email_html(
            student_name=student_name,
            new_level=new_level,
            old_level=old_level,
            scores=scores,
            qa_list=qa_list,
        )

    @classmethod
    def start_public_leveling_session(
        cls,
        total_questions: Optional[int] = None,
        count_per_level: Optional[int] = None,
        accent: Optional[str] = "en-US",
    ) -> Dict[str, Any]:
        bank = LEVELING_QUESTIONS_BANK or load_leveling_questions()
        return _start_public_leveling_session(
            bank=bank,
            total_questions=total_questions,
            count_per_level=count_per_level,
            accent=accent,
        )

    @classmethod
    def process_public_leveling_step(
        cls,
        session_id: str,
        user_text: str,
        accent: Optional[str] = None,
    ) -> Dict[str, Any]:
        return _process_public_leveling_step(
            session_id=session_id,
            user_text=user_text,
            accent=accent,
            evaluate_fn=cls._evaluate_answer,
        )

    @classmethod
    def submit_public_leveling(
        cls,
        session_id: str,
        name: str,
        email: str,
        create_account: bool = False,
        username: Optional[str] = None,
        password: Optional[str] = None,
    ) -> Dict[str, Any]:
        return _submit_public_leveling(
            session_id=session_id,
            name=name,
            email=email,
            create_account=create_account,
            username=username,
            password=password,
            pdf_fn=cls.generate_pdf_report,
            email_html_fn=cls.build_email_html,
        )
