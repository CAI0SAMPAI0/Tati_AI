import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from django.contrib.auth import get_user_model

from .ranking import COMPETITION_TZ, RankingService

User = get_user_model()
logger = logging.getLogger(__name__)


class MonthlyCompetitionService:
    """
    Serviço responsável pelo gerenciamento de ciclos mensais de competição,
    cálculo do Top 3 de cada mês e notificação automatizada da Professora Tatiana e Administradores.
    """

    MONTH_NAMES_PT = {
        1: "Janeiro",
        2: "Fevereiro",
        3: "Março",
        4: "Abril",
        5: "Maio",
        6: "Junho",
        7: "Julho",
        8: "Agosto",
        9: "Setembro",
        10: "Outubro",
        11: "Novembro",
        12: "Dezembro",
    }

    @classmethod
    def get_previous_month(cls) -> tuple[int, int]:
        now = datetime.now(COMPETITION_TZ)
        if now.month == 1:
            return now.year - 1, 12
        return now.year, now.month - 1

    @classmethod
    def get_top3(cls, year: int, month: int) -> list[dict]:
        students = RankingService._get_students(year=year, month=month)
        top3 = []
        medals = ["🥇", "🥈", "🥉"]
        for i, s in enumerate(students[:3]):
            top3.append(
                {
                    "position": i + 1,
                    "medal": medals[i],
                    "username": s["username"],
                    "name": s["name"],
                    "score": s["score"],
                    "level": s["level"],
                    "avatar_url": s["avatar_url"],
                    "email": s.get("email", ""),
                    "phone": s.get("phone", ""),
                }
            )
        return top3

    @classmethod
    def get_past_winners(cls, limit_months: int = 6) -> list[dict]:
        """
        Retorna o histórico dos Top 3 vencedores dos últimos ciclos mensais.
        """
        now = datetime.now(COMPETITION_TZ)
        cur_year, cur_month = now.year, now.month
        history = []

        y, m = cur_year, cur_month
        for _ in range(limit_months):
            if m == 1:
                y -= 1
                m = 12
            else:
                m -= 1

            top3 = cls.get_top3(y, m)
            if top3:
                month_name = cls.MONTH_NAMES_PT.get(m, f"Mês {m}")
                history.append(
                    {
                        "cycle": f"{y}-{m:02d}",
                        "year": y,
                        "month": m,
                        "month_label": f"{month_name} de {y}",
                        "winners": top3,
                    }
                )

        return history

    @classmethod
    def close_and_notify_admin(
        cls,
        year: Optional[int] = None,
        month: Optional[int] = None,
        force: bool = False,
    ) -> dict:
        """
        Fecha a competição do mês anterior, extrai o Top 3 e notifica os Administradores e a Professora Tatiana por E-mail e WhatsApp.
        Garante idempotência através do banco de dados e cache para evitar envios duplicados.
        """
        from django.core.cache import cache
        from apps.notifications.models import Notification

        if year is None or month is None:
            year, month = cls.get_previous_month()

        month_name = cls.MONTH_NAMES_PT.get(month, f"Mês {month}")
        month_label = f"{month_name} de {year}"
        cycle_key = f"{year}-{month:02d}"

        cache_key = f"monthly_comp_closed_{cycle_key}"

        if not force:
            if cache.get(cache_key):
                logger.info(
                    f"[MonthlyCompetition] Ciclo {cycle_key} ({month_label}) já foi fechado anteriormente (cache). Pulando execução duplicada."
                )
                return {
                    "ok": True,
                    "status": "already_closed",
                    "cycle": cycle_key,
                    "month_label": month_label,
                }

            already_processed = Notification.objects.filter(
                category="monthly_competition_close",
                body__contains=f"cycle:{cycle_key}",
            ).exists()
            if already_processed:
                cache.set(cache_key, True, timeout=86400 * 35)
                logger.info(
                    f"[MonthlyCompetition] Ciclo {cycle_key} ({month_label}) já foi fechado e notificado no banco de dados. Pulando execução duplicada."
                )
                return {
                    "ok": True,
                    "status": "already_closed",
                    "cycle": cycle_key,
                    "month_label": month_label,
                }

        logger.info(
            f"[MonthlyCompetition] Fechando ciclo {cycle_key} ({month_label})..."
        )

        top3 = cls.get_top3(year=year, month=month)
        all_participants = RankingService._get_students(year=year, month=month)
        total_participants = len(all_participants)

        # 1. Envia E-mail com o pódio do Top 3 para os administradores
        email_result = cls._send_admin_email(
            year, month, month_label, top3, total_participants
        )

        # 2. WhatsApp para ranking desativado conforme diretriz (WhatsApp é exclusivo para ofensivas/streaks)
        whatsapp_result = {
            "status": "disabled",
            "reason": "whatsapp_reserved_for_streaks_only",
        }

        # 3. Notifica e premia os 3 alunos vencedores no in-app
        cls._award_and_notify_winners(month_label, top3)

        # 4. Notifica administradores no in-app
        cls._notify_admin_in_app(month_label, top3, total_participants)

        # 5. Salva sentinel no banco de dados e cache para garantir idempotência persistente
        try:
            Notification.objects.create(
                username="system",
                category="monthly_competition_close",
                title=f"Monthly Competition {cycle_key} Closed",
                body=f"cycle:{cycle_key} concluded with {total_participants} participants on {datetime.now(timezone.utc).isoformat()}",
            )
        except Exception as e:
            logger.warning(
                f"[MonthlyCompetition] Erro ao salvar registro de fechamento do ciclo no banco: {e}"
            )

        cache.set(cache_key, True, timeout=86400 * 35)

        return {
            "ok": True,
            "status": "closed",
            "cycle": cycle_key,
            "month_label": month_label,
            "top3": top3,
            "total_participants": total_participants,
            "email_sent": email_result,
            "whatsapp_sent": whatsapp_result,
        }

    @classmethod
    def _send_admin_email(
        cls,
        year: int,
        month: int,
        month_label: str,
        top3: list[dict],
        total_participants: int,
    ) -> dict:
        from django.conf import settings
        from .emails import send_monthly_competition_admin_email

        recipients = set()

        # Apenas administradores e professores cadastrados no banco de dados
        admin_users = User.objects.filter(
            role__in=["professor", "admin", "programador"],
        )
        for u in admin_users:
            if u.email and "@" in u.email:
                recipients.add(u.email.strip().lower())

        # Emails em SUPERADMIN_EMAILS só são incluídos se o usuário existir no banco
        for e in getattr(settings, "SUPERADMIN_EMAILS", []):
            if e and "@" in e:
                clean_email = e.strip().lower()
                if User.objects.filter(email__iexact=clean_email).exists():
                    recipients.add(clean_email)

        # Nota: env_from NÃO deve ser adicionado aqui (pois é apenas a credencial SMTP do remetente)
        if not recipients:
            from shared.app_config import get_admin_notification_email

            fallback_admin = get_admin_notification_email()
            if fallback_admin and "@" in fallback_admin:
                if User.objects.filter(email__iexact=fallback_admin).exists():
                    recipients.add(fallback_admin)

        return send_monthly_competition_admin_email(
            month_label=month_label,
            top3=top3,
            total_participants=total_participants,
            recipients=recipients,
        )

    @classmethod
    def _award_and_notify_winners(cls, month_label: str, top3: list[dict]):
        from apps.notifications.services import NotificationDispatcher

        for item in top3:
            pos = item["position"]
            username = item["username"]
            pts = item["score"]
            medal = item["medal"]
            pos_suffix = (
                "1st"
                if pos == 1
                else "2nd" if pos == 2 else "3rd" if pos == 3 else f"{pos}th"
            )

            title = f"{medal} Congratulations! You won {pos_suffix} Place in the Monthly Competition!"
            body = (
                f"Incredible dedication! You finished in {pos_suffix} Place in the {month_label} Overall Ranking "
                f"with {pts} XP. Keep shining in the new monthly cycle! 🚀"
            )

            try:
                NotificationDispatcher.dispatch_to_user(
                    username=username,
                    title=title,
                    body=body,
                    category="trophy",
                    send_push=True,
                    send_whatsapp=False,
                )
            except Exception as e:
                logger.error(
                    f"[MonthlyCompetition] Falha ao notificar vencedor {username}: {e}"
                )

    @classmethod
    def _notify_admin_in_app(
        cls, month_label: str, top3: list[dict], total_participants: int
    ):
        from apps.notifications.services import NotificationDispatcher

        admin_users = User.objects.filter(
            role__in=["professor", "admin", "programador"]
        )
        top1_name = top3[0]["name"] if len(top3) > 0 else "—"

        title = f"🏆 {month_label} Competition Closed!"
        body = (
            f"The {month_label} cycle has concluded with {total_participants} students. "
            f"1st Place: {top1_name}. The new monthly ranking is now open!"
        )

        for admin in admin_users:
            try:
                NotificationDispatcher.dispatch_to_user(
                    username=admin.username,
                    title=title,
                    body=body,
                    category="general",
                    send_push=True,
                )
            except Exception:
                pass
