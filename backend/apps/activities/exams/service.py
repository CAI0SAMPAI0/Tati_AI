import logging
import random
import threading
import uuid
from typing import Any, Dict, List, Optional
from dateutil.relativedelta import relativedelta
from django.db import connection, transaction
from django.utils import timezone as django_timezone

from apps.authentication.models import User
from apps.users.services import StreakService, XPService
from shared.cache import (
    invalidate_dashboard_reports_caches,
    invalidate_exam_caches,
    sync_cache_delete_many,
    sync_cache_get,
    sync_cache_set,
)
from ..models import ActivitySubmission, TrimestralExam
from .config import (
    CEFR_OFFICIAL_GUIDELINES_URL,
    LEVEL_ORDER,
    get_cefr_level_specs,
    is_user_authorized,
)
from .evaluators import evaluate_speaking_with_gemini, evaluate_writing_with_ai
from .generator import ExamGeneratorService

logger = logging.getLogger(__name__)


class TrimestralExamService:
    """
    Gerenciamento do ciclo de vida dos exames trimestrais (exatamente a cada 3 meses).
    Inclui pré-geração em segundo plano para carregamento instantâneo e avaliação de fala via Gemini.
    """

    _pregenerating_users = set()

    @classmethod
    def pregenerate_exam_in_background(
        cls, username: str, level: str, count: int = 10
    ) -> None:
        """
        Pré-gera o exame trimestral em segundo plano para que fique 100% pronto
        quando o aluno acessar a página de exames.
        """
        if username in cls._pregenerating_users:
            return
        cls._pregenerating_users.add(username)

        def _worker():
            try:
                # Se já foi criado enquanto aguardava, encerra
                if TrimestralExam.objects.filter(
                    username=username, status__in=["ready", "in_progress"]
                ).exists():
                    return
                logger.info(
                    f"[TrimestralExamService] Iniciando pré-geração em segundo plano para {username} ({level})..."
                )
                questions = ExamGeneratorService.generate_trimestral_questions(
                    level=level,
                    num_questions=count,
                    username=username,
                )
                new_exam = TrimestralExam.objects.create(
                    id=uuid.uuid4(),
                    username=username,
                    level=level,
                    status="ready",
                    questions=questions,
                    total_questions=len(questions),
                    started_at=django_timezone.now(),
                )
                logger.info(
                    f"[TrimestralExamService] Exame pré-gerado em segundo plano com sucesso: {new_exam.id} para {username}."
                )
            except Exception as e:
                logger.error(
                    f"[TrimestralExamService] Falha na pré-geração em background para {username}: {e}",
                    exc_info=True,
                )
            finally:
                cls._pregenerating_users.discard(username)
                try:
                    from django.db import connection

                    connection.close()
                except Exception:
                    pass

        worker_thread = threading.Thread(target=_worker, daemon=True)
        worker_thread.start()

    @classmethod
    def get_status(cls, user: User) -> Dict[str, Any]:
        """
        Calcula a elegibilidade do aluno para o exame trimestral.
        Regra: exatamente 3 meses (relativedelta(months=3)) após a conclusão do último exame.
        Se elegível, dispara pré-geração em segundo plano para que o teste esteja pronto.
        """
        username = getattr(user, "username", "")
        level = getattr(user, "level", "A1") or "A1"

        # 1. Verificação de permissão de acesso ao exame trimestral
        if not is_user_authorized(username):
            return {
                "can_start": False,
                "status": "forbidden",
                "days_remaining": 999,
                "next_available_date": None,
                "last_exam_date": None,
                "active_exam_id": None,
                "current_level": level,
            }

        # 2. Verifica se há exame pronto ou em andamento
        active_exam = TrimestralExam.objects.filter(
            username=username,
            status__in=["in_progress", "ready"],
        ).first()

        if active_exam:
            return {
                "can_start": True,
                "status": active_exam.status,
                "days_remaining": 0,
                "next_available_date": active_exam.started_at,
                "last_exam_date": None,
                "active_exam_id": str(active_exam.id),
                "current_level": active_exam.level,
            }

        # 3. Verifica o último exame concluído
        last_exam = (
            TrimestralExam.objects.filter(
                username=username,
                status="completed",
            )
            .order_by("-completed_at")
            .first()
        )

        now = django_timezone.now()

        if not last_exam:
            # Primeiro exame trimestral do aluno: liberado imediatamente!
            # Dispara pré-geração em background para já deixar pronto
            cls.pregenerate_exam_in_background(username=username, level=level, count=10)
            return {
                "can_start": True,
                "status": "available",
                "days_remaining": 0,
                "next_available_date": now,
                "last_exam_date": None,
                "active_exam_id": None,
                "current_level": level,
            }

        last_date = last_exam.completed_at or last_exam.created_at
        next_available_date = last_date + relativedelta(months=3)
        delta_seconds = (next_available_date - now).total_seconds()
        days_remaining = max(0, int(delta_seconds // 86400))

        last_feedback = (
            last_exam.feedback if isinstance(last_exam.feedback, dict) else {}
        )
        last_exam_evolution = {
            "score": last_exam.score,
            "level": last_exam.level,
            "total_questions": last_exam.total_questions,
            "completed_at": last_exam.completed_at,
            "summary": last_feedback.get("summary", ""),
            "can_do_statements": last_feedback.get("can_do_statements", []),
            "skills_breakdown": last_feedback.get("skills_breakdown", {}),
            "points_to_improve": last_feedback.get("points_to_improve", []),
        }

        if now >= next_available_date:
            # Trimestre atingido: dispara pré-geração em background
            cls.pregenerate_exam_in_background(username=username, level=level, count=10)
            return {
                "can_start": True,
                "status": "available",
                "days_remaining": 0,
                "next_available_date": next_available_date,
                "last_exam_date": last_date,
                "active_exam_id": None,
                "current_level": level,
                "last_exam_evolution": last_exam_evolution,
            }

        return {
            "can_start": False,
            "status": "locked",
            "days_remaining": days_remaining,
            "next_available_date": next_available_date,
            "last_exam_date": last_date,
            "active_exam_id": None,
            "current_level": level,
            "last_exam_evolution": last_exam_evolution,
        }

    @classmethod
    def _ensure_exam_has_writing(cls, exam: TrimestralExam) -> TrimestralExam:
        """
        Garante que exames pré-gerados ou em andamento no banco sempre possuam
        ao menos 1 questão de writing e 1 de speaking calibradas para o nível,
        e que as alternativas de múltipla escolha estejam devidamente distribuídas (não todas em A).
        """
        qs = exam.questions or []
        has_writing = any(
            str(q.get("type", "")).lower().strip() == "writing" for q in qs
        )
        has_speaking = any(
            str(q.get("type", "")).lower().strip() == "speaking" for q in qs
        )

        # Se todas as questões de múltipla escolha estiverem presas no índice 0 (A),
        # embaralha uniformemente preservando probabilidade natural para a letra A.
        mc_questions = [
            q
            for q in qs
            if str(q.get("type", "")).lower().strip() not in ("writing", "speaking")
            and isinstance(q.get("options"), list)
            and len(q.get("options")) > 1
        ]
        options_fixed = False
        if len(mc_questions) >= 3 and all(
            q["options"][0] == q.get("correct_answer") for q in mc_questions
        ):
            for q in mc_questions:
                shuffled = list(q["options"])
                random.shuffle(shuffled)
                q["options"] = shuffled
            options_fixed = True

        if not has_writing or not has_speaking or options_fixed:
            if not has_writing or not has_speaking:
                target_len = len(qs) if len(qs) >= 8 else 10
                updated_qs = ExamGeneratorService._normalize_questions(
                    qs, target_len, exam.level or "A1"
                )
                exam.questions = updated_qs
                exam.total_questions = len(updated_qs)
            else:
                exam.questions = qs
            exam.save(update_fields=["questions", "total_questions"])
        return exam

    @classmethod
    def start_or_get_exam(
        cls,
        user: User,
        num_questions: int = 10,
        force: bool = False,
    ) -> Dict[str, Any]:
        """
        Inicia ou recupera um exame trimestral.
        Se já houver um exame pré-gerado (status='ready'), ativa-o instantaneamente.
        """
        username = getattr(user, "username", "")
        level = getattr(user, "level", "A1") or "A1"

        if not is_user_authorized(username):
            raise PermissionError(
                "Exames trimestrais estão em fase de testes e restritos aos desenvolvedores."
            )

        # Verifica se há exame pronto (pré-gerado pela IA em background)
        ready_exam = TrimestralExam.objects.filter(
            username=username,
            status="ready",
        ).first()

        # Se o exame pré-gerado for de nível diferente do aluno atual, descarta-o
        if ready_exam and ready_exam.level != level:
            ready_exam.status = "expired"
            ready_exam.save(update_fields=["status"])
            invalidate_exam_caches(username)
            ready_exam = None

        if ready_exam and not force:
            # Se houver alguma questão reprovada pelo admin ainda não corrigida, substitui via IA antes de ativar
            r_qs = list(ready_exam.questions or [])
            replaced_any = False
            for idx_q, rq in enumerate(r_qs):
                if rq.get("approval_status") == "rejected":
                    try:
                        note = (
                            rq.get("admin_notes")
                            or "Create a clearer, well-calibrated alternative question for this level."
                        )
                        r_qs[idx_q] = (
                            ExamGeneratorService.improve_single_question_with_ai(
                                level=ready_exam.level or level,
                                question_obj=rq,
                                suggestion=note,
                                username=username,
                            )
                        )
                        replaced_any = True
                    except Exception as rep_err:
                        logger.warning(
                            f"[TrimestralExamService] Falha ao substituir questão rejeitada {rq.get('id')}: {rep_err}"
                        )
            if replaced_any:
                ready_exam.questions = r_qs
                ready_exam.save(update_fields=["questions"])

            ready_exam = cls._ensure_exam_has_writing(ready_exam)
            ready_exam.status = "in_progress"
            ready_exam.started_at = django_timezone.now()
            ready_exam.save(update_fields=["status", "started_at"])
            invalidate_exam_caches(username)
            logger.info(
                f"[TrimestralExamService] Exame pré-gerado {ready_exam.id} ativado para {username}."
            )
            return cls._format_exam_start_payload(ready_exam)

        # Verifica se já existe um exame em andamento
        active_exam = TrimestralExam.objects.filter(
            username=username,
            status="in_progress",
        ).first()

        # Se o exame em andamento for de nível diferente do aluno atual, expira-o
        if active_exam and active_exam.level != level:
            active_exam.status = "expired"
            active_exam.save(update_fields=["status"])
            invalidate_exam_caches(username)
            active_exam = None

        if active_exam and not force:
            active_exam = cls._ensure_exam_has_writing(active_exam)
            return cls._format_exam_start_payload(active_exam)

        # Se for iniciar novo do zero, verifica elegibilidade
        if not force:
            status_info = cls.get_status(user)
            if not status_info.get("can_start"):
                raise ValueError(
                    f"Exame ainda não disponível. Faltam {status_info.get('days_remaining', 0)} dias para o próximo trimestre."
                )

        # Se force=True e havia anterior aberto, expira-o
        if active_exam and force:
            active_exam.status = "expired"
            active_exam.save(update_fields=["status"])

        # Gera novo exame com a IA baseado no nível atual e atividades concluídas pelo aluno
        num_questions = max(8, min(15, num_questions))
        questions = ExamGeneratorService.generate_trimestral_questions(
            level=level,
            num_questions=num_questions,
            username=username,
        )

        new_exam = TrimestralExam.objects.create(
            id=uuid.uuid4(),
            username=username,
            level=level,
            status="in_progress",
            questions=questions,
            total_questions=len(questions),
            started_at=django_timezone.now(),
        )

        invalidate_exam_caches(username)
        logger.info(
            f"[TrimestralExamService] Novo exame {new_exam.id} iniciado para {username} ({level})."
        )
        return cls._format_exam_start_payload(new_exam)

    @classmethod
    def get_current_active_exam(cls, user: User) -> Optional[Dict[str, Any]]:
        """Recupera o exame em andamento do aluno se ele atualizar a tela."""
        username = getattr(user, "username", "")
        level = getattr(user, "level", "A1") or "A1"
        if not is_user_authorized(username):
            return None

        active_exam = TrimestralExam.objects.filter(
            username=username,
            status__in=["in_progress", "ready"],
        ).first()

        if not active_exam:
            return None

        # Se o nível do exame for diferente do aluno, expira
        if active_exam.level != level:
            active_exam.status = "expired"
            active_exam.save(update_fields=["status"])
            invalidate_exam_caches(username)
            return None

        active_exam = cls._ensure_exam_has_writing(active_exam)
        return cls._format_exam_start_payload(active_exam)

    @classmethod
    def submit_exam(
        cls,
        user: User,
        exam_id: str,
        answers: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """
        Recebe as respostas do aluno, avalia questões orais via Google Gemini,
        efetua a correção e agenda o próximo teste para 3 meses à frente.
        Tudo 100% em inglês pedagógico.
        """
        username = getattr(user, "username", "")
        if not is_user_authorized(username):
            raise PermissionError("Acesso não autorizado aos testes trimestrais.")

        with transaction.atomic():
            exam = (
                TrimestralExam.objects.select_for_update()
                .filter(
                    id=exam_id,
                    username=username,
                    status__in=["in_progress", "ready"],
                )
                .first()
            )
            if not exam:
                raise ValueError("Exame não encontrado ou já concluído anteriormente.")
            prev_status = exam.status
            claimed = TrimestralExam.objects.filter(
                id=exam.id,
                username=username,
                status__in=["in_progress", "ready"],
            ).update(status="grading")
            if claimed != 1:
                raise ValueError("Exame já está sendo corrigido ou já foi concluído.")

        try:
            res = cls._grade_and_complete_exam(user, exam, answers, answers_map=None)
            return res
        except Exception:
            TrimestralExam.objects.filter(
                id=exam.id,
                username=username,
                status="grading",
            ).update(status=prev_status)
            raise

    @classmethod
    def _grade_and_complete_exam(
        cls,
        user: User,
        exam: TrimestralExam,
        answers: List[Dict[str, Any]],
        answers_map: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        username = getattr(user, "username", "")

        # Mapa de respostas e áudios
        answers_map: Dict[str, str] = {}
        audio_map: Dict[str, str] = {}

        for ans in answers:
            q_id = str(ans.get("question_id", "")).strip()
            val = str(ans.get("answer", "")).strip()
            audio_val = ans.get("audio_data")
            if q_id:
                answers_map[q_id] = val
                if audio_val and isinstance(audio_val, str):
                    audio_map[q_id] = audio_val

        prof = getattr(user, "profile", {}) if hasattr(user, "profile") else {}
        if isinstance(prof, dict):
            user_accent = (
                prof.get("preferred_accent")
                or prof.get("accent")
                or getattr(user, "preferred_accent", None)
                or "en-US"
            )
        else:
            user_accent = getattr(user, "preferred_accent", None) or "en-US"
        questions = exam.questions or []
        corrections = []
        total_points = 0
        earned_points = 0

        reading_correct = 0
        reading_total = 0

        for q in questions:
            q_id = q.get("id", "")
            q_type = str(q.get("type", "")).strip().lower()
            q_text = q.get("question", "")
            correct_val = str(q.get("correct_answer", "")).strip()
            explanation = q.get("explanation", "")
            points = int(q.get("points", 10))
            total_points += points

            student_val = answers_map.get(q_id, "")
            audio_val = audio_map.get(q_id, "")

            # Fallback caso o áudio em base64 tenha vindo no campo answer
            if (
                not audio_val
                and student_val
                and ("data:audio" in student_val or len(student_val) > 200)
            ):
                audio_val = student_val

            is_speaking = "speak" in q_type or "oral" in q_type or "speech" in q_type
            is_writing = (
                "writ" in q_type or "essay" in q_type or "composition" in q_type
            )

            if is_speaking:
                # Avaliação de fala com Gemini multimodal
                speaking_eval = evaluate_speaking_with_gemini(
                    audio_data=audio_val,
                    question_prompt=q_text,
                    level=exam.level or "B1",
                    accent=user_accent,
                )
                is_correct = speaking_eval["passed"]
                transcription = speaking_eval.get("transcription", "")
                score_pct = speaking_eval.get("score", 0)
                item_points = points if is_correct else int(points * (score_pct / 100))
                earned_points += item_points

                if transcription:
                    student_display = (
                        f'Spoken: "{transcription}" (Score: {score_pct}/100)'
                    )
                elif audio_val and len(audio_val) > 50:
                    student_display = (
                        f"Audio response recorded (Score: {score_pct}/100)"
                    )
                else:
                    student_display = "No audio recorded"

                explanation_display = speaking_eval.get("feedback") or explanation

                corrections.append(
                    {
                        "question_id": q_id,
                        "question": q_text,
                        "type": "speaking",
                        "student_answer": student_display,
                        "correct_answer": "Spoken English response answering the prompt",
                        "is_correct": is_correct,
                        "points_earned": item_points,
                        "explanation": explanation_display,
                        "improvements": speaking_eval.get("improvements", []),
                    }
                )
            elif is_writing:
                specs_lvl = get_cefr_level_specs(exam.level or "A1")
                min_w = int(
                    q.get("min_words") or specs_lvl.get("writing_min_words", 25)
                )
                max_w = int(
                    q.get("max_words") or specs_lvl.get("writing_max_words", 60)
                )
                writing_eval = evaluate_writing_with_ai(
                    student_text=student_val,
                    question_prompt=q_text,
                    level=exam.level or "A1",
                    min_words=min_w,
                    max_words=max_w,
                )
                is_correct = writing_eval["passed"]
                score_pct = writing_eval.get("score", 0)
                pts10 = writing_eval.get("points_out_of_10", round(score_pct / 10))
                item_points = int(round(points * (pts10 / 10.0)))
                earned_points += item_points

                student_display = (
                    f"{student_val} (Score: {pts10}/10)"
                    if student_val
                    else "(not answered)"
                )
                improved_ver = (
                    writing_eval.get("improved_version")
                    or "Original paragraph in English meeting CEFR criteria"
                )
                explanation_display = writing_eval.get("feedback") or explanation

                corrections.append(
                    {
                        "question_id": q_id,
                        "question": q_text,
                        "type": "writing",
                        "student_answer": student_display,
                        "correct_answer": improved_ver,
                        "is_correct": is_correct,
                        "points_earned": item_points,
                        "explanation": explanation_display,
                        "improvements": writing_eval.get("improvements", []),
                    }
                )
            else:
                is_correct = (student_val.lower() == correct_val.lower()) and bool(
                    student_val
                )
                if q_type == "reading":
                    reading_total += 1
                    if is_correct:
                        reading_correct += 1

                item_points = points if is_correct else 0
                earned_points += item_points

                corrections.append(
                    {
                        "question_id": q_id,
                        "question": q_text,
                        "type": q_type,
                        "student_answer": student_val or "(not answered)",
                        "correct_answer": correct_val,
                        "is_correct": is_correct,
                        "points_earned": item_points,
                        "explanation": explanation,
                    }
                )

        # Score geral de 0 a 100 (avaliação menos agressiva para A1, A2 e B1)
        current_level = exam.level.upper() if exam.level else "A1"
        pass_threshold = 60 if current_level in ("A1", "A2", "B1") else 70
        score = (
            int(round((earned_points / total_points) * 100)) if total_points > 0 else 0
        )
        passed = score >= pass_threshold

        # Progressão de Nível CEFR
        recommended_level = None
        if score >= 85 and current_level in LEVEL_ORDER:
            curr_idx = LEVEL_ORDER.index(current_level)
            if curr_idx < len(LEVEL_ORDER) - 1:
                recommended_level = LEVEL_ORDER[curr_idx + 1]

        # Feedback Pedagógico Oficial em Inglês (Teacher Tati)
        if score >= 90:
            summary_feedback = (
                f"Outstanding performance! You demonstrated solid mastery of {current_level} level. "
                f"You scored {score}% with excellent comprehension and accuracy across all skills. "
                f"You are well prepared to advance to new challenges!"
            )
        elif passed:
            summary_feedback = (
                f"Great job! You passed the {current_level} quarterly exam with an encouraging score of {score}%. "
                f"Your foundation in reading, vocabulary, and grammar is progressing well. "
                f"Check the suggested improvements below to keep strengthening your writing and speaking!"
            )
        else:
            summary_feedback = (
                f"Great effort completing your {current_level} quarterly exam ({score}%)! "
                f"Every step builds your confidence in English. Review the constructive tips below on grammar, "
                f"vocabulary, reading comprehension, and listening so we can strengthen these areas together."
            )

        now = django_timezone.now()
        next_exam_date = now + relativedelta(months=3)

        # Gamificação e XP proporcional à quantidade de questões/pontos que o aluno acertou (0 a 100 XP)
        xp_earned = max(0, score)
        try:
            if xp_earned > 0:
                XPService.award_xp(
                    user, xp_earned, f"Quarterly CEFR Exam {current_level}"
                )
            StreakService.record_activity(user)
        except Exception as e:
            logger.warning(f"[TrimestralExamService] Erro ao creditar XP: {e}")

        # Computa métricas de evolução (Can-Do statements do CEFR e habilidades dominadas)
        corrections_map = {c["question_id"]: c["is_correct"] for c in corrections}
        evolution = cls._compute_evolution_skills(
            questions, corrections_map, current_level
        )
        for c in corrections:
            for tip in c.get("improvements") or []:
                if tip and tip not in evolution["points_to_improve"]:
                    evolution["points_to_improve"].append(tip)

        prev_fb = exam.feedback if isinstance(exam.feedback, dict) else {}

        # Salva o Exame como Concluído somente se ainda estiver em estado "grading" (garante idempotência)
        with transaction.atomic():
            exam_locked = (
                TrimestralExam.objects.select_for_update()
                .filter(id=exam.id, username=username, status="grading")
                .first()
            )
            if not exam_locked:
                raise ValueError("Exame já concluído anteriormente.")
            exam_locked.status = "completed"
            exam_locked.score = score
            exam_locked.passed = passed
            exam_locked.answers = answers_map
            exam_locked.feedback = {
                "summary": summary_feedback,
                "reading_score": f"{reading_correct}/{reading_total}",
                "recommended_level": recommended_level,
                "earned_points": earned_points,
                "total_points": total_points,
                "xp_earned": xp_earned,
                "can_do_statements": evolution["can_do_statements"],
                "skills_breakdown": evolution["skills_breakdown"],
                "points_to_improve": evolution["points_to_improve"],
                "corrections": corrections,
                "speaking_audio_map": {
                    k: v for k, v in audio_map.items() if v and len(v) < 2_500_000
                },
                "review_meta": prev_fb.get("review_meta", {}),
            }
            exam_locked.completed_at = now
            exam_locked.save()
            exam = exam_locked

        # Registra no histórico de atividades
        try:
            ActivitySubmission.objects.create(
                username=username,
                activity_type="trimestral_exam",
                score=score,
                status="completed",
                metadata={
                    "exam_id": str(exam.id),
                    "level": current_level,
                    "passed": passed,
                    "score": score,
                    "xp_earned": xp_earned,
                    "next_exam_date": next_exam_date.isoformat(),
                    "can_do_count": len(evolution["can_do_statements"]),
                },
            )
        except Exception as e:
            logger.warning(
                f"[TrimestralExamService] Erro ao salvar ActivitySubmission: {e}"
            )

        logger.info(
            f"[TrimestralExamService] Exame {exam.id} submetido por {username}: Score={score}%, Passed={passed}."
        )

        # Invalidate exam, report, trail, and weekly caches BEFORE broadcasting WebSocket updates
        invalidate_exam_caches(username)
        invalidate_dashboard_reports_caches(username)
        sync_cache_delete_many([f"user_trail_{username}", f"user_goals_{username}"])

        # Broadcast live WebSocket updates to teachers, student, and leaderboard
        try:
            from apps.notifications.realtime.websocket import (
                notify_all_users,
                notify_teacher,
                notify_user,
            )

            exam_ws_data = {
                "student_username": username,
                "exam_id": str(exam.id),
                "action": "submitted",
                "score": score,
                "passed": passed,
                "level": current_level,
            }
            notify_teacher("exam_updated", exam_ws_data)
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "exams",
                    "action": "submitted",
                    "student_username": username,
                },
            )
            notify_teacher(
                "dashboard_updated",
                {
                    "section": "reports",
                    "action": "exam_submitted",
                    "student_username": username,
                },
            )
            notify_teacher(
                "learning_trail_updated",
                {"student_username": username, "action": "exam_submitted"},
            )
            notify_user(username, "exam_updated", exam_ws_data)
            notify_user(
                username,
                "user_stats_updated",
                {"username": username, "xp_earned": xp_earned},
            )
            notify_all_users(
                "competition_updated", {"username": username, "xp_earned": xp_earned}
            )
        except Exception as ws_err:
            logger.debug(
                f"[TrimestralExamService] Warning broadcasting exam submit WS: {ws_err}"
            )

        return {
            "exam_id": str(exam.id),
            "score": score,
            "passed": passed,
            "recommended_level": recommended_level,
            "xp_earned": xp_earned,
            "next_exam_date": next_exam_date,
            "summary_feedback": summary_feedback,
            "can_do_statements": evolution["can_do_statements"],
            "points_to_improve": evolution["points_to_improve"],
            "skills_breakdown": evolution["skills_breakdown"],
            "corrections": corrections,
        }

    @classmethod
    def _compute_evolution_skills(
        cls,
        questions: List[Dict[str, Any]],
        corrections_map: Dict[str, bool],
        level: str,
    ) -> Dict[str, Any]:
        """Calcula habilidades dominadas e Can-Do statements em inglês baseados no CEFR."""
        skills = {
            "reading": {"correct": 0, "total": 0, "label": "Reading & Comprehension"},
            "grammar": {"correct": 0, "total": 0, "label": "Applied Grammar"},
            "vocabulary": {"correct": 0, "total": 0, "label": "Vocabulary & Usage"},
            "listening": {"correct": 0, "total": 0, "label": "Listening Comprehension"},
            "writing": {
                "correct": 0,
                "total": 0,
                "label": "Written Expression & Composition",
            },
            "speaking": {
                "correct": 0,
                "total": 0,
                "label": "Oral Expression & Speaking",
            },
        }

        for q in questions:
            q_type = q.get("type", "reading").lower()
            if q_type not in skills:
                skills[q_type] = {
                    "correct": 0,
                    "total": 0,
                    "label": q_type.capitalize(),
                }
            skills[q_type]["total"] += 1

            q_id = q.get("id")
            if corrections_map.get(q_id, False):
                skills[q_type]["correct"] += 1

        can_do_statements = []
        points_to_improve = []
        skills_breakdown = {}

        for s_key, s_data in skills.items():
            if s_data["total"] > 0:
                pct = int((s_data["correct"] / s_data["total"]) * 100)
                skills_breakdown[s_key] = {
                    "label": s_data["label"],
                    "correct": s_data["correct"],
                    "total": s_data["total"],
                    "percentage": pct,
                }
                if s_key == "reading":
                    if pct >= 70:
                        can_do_statements.append(
                            "Understands main ideas and specific details in clear everyday English texts."
                        )
                        can_do_statements.append(
                            "Identifies key factual information accurately in multiple-choice questions."
                        )
                    else:
                        points_to_improve.append(
                            "Reading comprehension and attention to specific details in short passages."
                        )
                elif s_key == "grammar":
                    if pct >= 70:
                        can_do_statements.append(
                            "Accurately applies core tenses and essential sentence structures for the level."
                        )
                    else:
                        points_to_improve.append(
                            "Review of verb conjugations and essential sentence structures."
                        )
                elif s_key == "vocabulary":
                    if pct >= 70:
                        can_do_statements.append(
                            "Demonstrates practical command of high-frequency words and level-appropriate collocations."
                        )
                    else:
                        points_to_improve.append(
                            "Vocabulary expansion and collocation practice in Vocabulary exercises."
                        )
                elif s_key == "listening":
                    if pct >= 70:
                        can_do_statements.append(
                            "Comprehends spoken dialogues, announcements, and everyday oral instructions."
                        )
                    else:
                        points_to_improve.append(
                            "Active listening practice with spoken dialogues and Listening exercises."
                        )
                elif s_key == "writing":
                    if pct >= 70:
                        can_do_statements.append(
                            "Produces coherent, well-structured written paragraphs with level-appropriate grammar and vocabulary."
                        )
                    else:
                        points_to_improve.append(
                            "Written paragraph composition, verb agreement, and sentence construction."
                        )
                elif s_key == "speaking":
                    if pct >= 70:
                        can_do_statements.append(
                            "Expresses thoughts orally with clarity, relevant vocabulary, and natural delivery."
                        )
                    else:
                        points_to_improve.append(
                            "Spoken fluency and pronunciation practice in Pronunciation Practice."
                        )

        if not can_do_statements:
            can_do_statements.append(
                f"Actively completed the quarterly evaluation for level {level}."
            )

        return {
            "skills_breakdown": skills_breakdown,
            "can_do_statements": can_do_statements,
            "points_to_improve": points_to_improve,
        }

    @classmethod
    def _reconstruct_corrections(cls, exam: TrimestralExam) -> List[Dict[str, Any]]:
        """
        Gera ou reconstrói a lista detalhada de correções questão por questão,
        mesmo para exames concluídos no passado sem a chave 'corrections' gravada.
        """
        fb = exam.feedback if isinstance(exam.feedback, dict) else {}
        if fb.get("corrections") and isinstance(fb["corrections"], list):
            return fb["corrections"]

        questions = exam.questions or []
        answers_map = exam.answers or {}
        corrections = []

        for q in questions:
            q_id = str(q.get("id", ""))
            q_type = str(q.get("type", "")).strip().lower()
            q_text = q.get("question", "")
            correct_val = str(q.get("correct_answer", "")).strip()
            explanation = q.get("explanation", "")
            points = int(q.get("points", 10))

            student_val = answers_map.get(q_id, "")
            is_speaking = "speak" in q_type or "oral" in q_type or "speech" in q_type
            is_writing = (
                "writ" in q_type or "essay" in q_type or "composition" in q_type
            )

            if is_speaking:
                has_audio = bool(student_val and len(student_val) > 20)
                student_display = (
                    f'Recorded: "{student_val}"'
                    if (student_val and not student_val.startswith("data:"))
                    else (
                        "Audio response recorded" if has_audio else "No audio recorded"
                    )
                )
                corrections.append(
                    {
                        "question_id": q_id,
                        "question": q_text,
                        "type": "speaking",
                        "student_answer": student_display,
                        "correct_answer": "Spoken English response answering the prompt",
                        "is_correct": bool(student_val),
                        "points_earned": points if student_val else 0,
                        "explanation": explanation
                        or "Evaluated on CEFR spoken communicative competence.",
                    }
                )
            elif is_writing:
                has_text = bool(student_val and len(student_val.strip().split()) >= 3)
                corrections.append(
                    {
                        "question_id": q_id,
                        "question": q_text,
                        "type": "writing",
                        "student_answer": student_val or "(not answered)",
                        "correct_answer": "Original written paragraph in English",
                        "is_correct": has_text,
                        "points_earned": points if has_text else 0,
                        "explanation": explanation
                        or "Evaluated on grammar, sentence construction, vocabulary, coherence, and task completion (punctuation excluded).",
                    }
                )
            else:
                is_correct = (student_val.lower() == correct_val.lower()) and bool(
                    student_val
                )
                corrections.append(
                    {
                        "question_id": q_id,
                        "question": q_text,
                        "type": q_type,
                        "student_answer": student_val or "(not answered)",
                        "correct_answer": correct_val,
                        "is_correct": is_correct,
                        "points_earned": points if is_correct else 0,
                        "explanation": explanation,
                    }
                )
        return corrections

    @classmethod
    def get_history(cls, user: User) -> List[Dict[str, Any]]:
        """Retorna os exames trimestrais concluídos do aluno com dados de evolução e correções completas."""
        username = getattr(user, "username", "")
        if not is_user_authorized(username):
            return []

        exams = TrimestralExam.objects.filter(
            username=username,
            status="completed",
        ).order_by("-completed_at")

        history = []
        for e in exams:
            fb = e.feedback if isinstance(e.feedback, dict) else {}
            raw_corrections = fb.get("corrections") or cls._reconstruct_corrections(e)
            t_comments = (
                fb.get("teacher_question_comments")
                if isinstance(fb.get("teacher_question_comments"), dict)
                else {}
            )
            enriched_corrections = []
            for idx, c in enumerate(raw_corrections or [], start=1):
                c_dict = dict(c) if isinstance(c, dict) else {}
                qid = str(c_dict.get("question_id") or f"q{idx}")
                c_dict["teacher_comment"] = str(t_comments.get(qid) or "")
                enriched_corrections.append(c_dict)
            summary_text = fb.get("summary", "")
            history.append(
                {
                    "id": str(e.id),
                    "exam_id": str(e.id),
                    "level": e.level,
                    "score": e.score,
                    "passed": e.passed,
                    "xp_earned": fb.get("xp_earned", e.score),
                    "completed_at": e.completed_at,
                    "total_questions": e.total_questions,
                    "ai_score": (
                        fb.get("ai_score")
                        if fb.get("ai_score") is not None
                        else e.score
                    ),
                    "teacher_score": fb.get("teacher_score"),
                    "teacher_feedback": fb.get("teacher_feedback") or "",
                    "teacher_question_comments": t_comments,
                    "teacher_graded_at": fb.get("teacher_graded_at"),
                    "teacher_graded_by": fb.get("teacher_graded_by"),
                    "is_teacher_graded": (
                        fb.get("teacher_score") is not None
                        or bool(fb.get("teacher_feedback"))
                        or bool(t_comments)
                    ),
                    "feedback": summary_text,
                    "summary_feedback": summary_text,
                    "can_do_statements": fb.get("can_do_statements", []),
                    "skills_breakdown": fb.get("skills_breakdown", {}),
                    "points_to_improve": fb.get("points_to_improve", []),
                    "corrections": enriched_corrections,
                    "questions": e.questions or [],
                    "answers": e.answers or {},
                }
            )
        return history

    @classmethod
    def get_exam_detail(cls, user: User, exam_id: str) -> Optional[Dict[str, Any]]:
        """Retorna os detalhes completos de um exame específico para revisão pedagógica."""
        username = getattr(user, "username", "")
        if not is_user_authorized(username):
            return None

        exam = TrimestralExam.objects.filter(
            id=exam_id,
            username=username,
            status="completed",
        ).first()

        if not exam:
            return None

        fb = exam.feedback if isinstance(exam.feedback, dict) else {}
        raw_corrections = fb.get("corrections") or cls._reconstruct_corrections(exam)
        t_comments = (
            fb.get("teacher_question_comments")
            if isinstance(fb.get("teacher_question_comments"), dict)
            else {}
        )
        enriched_corrections = []
        for idx, c in enumerate(raw_corrections or [], start=1):
            c_dict = dict(c) if isinstance(c, dict) else {}
            qid = str(c_dict.get("question_id") or f"q{idx}")
            c_dict["teacher_comment"] = str(t_comments.get(qid) or "")
            enriched_corrections.append(c_dict)
        summary_text = fb.get("summary", "")
        return {
            "id": str(exam.id),
            "exam_id": str(exam.id),
            "level": exam.level,
            "score": exam.score,
            "passed": exam.passed,
            "xp_earned": fb.get("xp_earned", exam.score),
            "completed_at": exam.completed_at,
            "total_questions": exam.total_questions,
            "ai_score": (
                fb.get("ai_score") if fb.get("ai_score") is not None else exam.score
            ),
            "teacher_score": fb.get("teacher_score"),
            "teacher_feedback": fb.get("teacher_feedback") or "",
            "teacher_question_comments": t_comments,
            "teacher_graded_at": fb.get("teacher_graded_at"),
            "teacher_graded_by": fb.get("teacher_graded_by"),
            "is_teacher_graded": (
                fb.get("teacher_score") is not None
                or bool(fb.get("teacher_feedback"))
                or bool(t_comments)
            ),
            "feedback": summary_text,
            "summary_feedback": summary_text,
            "can_do_statements": fb.get("can_do_statements", []),
            "skills_breakdown": fb.get("skills_breakdown", {}),
            "points_to_improve": fb.get("points_to_improve", []),
            "corrections": enriched_corrections,
            "questions": exam.questions or [],
            "answers": exam.answers or {},
        }

    @classmethod
    def _format_exam_start_payload(cls, exam: TrimestralExam) -> Dict[str, Any]:
        """Remove gabaritos e explicações antes de enviar ao frontend. Imagens removidas."""
        specs = get_cefr_level_specs(exam.level)
        masked_questions = []
        for q in exam.questions or []:
            q_type = str(q.get("type", "reading"))
            min_sec = q.get("min_seconds")
            max_sec = q.get("max_seconds")
            if q_type == "speaking" and (not min_sec or not max_sec):
                min_sec = specs.get("speaking_min_seconds", 15)
                max_sec = specs.get("speaking_limit_seconds", 30)

            min_w = q.get("min_words")
            max_w = q.get("max_words")
            if q_type == "writing" and (not min_w or not max_w):
                min_w = specs.get("writing_min_words", 25)
                max_w = specs.get("writing_max_words", 45)

            masked_questions.append(
                {
                    "id": str(q.get("id")),
                    "type": q_type,
                    "question": str(q.get("question", "")),
                    "points": int(q.get("points", 10)),
                    "options": (
                        q.get("options", [])
                        if q_type not in ("speaking", "writing")
                        else []
                    ),
                    "audio_url": q.get("audio_url"),
                    "audio_text": q.get("audio_text"),
                    "reading_text": q.get("reading_text"),
                    "image_url": None,  # Imagens removidas
                    "min_seconds": min_sec,
                    "max_seconds": max_sec,
                    "min_words": min_w,
                    "max_words": max_w,
                }
            )

        return {
            "exam_id": str(exam.id),
            "level": exam.level,
            "total_questions": len(masked_questions),
            "started_at": exam.started_at or django_timezone.now(),
            "questions": masked_questions,
        }

    @classmethod
    def reset_user_exams(cls, user: User) -> None:
        """Exclui os exames do usuário para possibilitar testes contínuos de desenvolvimento."""
        username = getattr(user, "username", "")
        if not is_user_authorized(username):
            return
        TrimestralExam.objects.filter(username=username).delete()
        ActivitySubmission.objects.filter(
            username=username, activity_type="trimestral_exam"
        ).delete()
        logger.info(
            f"[TrimestralExamService] Exames de {username} resetados para teste."
        )
