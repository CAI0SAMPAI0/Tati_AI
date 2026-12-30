import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Optional

import httpx
from django.contrib.auth import get_user_model
from django.db.models import Q

from ..models import Notification, PushSubscription
from .email_service import BrevoEmailService
from .email_templates import build_new_activity_email_html
from .eligibility import (
    can_receive_system_notification,
    get_system_notifications_pause_until,
    is_system_notifications_paused,
)
from .whatsapp import WahaWhatsAppService

User = get_user_model()
logger = logging.getLogger(__name__)

STREAK_CATEGORIES = {
    "streak",
    "streaks",
    "streak_reminder",
    "streak_broken",
    "streak_milestone",
}


def is_streak_notification(category: str, title: str = "", body: str = "") -> bool:
    """
    Identifica notificações de ofensiva/streak que NÃO devem redirecionar ao clicar.
    """
    cat = (category or "").strip().lower()
    if cat in STREAK_CATEGORIES:
        return True
    title_l = (title or "").lower()
    body_l = (body or "").lower()
    if cat != "trophy":
        if "streak" in title_l or "ofensiva" in title_l:
            return True
        if cat == "achievements" and (
            "days in a row" in title_l or "study streak" in body_l
        ):
            return True
    return False


def resolve_notification_target_url(
    category: str,
    title: str = "",
    body: str = "",
    is_staff: bool = False,
) -> Optional[str]:
    """
    Determina a rota de destino no frontend para cada notificação in-app.
    Retorna None para notificações de streak (regra: clique apenas marca como lida, sem redirecionar).
    """
    if is_streak_notification(category, title, body):
        return None

    cat = (category or "").strip().lower()
    text = f"{title or ''} {body or ''}".lower()

    if cat in ("waha_alert", "whatsapp_alert"):
        return "/dashboard?tab=whatsapp"

    if cat in ("student_feedback", "feedback", "bug_report"):
        return "/dashboard?tab=feedbacks" if is_staff else "/profile?tab=feedbacks"

    if cat == "feedback_reply":
        return "/profile?tab=feedbacks"

    if cat in ("exam", "exams", "trimestral_exam"):
        return "/dashboard?tab=exams" if is_staff else "/exams"

    if cat in ("trophy", "achievements"):
        return "/achievements"

    if cat in ("ranking", "competition", "monthly_competition_close"):
        return "/competitions"

    if cat in ("weekly_report", "report"):
        return "/dashboard?tab=reports" if is_staff else "/progress"

    if cat in ("learning_trail", "trail", "goals"):
        return "/dashboard?tab=learning_trails" if is_staff else "/goals"

    if cat in ("pronunciation",):
        return "/pronunciation"

    if cat in ("vocabulary", "vocab"):
        return "/vocab"

    if cat in ("payment", "purchase", "hub", "material", "premium"):
        return (
            "/dashboard?tab=premium" if is_staff else "/activities/hub/meus-materiais"
        )

    if cat in ("new_activity", "activity", "correction", "ai_generation"):
        if any(k in text for k in ("exam", "prova", "simulado")):
            return "/dashboard?tab=exams" if is_staff else "/exams"
        if any(k in text for k in ("pronunciation", "pronúncia", "pronuncia")):
            return "/pronunciation"
        if any(k in text for k in ("podcast", "listening")):
            return "/listenings"
        if "vocab" in text:
            return "/vocab"
        return "/activities"

    if cat in ("nudge", "retention", "inactivity_nudge", "chat", "welcome"):
        return "/chat"

    if "feedback" in text:
        return "/dashboard?tab=feedbacks" if is_staff else "/profile?tab=feedbacks"
    if any(k in text for k in ("competition", "competi", "ranking", "leaderboard")):
        return "/competitions"
    if any(
        k in text for k in ("trophy", "troféu", "trofeu", "achievement", "conquista")
    ):
        return "/achievements"
    if any(k in text for k in ("exam", "prova", "trimestral")):
        return "/dashboard?tab=exams" if is_staff else "/exams"
    if any(k in text for k in ("report", "relatório", "relatorio")):
        return "/dashboard?tab=reports" if is_staff else "/progress"
    if any(
        k in text
        for k in (
            "activity",
            "atividade",
            "flashcard",
            "grammar",
            "quiz",
            "lição",
            "licao",
        )
    ):
        return "/activities"
    if any(k in text for k in ("pronunciation", "pronúncia", "pronuncia")):
        return "/pronunciation"
    if any(k in text for k in ("material", "compra", "purchase", "hub")):
        return (
            "/dashboard?tab=premium" if is_staff else "/activities/hub/meus-materiais"
        )

    return "/dashboard" if is_staff else "/chat"


class NotificationService:
    @staticmethod
    def list_notifications(user: User) -> List[dict]:
        is_staff = bool(
            getattr(user, "is_teacher", False) or getattr(user, "is_programmer", False)
        )
        notes = Notification.objects.filter(username=user.username)[:30]
        return [
            {
                "id": str(n.id),
                "category": n.category,
                "title": n.title,
                "body": n.body,
                "is_read": n.is_read,
                "created_at": n.created_at.isoformat() if n.created_at else None,
                "target_url": resolve_notification_target_url(
                    n.category, n.title, n.body, is_staff=is_staff
                ),
            }
            for n in notes
        ]

    @staticmethod
    def mark_all_as_read(user: User) -> dict:
        Notification.objects.filter(username=user.username, is_read=False).update(
            is_read=True
        )
        return {
            "ok": True,
            "message": "Todas as notificações foram marcadas como lidas.",
        }

    @staticmethod
    def mark_single_as_read(user: User, notif_id: str) -> dict:
        try:
            Notification.objects.filter(id=notif_id, username=user.username).update(
                is_read=True
            )
        except Exception:
            pass
        return {"ok": True, "message": "Notificação marcada como lida."}

    @staticmethod
    def register_push_subscription(user: User, data: dict) -> dict:
        p256dh = data.get("p256dh") or ""
        auth = data.get("auth") or ""
        keys = data.get("keys")
        if keys and isinstance(keys, dict):
            p256dh = keys.get("p256dh", p256dh)
            auth = keys.get("auth", auth)

        PushSubscription.objects.update_or_create(
            username=user.username,
            endpoint=data["endpoint"],
            defaults={
                "p256dh": p256dh,
                "auth": auth,
                "user_agent": data.get("user_agent") or "",
                "is_active": True,
            },
        )
        return {
            "ok": True,
            "message": "Dispositivo cadastrado para notificações WebPush.",
        }


def _send_fcm_v1_admin_sdk(
    fcm_token: str, title: str, body: str, url: str
) -> Optional[bool]:
    """
    Tenta enviar via Firebase Admin SDK (HTTP v1) usando o arquivo de credenciais JSON.
    Retorna True se enviou com sucesso, False se o token do dispositivo expirou, ou None se o JSON não foi encontrado.
    """
    try:
        import firebase_admin
        from firebase_admin import credentials, messaging
    except Exception as e:
        logger.warning(
            f"[FCM Admin SDK] Pacote firebase_admin não pôde ser importado: {e}"
        )
        return None

    try:
        if not firebase_admin._apps:
            json_str = os.getenv("FIREBASE_CREDENTIALS_JSON")
            if json_str and json_str.strip().startswith("{"):
                try:
                    cred_dict = json.loads(json_str.strip())
                    cred = credentials.Certificate(cred_dict)
                    firebase_admin.initialize_app(cred)
                except Exception as err:
                    logger.error(
                        f"[FCM Admin SDK] Erro ao carregar FIREBASE_CREDENTIALS_JSON: {err}"
                    )

            if not firebase_admin._apps:
                root_dir = str(Path(__file__).resolve().parents[4])
                json_candidates = [
                    os.getenv("FIREBASE_CREDENTIALS_PATH"),
                    os.getenv("GOOGLE_APPLICATION_CREDENTIALS"),
                    "device-streaming-fc45919f-firebase-adminsdk-fbsvc-1e7b2ed04e.json",
                    os.path.join(
                        root_dir,
                        "device-streaming-fc45919f-firebase-adminsdk-fbsvc-1e7b2ed04e.json",
                    ),
                ]
                cred_path = None
                for p in json_candidates:
                    if p and os.path.exists(p):
                        cred_path = p
                        break

                if cred_path:
                    cred = credentials.Certificate(cred_path)
                    firebase_admin.initialize_app(cred)

            if not firebase_admin._apps:
                return None

        message = messaging.Message(
            notification=messaging.Notification(title=title, body=body),
            data={"url": url, "title": title, "body": body},
            token=fcm_token,
            android=messaging.AndroidConfig(priority="high"),
        )
        response = messaging.send(message)
        logger.info(
            f"[FCM Admin SDK] Notificação enviada com sucesso via HTTP v1 API: {response}"
        )
        return True
    except Exception as exc:
        logger.warning(f"[FCM Admin SDK] Erro ao enviar via Admin SDK: {exc}")
        exc_str = str(exc).lower()
        if "notregistered" in exc_str or "unregistered" in exc_str:
            return False
        return True


class NotificationDispatcher:
    """
    Despachador central de notificações in-app e WebPush/FCM para o sistema operacional.
    """

    @staticmethod
    def get_vapid_keys() -> dict:
        public_key = os.getenv("VAPID_PUBLIC_KEY", "")
        private_key = os.getenv("VAPID_PRIVATE_KEY", "")
        contact = os.getenv("VAPID_CONTACT", "")
        return {
            "public_key": public_key,
            "private_key": private_key,
            "contact": contact,
        }

    @staticmethod
    def send_fcm_native_push(fcm_token: str, title: str, body: str, url: str) -> bool:
        """
        Envia notificação push para o app Android nativo (Flutter APK) via Firebase Cloud Messaging.
        Suporta Firebase Admin SDK (HTTP v1 JSON) e fallback para FCM Legacy Key.
        """
        v1_result = _send_fcm_v1_admin_sdk(fcm_token, title, body, url)
        if v1_result is not None:
            return v1_result

        fcm_server_key = os.getenv("FCM_SERVER_KEY") or os.getenv("FIREBASE_SERVER_KEY")
        if not fcm_server_key:
            logger.info(
                f"[FCM Native] Token detectado ({fcm_token[:15]}...). (Para envio em produção, configure FCM_SERVER_KEY no .env)."
            )
            return True

        if fcm_server_key.startswith("BBOj") or len(fcm_server_key) < 50:
            logger.warning(
                f"[FCM Native] FCM_SERVER_KEY no .env parece inválida (detectada chave VAPID/curta de {len(fcm_server_key)} chars). Requer FCM Legacy Server Key (AAAA...)."
            )
            return True

        url_endpoint = "https://fcm.googleapis.com/fcm/send"
        headers = {
            "Authorization": f"key={fcm_server_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "to": fcm_token,
            "notification": {
                "title": title,
                "body": body,
                "sound": "default",
                "click_action": "FLUTTER_NOTIFICATION_CLICK",
            },
            "data": {
                "url": url,
                "title": title,
                "body": body,
            },
            "priority": "high",
        }
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.post(url_endpoint, headers=headers, json=payload)
                if res.status_code == 200:
                    logger.info(
                        f"[FCM Native] Notificação entregue com sucesso para token {fcm_token[:15]}..."
                    )
                    return True
                logger.warning(
                    f"[FCM Native] Resposta FCM {res.status_code}: {res.text}"
                )
                if "NotRegistered" in res.text or "InvalidRegistration" in res.text:
                    return False
                return True
        except Exception as exc:
            logger.error(f"[FCM Native] Erro de envio: {exc}")
            return True

    @staticmethod
    def send_push_to_user(
        username: str,
        title: str,
        body: str,
        url: str = "/dashboard",
        tag: str = "tati-notif",
    ) -> dict:
        """
        Envia push notification para todos os dispositivos ativos cadastrados do usuário (PWA, Celular, PC, APK).
        """
        try:
            from pywebpush import WebPushException, webpush
        except Exception:
            webpush = None
            WebPushException = Exception

        subs = list(PushSubscription.objects.filter(username=username, is_active=True))
        if not subs:
            return {"sent": 0, "failed": 0, "reason": "no_active_subscriptions"}

        recipient_user = User.objects.filter(username=username).first()
        if recipient_user is not None and not can_receive_system_notification(
            recipient_user, channel="push", category="general"
        ):
            return {
                "sent": 0,
                "failed": 0,
                "reason": "notifications_disabled_or_inactive_30d",
            }

        vapid = NotificationDispatcher.get_vapid_keys()
        sent_count = 0
        failed_count = 0

        data_payload = json.dumps(
            {
                "title": title,
                "body": body,
                "url": url,
                "tag": tag,
                "icon": "/icons/icon-192x192.png",
            }
        )

        for sub in subs:
            endpoint = (sub.endpoint or "").strip()
            if endpoint.startswith("fcm:") or sub.p256dh == "fcm":
                token = endpoint.replace("fcm:", "")
                success = NotificationDispatcher.send_fcm_native_push(
                    token, title, body, url
                )
                if success:
                    sent_count += 1
                else:
                    failed_count += 1
                    PushSubscription.objects.filter(id=sub.id).update(is_active=False)
                continue

            if not webpush or not vapid["private_key"]:
                failed_count += 1
                continue

            subscription_info = {
                "endpoint": endpoint,
                "keys": {
                    "p256dh": sub.p256dh,
                    "auth": sub.auth,
                },
            }

            try:
                webpush(
                    subscription_info=subscription_info,
                    data=data_payload,
                    vapid_private_key=vapid["private_key"],
                    vapid_claims={"sub": vapid["contact"]},
                    ttl=60 * 60 * 24,
                )
                sent_count += 1
            except WebPushException as exc:
                failed_count += 1
                status_code = getattr(
                    getattr(exc, "response", None), "status_code", None
                )
                if status_code in (404, 410):
                    PushSubscription.objects.filter(id=sub.id).update(is_active=False)
                    logger.info(
                        f"[Push] Inscrição expirada removida para {username} (status {status_code})"
                    )
            except Exception as e:
                failed_count += 1
                logger.warning(f"[Push] Falha ao enviar WebPush para {username}: {e}")

        return {"sent": sent_count, "failed": failed_count}

    @classmethod
    def dispatch_to_user(
        cls,
        username: str,
        title: str,
        body: str,
        category: str = "general",
        url: str = "/notifications",
        send_push: bool = True,
        send_whatsapp: bool = False,
        from_agent: bool = False,
    ) -> dict:
        """
        Despacha notificação in-app (Notification), push notification (FCM / WebPush)
        e opcionalmente WhatsApp (WahaWhatsAppService) para um usuário específico.
        """
        if not from_agent and is_system_notifications_paused():
            until = get_system_notifications_pause_until()
            logger.info(
                "[NotificationDispatcher] Notificações do sistema pausadas até %s — ignorando dispatch para %s (%s).",
                until.isoformat() if until else "",
                username,
                category,
            )
            return {
                "in_app": False,
                "push": None,
                "whatsapp": None,
                "paused_until": until.isoformat() if until else None,
            }

        results = {"in_app": False, "push": None, "whatsapp": None}

        # 1. In-app notification
        try:
            notif = Notification.objects.create(
                username=username,
                category=category,
                title=title,
                body=body,
            )
            results["in_app"] = True
            results["notification_id"] = str(notif.id)

            try:
                from ..realtime.websocket import notify_user

                recipient_user = (
                    User.objects.filter(username=username).only("role").first()
                )
                recipient_is_staff = bool(
                    recipient_user
                    and (recipient_user.is_teacher or recipient_user.is_programmer)
                )
                resolved_url = (
                    None
                    if is_streak_notification(notif.category, notif.title, notif.body)
                    else (
                        url
                        if (url and url != "/notifications")
                        else resolve_notification_target_url(
                            notif.category,
                            notif.title,
                            notif.body,
                            is_staff=recipient_is_staff,
                        )
                    )
                )
                notify_user(
                    username,
                    "in_app_notification",
                    {
                        "id": str(notif.id),
                        "category": notif.category,
                        "title": notif.title,
                        "body": notif.body,
                        "created_at": (
                            notif.created_at.isoformat()
                            if notif.created_at
                            else datetime.now(timezone.utc).isoformat()
                        ),
                        "is_read": False,
                        "target_url": resolved_url,
                    },
                )
            except Exception:
                pass
        except Exception as e:
            logger.warning(
                f"[NotificationDispatcher] Erro ao criar in-app notification para {username}: {e}"
            )

        # 2. Push notification (FCM / WebPush)
        if send_push:
            try:
                push_res = cls.send_push_to_user(
                    username=username,
                    title=title,
                    body=body,
                    url=url,
                    tag=f"tati-{category}",
                )
                results["push"] = push_res
            except Exception as e:
                logger.warning(
                    f"[NotificationDispatcher] Erro ao disparar push para {username}: {e}"
                )

        # 3. WhatsApp (opcional)
        if send_whatsapp:
            try:
                target_user = User.objects.filter(username=username).first()
                if target_user and getattr(target_user, "phone", None):
                    clean_phone = "".join(
                        c for c in str(target_user.phone) if c.isdigit()
                    )
                    if len(clean_phone) >= 10:
                        wa_msg = f"*{title}*\n\n{body}"
                        wa_res = WahaWhatsAppService.send_message(clean_phone, wa_msg)
                        results["whatsapp"] = wa_res
            except Exception as e:
                logger.warning(
                    f"[NotificationDispatcher] Erro ao enviar WhatsApp para {username}: {e}"
                )

        return results

    @staticmethod
    def notify_students_for_activity(
        activity_type: str,
        title: str,
        levels: Any,
        is_published: bool = True,
        url: str = "/activities",
        send_whatsapp: bool = True,
        from_agent: bool = False,
    ) -> dict:
        """
        Dispara notificações para alunos estritamente pertencentes ao nível da atividade lançada.
        """
        if not from_agent and is_system_notifications_paused():
            until = get_system_notifications_pause_until()
            logger.info(
                "[NotificationDispatcher] Notificações do sistema pausadas até %s — ignorando broadcast de atividade '%s'.",
                until.isoformat() if until else "",
                title,
            )
            return {
                "sent": 0,
                "count": 0,
                "reason": "system_notifications_paused",
                "paused_until": until.isoformat() if until else None,
            }

        if not is_published:
            logger.info(
                f"[NotificationDispatcher] Atividade '{title}' está em rascunho. Notificações ignoradas."
            )
            return {"sent": 0, "reason": "draft_ignored"}

        raw_levels = levels or ["ALL"]
        if isinstance(raw_levels, str):
            raw_levels = [l.strip().upper() for l in raw_levels.split(",") if l.strip()]
        elif isinstance(raw_levels, (list, tuple)):
            raw_levels = [str(l).strip().upper() for l in raw_levels if l]
        else:
            raw_levels = ["ALL"]

        is_all_levels = (
            any(lvl in ["ALL", "ALL LEVELS", "*"] for lvl in raw_levels)
            or len(raw_levels) == 0
        )

        if is_all_levels:
            students_qs = User.objects.filter(role="student")
        else:
            level_q = Q()
            for lvl in raw_levels:
                level_q |= Q(level__iexact=lvl)
            students_qs = User.objects.filter(role="student").filter(level_q)

        students = [
            s
            for s in list(students_qs)
            if can_receive_system_notification(
                s, channel="in_app", category="new_activities"
            )
        ]

        if not students:
            logger.info(
                f"[NotificationDispatcher] Nenhum aluno elegível encontrado para os níveis {raw_levels}."
            )
            return {"sent": 0, "count": 0}

        sent_total = 0
        whatsapp_sent = 0
        level_tag = "all levels" if is_all_levels else ", ".join(raw_levels)

        two_hours_ago = datetime.now(timezone.utc) - timedelta(hours=2)
        notif_title = "New Activity from Teacher Tatiana!"

        existing_usernames = set(
            Notification.objects.filter(
                title=notif_title,
                created_at__gte=two_hours_ago,
            ).values_list("username", flat=True)
        )

        notifications_to_create = []

        for s in students:
            first_name = (
                (s.name or s.username or "Student").strip().split()[0].capitalize()
            )
            target_level_str = (
                "practice" if is_all_levels else f"your level ({level_tag})"
            )
            notif_body = (
                f'Hello {first_name}! A new {activity_type} activity ("{title}") '
                f"is now available for {target_level_str}. Come practice!"
            )

            try:
                if s.username not in existing_usernames:
                    notifications_to_create.append(
                        Notification(
                            username=s.username,
                            category="new_activity",
                            title=notif_title,
                            body=notif_body,
                            is_read=False,
                        )
                    )
                    existing_usernames.add(s.username)

                NotificationDispatcher.send_push_to_user(
                    username=s.username,
                    title=notif_title,
                    body=notif_body,
                    url=url,
                    tag=f"new-act-{activity_type}",
                )
                sent_total += 1
            except Exception as e:
                logger.error(
                    f"[Notify Activity] Falha ao despachar push para {s.username}: {e}"
                )

        if notifications_to_create:
            try:
                created_notifs = Notification.objects.bulk_create(
                    notifications_to_create, batch_size=200
                )
                from ..realtime.websocket import notify_user

                for cn in created_notifs:
                    try:
                        notify_user(
                            cn.username,
                            "in_app_notification",
                            {
                                "id": str(cn.id),
                                "category": cn.category,
                                "title": cn.title,
                                "body": cn.body,
                                "created_at": (
                                    cn.created_at.isoformat()
                                    if cn.created_at
                                    else datetime.now(timezone.utc).isoformat()
                                ),
                                "is_read": False,
                                "target_url": url or "/activities",
                            },
                        )
                    except Exception:
                        pass
            except Exception as e:
                logger.error(
                    f"[Notify Activity] Erro no bulk_create de notificações: {e}"
                )

        def _send_activity_emails(
            recipients_list, act_type, act_title, target_lvl, act_url, is_all
        ):
            email_category = (
                "learning_trails"
                if "trail" in str(act_url or "").lower()
                or "trail" in str(act_type or "").lower()
                else "new_activities"
            )
            for rec in recipients_list:
                if not can_receive_system_notification(
                    rec, channel="email", category=email_category
                ):
                    continue
                rec_email = getattr(rec, "email", None)
                if not rec_email or "@" not in rec_email:
                    continue
                first_n = (
                    (rec.name or rec.username or "Student")
                    .strip()
                    .split()[0]
                    .capitalize()
                )
                try:
                    level_desc = "all levels" if is_all else target_lvl
                    html = build_new_activity_email_html(
                        first_name=first_n,
                        activity_type=act_type,
                        activity_title=act_title,
                        level_desc=level_desc,
                        act_url=act_url,
                        is_all=is_all,
                    )
                    email_subj = (
                        f"New {act_type}: {act_title} ({level_desc})"
                        if not is_all
                        else f"New {act_type}: {act_title}"
                    )
                    BrevoEmailService.send_email_detailed(
                        to_email=rec_email,
                        subject=email_subj,
                        html_content=html,
                        recipient_name=first_n,
                    )
                    logger.info(
                        f"[NotificationDispatcher] E-mail de nova atividade ({act_title}) enviado para {rec_email}"
                    )
                except Exception as mail_err:
                    logger.warning(
                        f"[NotificationDispatcher] Erro ao enviar e-mail de nova atividade para {rec_email}: {mail_err}"
                    )

        threading.Thread(
            target=_send_activity_emails,
            args=(students, activity_type, title, level_tag, url, is_all_levels),
            daemon=True,
        ).start()

        logger.info(
            f"[NotificationDispatcher] Notificações enviadas para {sent_total} alunos (Push/In-App) e {whatsapp_sent} (WhatsApp) no nível {raw_levels}."
        )
        return {
            "success": True,
            "sent": sent_total,
            "whatsapp_sent": whatsapp_sent,
            "levels": raw_levels,
        }

    @staticmethod
    def notify_streak_risk(
        user: User, streak_count: int, send_whatsapp: bool = False
    ) -> dict:
        """
        Dispara alerta de ofensiva em risco para alunos que ainda não praticaram hoje (em inglês).
        """
        if not can_receive_system_notification(
            user, channel="in_app", category="streaks"
        ):
            return {
                "success": True,
                "skipped": True,
                "reason": "notifications_disabled_or_inactive_30d",
            }

        first_name = (
            (user.name or user.username or "Student").strip().split()[0].capitalize()
        )
        title = f"Your streak is at risk, {first_name}!"
        body = f"You have a {streak_count}-day streak! Complete 1 quick exercise today to keep your streak alive."

        two_hours_ago = datetime.now(timezone.utc) - timedelta(hours=2)
        already_exists = Notification.objects.filter(
            username=user.username,
            title=title,
            created_at__gte=two_hours_ago,
        ).exists()

        if not already_exists:
            Notification.objects.create(
                username=user.username,
                category="nudge",
                title=title,
                body=body,
                is_read=False,
            )

        push_res = NotificationDispatcher.send_push_to_user(
            username=user.username,
            title=title,
            body=body,
            url="/activities",
            tag="streak-risk",
        )

        student_phone = WahaWhatsAppService.extract_student_phone(user)
        allow_wa = WahaWhatsAppService.is_whatsapp_allowed(user)
        if send_whatsapp and student_phone and allow_wa:
            from shared.app_config import get_frontend_url

            activities_url = get_frontend_url("/activities")
            link_suffix = f": {activities_url}" if activities_url else "."
            wa_msg = (
                f"*Teacher Tatiana — Streak Alert*\n\nHello *{first_name}*! "
                f"Your *{streak_count}-day study streak* is at risk today!\n\n"
                f"Do a quick 3-minute exercise now to keep your streak{link_suffix}"
            )
            WahaWhatsAppService.send_message(student_phone, wa_msg, recipient_user=user)

        return {"success": True, "push": push_res}
