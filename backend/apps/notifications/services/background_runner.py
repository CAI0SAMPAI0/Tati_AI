import logging
import os
import threading
import time
import zlib
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo

    BRT_ZONE = ZoneInfo("America/Sao_Paulo")
except Exception:
    BRT_ZONE = timezone(timedelta(hours=-3))

from django.core.cache import cache
from django.db import DatabaseError, OperationalError, close_old_connections, connection

logger = logging.getLogger(__name__)

_scheduler_started = False
_scheduler_lock = threading.Lock()


def _acquire_db_advisory_lock(lock_key: str) -> bool:
    """
    Tenta obter um advisory lock a nível de banco de dados PostgreSQL.
    Garante que mesmo com múltiplos workers (Gunicorn) ou containers (Railway),
    apenas UM único processo consiga executar a rotina de envio.
    """
    if connection.vendor != "postgresql":
        return True
    try:
        close_old_connections()
        lock_id = zlib.crc32(lock_key.encode("utf-8"))
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_lock(%s);", [lock_id])
            row = cursor.fetchone()
            return bool(row and row[0])
    except (OperationalError, DatabaseError) as e:
        logger.warning(
            f"[Scheduler] Conexão instável ao tentar obter advisory lock '{lock_key}': {e}"
        )
        try:
            connection.close()
        except Exception:
            pass
        return False
    except Exception as e:
        logger.warning(
            f"[Scheduler] Erro ao tentar obter advisory lock '{lock_key}': {e}"
        )
        return True


def _release_db_advisory_lock(lock_key: str) -> None:
    """Libera o advisory lock obtido no PostgreSQL."""
    if connection.vendor != "postgresql":
        return
    try:
        lock_id = zlib.crc32(lock_key.encode("utf-8"))
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_unlock(%s);", [lock_id])
    except (OperationalError, DatabaseError):
        try:
            connection.close()
        except Exception:
            pass
    except Exception as e:
        logger.warning(f"[Scheduler] Erro ao liberar advisory lock '{lock_key}': {e}")


class BackgroundNotificationRunner:
    """
    Executa um daemon leve em segundo plano no processo do Django para:
    1. Aquecer o WAHA (Railway Serverless) às 17h50 BRT para acordar o container antes dos disparos.
    2. Disparar notificações agendadas pontualmente no Horário de Brasília (BRT), delegando para
       `NotificationSchedulerService.run_*_job(...)` (mesma fonte única de verdade de `tasks.py`):
       - 18:00 BRT: Lembrete diário de ofensiva (Streak) via Email, Push e WhatsApp.
       - 14:00 BRT: Lembrete de inatividade para alunos ausentes.
       - Domingos 19:00 BRT: Relatório semanal de evolução.
       - Dia 1 de cada mês 09:00 BRT: Fechamento da competição mensal e premiação.
    Utiliza cache atômico, advisory lock e verificação permanente no banco para idempotência absoluta.
    """

    @classmethod
    def start(cls):
        global _scheduler_started
        with _scheduler_lock:
            if _scheduler_started:
                return

            is_serverless = os.getenv("SERVERLESS", "false").lower() in (
                "true",
                "1",
                "yes",
            )
            enable_scheduler = os.getenv(
                "ENABLE_NOTIFICATION_SCHEDULER", "false" if is_serverless else "true"
            ).lower() in ("true", "1", "yes")
            if is_serverless or not enable_scheduler:
                logger.info(
                    "[Scheduler] Modo Serverless ou ENABLE_NOTIFICATION_SCHEDULER=false detectado. Agendador suspenso para permitir sleep."
                )
                return

            _scheduler_started = True

        t = threading.Thread(
            target=cls._loop, name="TatiNotificationScheduler", daemon=True
        )
        t.start()
        logger.info("[Scheduler] TatiNotificationScheduler iniciado em background.")

    @classmethod
    def _loop(cls):
        time.sleep(10)
        tick = 0

        while True:
            try:
                tick += 1
                now_brt = datetime.now(BRT_ZONE)

                # 0. Reset de ofensivas expiradas na virada do dia (Janela das 00h BR)
                if now_brt.hour == 0 and now_brt.minute >= 1:
                    cls._run_midnight_streak_reset(now_brt)

                # 1. Aquecimento do WAHA na Railway às 17h50 BRT
                if now_brt.hour == 17 and now_brt.minute >= 50:
                    cls._warmup_waha_for_streak(now_brt)

                # 2. Lembrete diário de ofensiva (Janela das 18h BR)
                if now_brt.hour == 18:
                    cls._run_daily_streak(now_brt)

                # 3. Incentivo de inatividade (Janela das 14h BR)
                if now_brt.hour == 14:
                    cls._run_inactivity_nudges(now_brt)

                # 4. Relatório semanal de evolução (Domingos na janela das 19h BR)
                if now_brt.weekday() == 6 and now_brt.hour == 19:
                    cls._run_weekly_report(now_brt)

                # 5. Competição mensal (Dia 1 na janela das 9h BR)
                if now_brt.day == 1 and now_brt.hour == 9:
                    cls._run_monthly_competition(now_brt)

                # 6. Agendamentos pedagógicos CEFR (a cada 5 minutos)
                if tick % 10 == 0:
                    cls._run_cefr_schedules(now_brt)

            except Exception as e:
                logger.error(
                    f"[Scheduler] Erro no loop de agendamento: {e}", exc_info=True
                )
            finally:
                try:
                    close_old_connections()
                except Exception:
                    pass

            time.sleep(30)

    @classmethod
    def _run_with_locks(cls, lock_key: str, job_fn, label: str) -> None:
        """Executa um job protegido por lock atômico no cache + advisory lock do PostgreSQL."""
        if not cache.add(lock_key, "locked", timeout=86400):
            return

        if not _acquire_db_advisory_lock(lock_key):
            logger.info(
                f"[Scheduler] Tarefa {lock_key} já possui lock de banco ativo em outro worker. Pulando."
            )
            return

        try:
            res = job_fn()
            logger.info(f"[Scheduler] {label} concluído: {res}")
        except Exception as e:
            logger.error(f"[Scheduler] Erro ao executar {label}: {e}")
        finally:
            _release_db_advisory_lock(lock_key)

    @classmethod
    def _run_cefr_schedules(cls, now_brt):
        try:
            close_old_connections()
            from apps.activities.services.cefr_generator import CEFRGeneratorService

            CEFRGeneratorService.check_and_run_schedules(force=False)
        except (OperationalError, DatabaseError) as db_err:
            logger.warning(
                f"[Scheduler] Falha transitória de conexão com banco de dados nos agendamentos CEFR ({db_err}). Resetando conexão..."
            )
            try:
                connection.close()
            except Exception:
                pass
        except Exception as e:
            logger.warning(f"[Scheduler] Erro ao checar agendamentos CEFR: {e}")
        finally:
            try:
                close_old_connections()
            except Exception:
                pass

    @classmethod
    def _run_midnight_streak_reset(cls, now_brt):
        lock_key = f"cron_lock_streak_reset_{now_brt.date().isoformat()}"

        def _job():
            from apps.notifications.services import NotificationSchedulerService

            logger.info(
                "[Scheduler] Zerando ofensivas expiradas na virada do dia (00h BRT)..."
            )
            return NotificationSchedulerService.run_midnight_streak_reset_job()

        cls._run_with_locks(lock_key, _job, "Reset de ofensivas")

    @classmethod
    def _warmup_waha_for_streak(cls, now_brt):
        """
        Envia uma requisição às 17h50 BRT para acordar o container serverless do WAHA na Railway
        e iniciar a sessão default, garantindo prontidão para os envios das 18h BRT.
        """
        lock_key = f"cron_lock_waha_warmup_{now_brt.date().isoformat()}"

        def _job():
            from apps.notifications.services.waha_client import WahaService

            sess_name = os.getenv("WAHA_SESSION", "default")
            logger.info(
                f"[Scheduler] Aquecendo sessão WAHA '{sess_name}' às 17h50 BRT..."
            )
            return WahaService.start_session(sess_name)

        cls._run_with_locks(lock_key, _job, "Aquecimento WAHA")

    @classmethod
    def _run_daily_streak(cls, now_brt):
        lock_key = f"cron_lock_streak_{now_brt.date().isoformat()}"

        def _job():
            from apps.notifications.services import NotificationSchedulerService

            logger.info("[Scheduler] Disparando lembretes de streak das 18:00 BRT...")
            return NotificationSchedulerService.run_daily_streak_job(
                stop_waha_after=True
            )

        cls._run_with_locks(lock_key, _job, "Streak")

    @classmethod
    def _run_inactivity_nudges(cls, now_brt):
        lock_key = f"cron_lock_inactivity_{now_brt.date().isoformat()}"

        def _job():
            from apps.notifications.services import NotificationSchedulerService

            logger.info("[Scheduler] Disparando avisos de inatividade das 14:00 BRT...")
            return NotificationSchedulerService.run_inactivity_nudges_job()

        cls._run_with_locks(lock_key, _job, "Inatividade")

    @classmethod
    def _run_weekly_report(cls, now_brt):
        lock_key = f"cron_lock_weekly_{now_brt.date().isoformat()}"

        def _job():
            from apps.notifications.services import NotificationSchedulerService

            logger.info(
                "[Scheduler] Disparando relatórios semanais de domingo às 19:00 BRT..."
            )
            return NotificationSchedulerService.run_weekly_reports_job()

        cls._run_with_locks(lock_key, _job, "Relatórios semanais")

    @classmethod
    def _run_monthly_competition(cls, now_brt):
        lock_key = f"cron_lock_monthly_comp_{now_brt.year}_{now_brt.month}"

        def _job():
            from apps.notifications.services import NotificationSchedulerService

            logger.info("[Scheduler] Fechando ciclo da competição mensal...")
            return NotificationSchedulerService.run_monthly_competition_close_job()

        cls._run_with_locks(lock_key, _job, "Competição mensal")
