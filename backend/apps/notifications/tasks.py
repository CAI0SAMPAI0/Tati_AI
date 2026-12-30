import logging

from celery import shared_task
from django.contrib.auth import get_user_model

from .services import NotificationSchedulerService
from .services.eligibility import (
    get_system_notifications_pause_until,
    is_system_notifications_paused,
)

logger = logging.getLogger(__name__)
User = get_user_model()


def _paused_skip_payload(task_label: str) -> dict:
    until = get_system_notifications_pause_until()
    until_iso = until.isoformat() if until else ""
    logger.info(
        "[Celery Task] %s ignorado: notificações do sistema pausadas até %s.",
        task_label,
        until_iso,
    )
    return {"skipped": True, "reason": "system_notifications_paused", "paused_until": until_iso}


@shared_task(name="apps.notifications.tasks.send_daily_streak_reminders_task")
def send_daily_streak_reminders_task():
    """
    Tarefa Celery agendada: Executa diariamente às 18:00 (Horário de Brasília).
    Dispara lembretes de ofensiva para TODOS os alunos ativos cadastrados no sistema.
    """
    if is_system_notifications_paused():
        return _paused_skip_payload("send_daily_streak_reminders_task")
    logger.info("[Celery Task] Iniciando envio de lembretes diários de streak...")
    try:
        return NotificationSchedulerService.run_daily_streak_job(stop_waha_after=False)
    except Exception as e:
        logger.error(f"[Celery Task] Erro ao enviar lembretes de streak: {e}")
        return {"error": str(e)}


@shared_task(name="apps.notifications.tasks.reset_expired_streaks_task")
def reset_expired_streaks_task():
    """
    Tarefa Celery agendada: Executa diariamente às 00:05 (Horário de Brasília).
    Zera as ofensivas dos alunos que não estudaram entre 00:00 e 23:59 do dia anterior.
    """
    logger.info("[Celery Task] Iniciando reset de ofensivas expiradas...")
    try:
        return NotificationSchedulerService.run_midnight_streak_reset_job()
    except Exception as e:
        logger.error(f"[Celery Task] Erro ao zerar ofensivas expiradas: {e}")
        return {"error": str(e)}


@shared_task(name="apps.notifications.tasks.send_weekly_progress_reports_task")
def send_weekly_progress_reports_task():
    """
    Tarefa Celery agendada: Executa aos domingos às 19:00 (Horário de Brasília).
    Dispara o relatório semanal de evolução para TODOS os alunos ativos.
    """
    if is_system_notifications_paused():
        return _paused_skip_payload("send_weekly_progress_reports_task")
    logger.info("[Celery Task] Iniciando envio dos relatórios semanais de evolução...")
    try:
        return NotificationSchedulerService.run_weekly_reports_job()
    except Exception as e:
        logger.error(f"[Celery Task] Erro ao enviar relatórios semanais: {e}")
        return {"error": str(e)}


@shared_task(name="apps.notifications.tasks.send_inactivity_nudges_task")
def send_inactivity_nudges_task():
    """
    Tarefa Celery agendada: Executa diariamente às 14:00 (Horário de Brasília).
    Dispara incentivo de retorno para alunos inativos há mais de 3 dias.
    """
    if is_system_notifications_paused():
        return _paused_skip_payload("send_inactivity_nudges_task")
    logger.info("[Celery Task] Iniciando envio de lembretes para alunos inativos...")
    try:
        return NotificationSchedulerService.run_inactivity_nudges_job()
    except Exception as e:
        logger.error(f"[Celery Task] Erro ao enviar lembretes de inatividade: {e}")
        return {"error": str(e)}


@shared_task(name="apps.notifications.tasks.close_monthly_competition_task")
def close_monthly_competition_task():
    """
    Tarefa Celery agendada: Executa no dia 1 de cada mês às 00:05 (Horário de Brasília).
    Fecha o ciclo do mês anterior, calcula o Top 3 e envia o relatório para a Professora Tatiana e Administradores.
    """
    if is_system_notifications_paused():
        return _paused_skip_payload("close_monthly_competition_task")
    logger.info(
        "[Celery Task] Iniciando fechamento da competição mensal e envio do Top 3..."
    )
    try:
        return NotificationSchedulerService.run_monthly_competition_close_job()
    except Exception as e:
        logger.error(f"[Celery Task] Erro ao fechar competição mensal: {e}")
        return {"error": str(e)}


WAHA_DOWN_ALERT_CACHE_KEY = "waha_down_alert_sent_v1"
WAHA_DOWN_ALERT_TTL_SECONDS = (
    6 * 3600
)  # Máximo 1 alerta a cada 6 horas enquanto estiver fora


@shared_task(name="apps.notifications.tasks.check_waha_health_task")
def check_waha_health_task(session_name: str = "professor", wait_seconds: float = 4.0):
    """
    Tarefa Celery agendada (a cada 30 min): verifica se o WAHA / sessão do WhatsApp
    está ativa. Se estiver em FAILED/STOPPED, tenta auto-reiniciar; se continuar
    desconectada ou exigir novo QR Code, notifica a Tatiana (e o programador)
    diretamente no sistema (in-app + push, sem spam via cooldown de 6h).
    """
    from shared.cache import sync_cache_delete, sync_cache_get, sync_cache_set

    from .services.push_dispatcher import NotificationDispatcher
    from .services.waha_client import WahaService

    result = WahaService.check_and_recover_session(
        session_name=session_name,
        wait_seconds=wait_seconds,
    )

    if result.get("ok"):
        # Limpa o cooldown para alertar imediatamente caso volte a cair no futuro
        sync_cache_delete(WAHA_DOWN_ALERT_CACHE_KEY)
        return {**result, "notified": False}

    if is_system_notifications_paused():
        return {**result, "notified": False, "skipped_paused": True}

    # Evita spam no sininho caso continue desconectado por várias horas
    if sync_cache_get(WAHA_DOWN_ALERT_CACHE_KEY):
        return {**result, "notified": False, "skipped_cooldown": True}

    status = str(result.get("status") or "UNKNOWN")
    needs_qr = bool(result.get("needs_qr"))
    if needs_qr:
        title = "WhatsApp precisa de novo QR Code"
        body = (
            "A sessão do WhatsApp (WAHA) foi desconectada e aguarda leitura de um novo QR Code. "
            "Abra WhatsApp Config no painel para reconectar."
        )
    elif status == "UNREACHABLE":
        title = "WhatsApp (WAHA) fora do ar"
        body = (
            "O servidor do WhatsApp não respondeu à verificação automática. "
            "Acesse WhatsApp Config no painel ou avise o suporte técnico."
        )
    else:
        title = "WhatsApp desconectado"
        body = (
            f"A sessão do WhatsApp está em estado '{status}' e não reconectou automaticamente. "
            "Acesse WhatsApp Config no painel para reiniciar ou ler um novo QR Code."
        )

    recipients = list(
        User.objects.filter(
            role__in=["teacher", "professor", "programador", "programmer", "admin"]
        )
        .values_list("username", flat=True)
        .distinct()
    )
    notified_users = []
    for uname in recipients:
        try:
            NotificationDispatcher.dispatch_to_user(
                username=uname,
                title=title,
                body=body,
                category="waha_alert",
                url="/dashboard?tab=whatsapp",
                send_push=True,
                send_whatsapp=False,
            )
            notified_users.append(uname)
        except Exception as exc:
            logger.warning(f"[WAHA Health] Falha ao notificar '{uname}': {exc}")

    if notified_users:
        sync_cache_set(
            WAHA_DOWN_ALERT_CACHE_KEY, status, ttl=WAHA_DOWN_ALERT_TTL_SECONDS
        )

    return {
        **result,
        "notified": bool(notified_users),
        "notified_users": notified_users,
    }


@shared_task(name="apps.notifications.tasks.run_whatsapp_monthly_schedules_task")
def run_whatsapp_monthly_schedules_task():
    """
    Tarefa Celery agendada (a cada minuto): verifica e executa agendamentos de WhatsApp
    (recorrentes mensais ou únicos) configurados pela Tatiana ou Sandbox Programador,
    respeitando regra de fim de semana e idempotência.
    """
    from .services.whatsapp_agent_service import WhatsAppAgentService

    try:
        return WhatsAppAgentService.run_due_monthly_schedules()
    except Exception as exc:
        logger.error(
            "[Celery Task] Erro ao executar agendamentos mensais de WhatsApp: %s", exc
        )
        return {"error": str(exc)}
