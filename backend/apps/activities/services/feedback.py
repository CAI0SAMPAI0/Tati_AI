import logging
import os
from datetime import datetime, timezone
from django.conf import settings
from shared.exceptions import DomainHttpError as HttpError

from ..models import StudentFeedback, DeveloperBugReport

logger = logging.getLogger(__name__)


class StudentFeedbackService:
    @staticmethod
    def create_feedback(student_username: str, data: dict) -> dict:
        from apps.authentication.models import User

        student_name = data.get("student_name") or ""
        cefr_level = data.get("cefr_level") or "A1"

        if not student_name or not data.get("cefr_level"):
            user = User.objects.filter(username=student_username).first()
            if user:
                if not student_name:
                    student_name = (
                        getattr(user, "name", None) or user.username or ""
                    ).strip()
                if not data.get("cefr_level") and getattr(user, "level", None):
                    cefr_level = str(user.level)

        feedback = StudentFeedback.objects.create(
            student_username=student_username,
            student_name=student_name,
            cefr_level=cefr_level.upper(),
            area=data.get("area", "general").lower(),
            activity_id=str(data.get("activity_id", "")),
            activity_title=str(data.get("activity_title", "")),
            rating=int(data.get("rating", 5)),
            comment=str(data.get("comment", "")).strip(),
            status="pending",
        )
        from shared.cache import invalidate_feedback_caches

        invalidate_feedback_caches(student_username)

        # Cria notificação persistente in-app + alerta em tempo real via WebSocket para a Professora Tatiana e equipe
        try:
            from apps.notifications.models import Notification
            from apps.notifications.realtime.websocket import (
                notify_teacher,
                notify_user,
            )
            from apps.notifications.services import NotificationDispatcher

            display_name = (student_name or student_username or "Student").strip()
            area_label = (feedback.area or "general").capitalize()
            level_label = (feedback.cefr_level or "A1").upper()
            comment_preview = (feedback.comment or "").strip()
            if len(comment_preview) > 160:
                comment_preview = comment_preview[:157].rstrip() + "..."

            notif_title = f"New feedback from {display_name}"
            notif_body = f"[{level_label} · {area_label}] {comment_preview}"

            staff_roles = [
                "professor",
                "professora",
                "teacher",
                "admin",
                "administrator",
                "programador",
                "programmer",
            ]
            staff_users = list(
                User.objects.filter(role__in=staff_roles).exclude(
                    username=student_username
                )
            )
            for staff_user in staff_users:
                try:
                    notif = Notification.objects.create(
                        username=staff_user.username,
                        category="student_feedback",
                        title=notif_title,
                        body=notif_body,
                        is_read=False,
                    )
                    notify_user(
                        staff_user.username,
                        "in_app_notification",
                        {
                            "id": str(notif.id),
                            "category": "student_feedback",
                            "title": notif.title,
                            "body": notif.body,
                            "is_read": False,
                            "target_url": "/dashboard?tab=feedbacks",
                            "created_at": (
                                notif.created_at.isoformat()
                                if notif.created_at
                                else datetime.now(timezone.utc).isoformat()
                            ),
                        },
                    )
                    NotificationDispatcher.send_push_to_user(
                        username=staff_user.username,
                        title=notif_title,
                        body=notif_body,
                        url="/dashboard?tab=feedbacks",
                        tag="student-feedback",
                    )
                except Exception as staff_notif_err:
                    logger.warning(
                        f"[StudentFeedback] Erro ao notificar staff {staff_user.username}: {staff_notif_err}"
                    )

            notify_teacher(
                "feedback_updated",
                {
                    "id": str(feedback.id),
                    "action": "created",
                    "student_username": student_username,
                },
            )
            notify_teacher(
                "dashboard_updated",
                {"section": "feedbacks", "action": "created", "id": str(feedback.id)},
            )
        except Exception as fb_notif_err:
            logger.warning(
                f"[StudentFeedback] Erro no despacho de notificações: {fb_notif_err}"
            )
        return {
            "success": True,
            "id": str(feedback.id),
            "message": "Feedback enviado para a Tatiana com sucesso!",
        }

    @staticmethod
    def list_feedbacks(
        level: str = None, area: str = None, student: str = None, status: str = None
    ) -> list[dict]:
        from django.db.models import Q
        from shared.cache import (
            get_cache_version,
            make_cache_segment,
            sync_cache_get,
            sync_cache_set,
        )

        ver = get_cache_version("dashboard_feedbacks_ver")
        cache_key = (
            f"dashboard_feedbacks_v{ver}_"
            f"{make_cache_segment(level)}_"
            f"{make_cache_segment(area)}_"
            f"{make_cache_segment(student, 'none')}_"
            f"{make_cache_segment(status)}"
        )
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        qs = StudentFeedback.objects.all().order_by("-created_at")

        if level and level.lower() != "all":
            qs = qs.filter(cefr_level__iexact=level.strip())

        if area and area.lower() != "all":
            qs = qs.filter(area__iexact=area.strip())

        if student and student.strip():
            term = student.strip()
            qs = qs.filter(
                Q(student_username__icontains=term) | Q(student_name__icontains=term)
            )

        if status and status.lower() != "all":
            qs = qs.filter(status__iexact=status.strip())

        results = []
        from apps.authentication.models import User

        usernames = list({f.student_username for f in qs if f.student_username})
        user_avatars = {}
        if usernames:
            for u in User.objects.filter(username__in=usernames):
                av = getattr(u, "avatar_url", "")
                if av and "default-avatar" not in av:
                    user_avatars[u.username] = av

        for f in qs:
            results.append(
                {
                    "id": str(f.id),
                    "username": f.student_username,
                    "student_username": f.student_username,
                    "student_name": f.student_name or f.student_username,
                    "student_avatar_url": user_avatars.get(f.student_username, ""),
                    "cefr_level": f.cefr_level,
                    "area": f.area,
                    "activity_id": f.activity_id,
                    "activity_title": f.activity_title,
                    "rating": f.rating,
                    "comment": f.comment,
                    "teacher_reply": f.teacher_reply,
                    "status": f.status,
                    "is_resolved": f.status == "resolved",
                    "created_at": f.created_at.isoformat() if f.created_at else None,
                }
            )
        sync_cache_set(cache_key, results, ttl=120)
        return results

    @staticmethod
    def list_student_feedbacks(student_username: str) -> list[dict]:
        from shared.cache import sync_cache_get, sync_cache_set

        cache_key = f"student_feedbacks_{str(student_username or '').strip().lower()}"
        cached = sync_cache_get(cache_key)
        if cached is not None:
            return cached

        qs = StudentFeedback.objects.filter(student_username=student_username).order_by(
            "-created_at"
        )
        results = []
        for f in qs:
            results.append(
                {
                    "id": str(f.id),
                    "student_username": f.student_username,
                    "student_name": f.student_name,
                    "cefr_level": f.cefr_level,
                    "area": f.area,
                    "activity_id": f.activity_id,
                    "activity_title": f.activity_title,
                    "rating": f.rating,
                    "comment": f.comment,
                    "teacher_reply": f.teacher_reply,
                    "status": f.status,
                    "created_at": f.created_at.isoformat() if f.created_at else None,
                    "updated_at": (
                        f.updated_at.isoformat()
                        if hasattr(f, "updated_at") and f.updated_at
                        else None
                    ),
                }
            )
        sync_cache_set(cache_key, results, ttl=120)
        return results

    @staticmethod
    def update_feedback(feedback_id: str, updates: dict) -> dict:
        from apps.authentication.models import User

        fb = StudentFeedback.objects.filter(id=feedback_id).first()
        if not fb:
            raise HttpError(404, "Feedback não encontrado.")
        if "status" in updates:
            fb.status = updates["status"]

        reply_added = False
        if "teacher_reply" in updates:
            new_reply = str(updates["teacher_reply"]).strip()
            if new_reply and new_reply != fb.teacher_reply:
                reply_added = True
            fb.teacher_reply = new_reply
            if new_reply and fb.status == "pending":
                fb.status = "reviewed"

        fb.save()
        from shared.cache import invalidate_feedback_caches

        invalidate_feedback_caches(fb.student_username)
        try:
            from apps.notifications.realtime.websocket import notify_teacher

            notify_teacher(
                "dashboard_updated",
                {"section": "feedbacks", "action": "updated", "id": str(fb.id)},
            )
        except Exception:
            pass

        # Se uma resposta foi fornecida ou atualizada, notifica o aluno via Notificação Interna, E-mail e Push
        if reply_added and fb.student_username:
            try:
                student = User.objects.filter(username=fb.student_username).first()
                if student:
                    student_first_name = (
                        (student.name or student.username or "Student")
                        .strip()
                        .split()[0]
                        .capitalize()
                    )
                    title = "Teacher Tatiana respondeu ao seu feedback!"
                    activity_name = fb.activity_title or fb.area.capitalize()
                    body = (
                        f"Olá, {student_first_name}! A Teacher Tatiana respondeu ao seu feedback sobre '{activity_name}'. "
                        "Acesse seu perfil para conferir."
                    )

                    # 1. In-App Notification + WebSocket em tempo real
                    from apps.notifications.services.eligibility import (
                        can_receive_system_notification,
                    )

                    if can_receive_system_notification(
                        student, channel="in_app", category="feedback_replies"
                    ):
                        try:
                            from apps.notifications.models import Notification
                            from apps.notifications.realtime.websocket import (
                                notify_user,
                            )

                            fb_notif = Notification.objects.create(
                                username=student.username,
                                category="feedback_reply",
                                title=title,
                                body=body,
                            )
                            notify_user(
                                student.username,
                                "in_app_notification",
                                {
                                    "id": str(fb_notif.id),
                                    "category": "feedback_reply",
                                    "title": title,
                                    "body": body,
                                    "is_read": False,
                                    "target_url": "/profile?tab=feedbacks",
                                    "created_at": (
                                        fb_notif.created_at.isoformat()
                                        if fb_notif.created_at
                                        else datetime.now(timezone.utc).isoformat()
                                    ),
                                },
                            )
                        except Exception as e:
                            logger.warning(
                                f"[FeedbackReply] Erro ao criar notificação in-app: {e}"
                            )

                    # 2. Push Notification (FCM / WebPush)
                    if can_receive_system_notification(
                        student, channel="push", category="feedback_replies"
                    ):
                        try:
                            from apps.notifications.services import (
                                NotificationDispatcher,
                            )

                            NotificationDispatcher.send_push_to_user(
                                student.username,
                                title=title,
                                body=body,
                                url="/profile?tab=feedbacks",
                                tag="feedback-reply",
                            )
                        except Exception as e:
                            logger.warning(
                                f"[FeedbackReply] Erro ao enviar push notification: {e}"
                            )

                    # 3. Email via Brevo
                    if can_receive_system_notification(
                        student, channel="email", category="feedback_replies"
                    ):
                        try:
                            from .emails import send_feedback_reply_email

                            send_feedback_reply_email(
                                to_email=student.email,
                                student_first_name=student_first_name,
                                activity_name=activity_name,
                                comment=fb.comment,
                                teacher_reply=fb.teacher_reply,
                                subject=title,
                            )
                        except Exception as e:
                            logger.warning(
                                f"[FeedbackReply] Erro ao enviar e-mail via Brevo: {e}"
                            )
            except Exception as outer_err:
                logger.warning(
                    f"[FeedbackReply] Erro geral ao notificar aluno: {outer_err}"
                )

        try:
            from apps.notifications.realtime.websocket import (
                notify_teacher,
                notify_user,
            )

            payload_ws = {
                "id": str(fb.id),
                "action": "updated",
                "status": fb.status,
                "student_username": fb.student_username,
            }
            notify_teacher("feedback_updated", payload_ws)
            notify_teacher(
                "dashboard_updated",
                {"section": "feedbacks", "action": "updated", "id": str(fb.id)},
            )
            if fb.student_username:
                notify_user(fb.student_username, "feedback_updated", payload_ws)
        except Exception:
            pass

        return {
            "success": True,
            "id": str(fb.id),
            "status": fb.status,
            "teacher_reply": fb.teacher_reply,
        }


class DeveloperBugService:
    @staticmethod
    def create_bug_report(user_info: dict, data: dict) -> dict:
        from .emails import send_developer_bug_report_email

        username = user_info.get("username", "anonymous")
        name = user_info.get("name") or user_info.get("first_name", "") or username
        email = user_info.get("email", "")

        title = str(data.get("title", "")).strip() or "Problema reportado por aluno"
        description = str(data.get("description", "")).strip()
        image_urls = data.get("image_urls") or []
        if isinstance(image_urls, str):
            image_urls = [image_urls]
        page_url = str(data.get("page_url", "")).strip()
        user_agent = str(data.get("user_agent", "")).strip()

        report = DeveloperBugReport.objects.create(
            student_username=username,
            student_name=name,
            student_email=email,
            title=title,
            description=description,
            image_urls=image_urls,
            page_url=page_url,
            user_agent=user_agent,
            status="open",
        )

        from shared.app_config import get_admin_notification_email

        dev_email = get_admin_notification_email()

        if dev_email:
            try:
                send_developer_bug_report_email(
                    to_email=dev_email,
                    report_id=str(report.id),
                    username=username,
                    name=name,
                    student_email=email,
                    title=title,
                    description=description,
                    image_urls=image_urls,
                    page_url=page_url,
                    user_agent=user_agent,
                )
            except Exception as e:
                logger.error(f"[DeveloperBugService] Erro ao enviar email de bug: {e}")

        return {
            "success": True,
            "id": str(report.id),
            "message": "Relatório enviado diretamente ao desenvolvedor com sucesso!",
        }
