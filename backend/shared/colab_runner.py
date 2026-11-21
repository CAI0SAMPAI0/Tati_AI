"""
Orquestrador seguro para jobs efêmeros no Google Colab via `google-colab-cli`.

Projetado para rodar exclusivamente a partir de workers assíncronos (Celery) na VPS:
- Lock distribuído no Redis (`colab:job:lock`) garantindo no máximo 1 VM Colab ativa por vez.
- Ciclo estritamente efêmero: `colab new` -> `colab upload` -> `colab exec` -> `colab download` -> `colab stop` no `finally`.
- Timeout rígido por etapa e global para impedir vazamento de Compute Units.
- Detecção de erro OAuth / cota com notificação opcional no Telegram antes de cair para fallback local.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from dataclasses import dataclass
from typing import Dict, List, Optional

import httpx
from django.core.cache import cache

logger = logging.getLogger(__name__)

COLAB_LOCK_KEY = "tati:colab:active_job_lock"

# Palavras-chave típicas de falha de autenticação ou esgotamento de cota do Colab CLI
_AUTH_OR_QUOTA_MARKERS = (
    "not authenticated",
    "unauthenticated",
    "login required",
    "reauthenticate",
    "refresherror",
    "invalid_grant",
    "token expired",
    "quota",
    "compute unit",
    "usage limit",
    "401",
    "403",
)


class ColabUnavailableError(RuntimeError):
    """Erro recuperável indicando que o Colab CLI não pôde executar o job (fallback permitido)."""

    def __init__(self, message: str, *, is_auth_or_quota: bool = False):
        super().__init__(message)
        self.is_auth_or_quota = is_auth_or_quota


@dataclass
class ColabJobResult:
    session_name: str
    output_path: str
    duration_sec: float
    stdout: str
    accelerator: str


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def send_colab_telegram_alert(message: str) -> None:
    """
    Envia alerta opcional no Telegram quando o Colab falha por token OAuth expirado,
    cota esgotada ou indisponibilidade (não levanta exceção se não configurado).
    """
    bot_token = os.getenv("TELEGRAM_ALERT_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_ALERT_CHAT_ID", "").strip()
    if not bot_token or not chat_id:
        return

    try:
        with httpx.Client(timeout=8.0) as client:
            client.post(
                f"https://api.telegram.org/bot{bot_token}/sendMessage",
                json={
                    "chat_id": chat_id,
                    "text": f"[Tati_AI Colab] {message}",
                },
            )
    except Exception as exc:
        logger.debug(f"[ColabRunner] Falha ao enviar alerta Telegram: {exc}")


class ColabRunner:
    """Wrapper seguro e efêmero em torno da CLI oficial `colab` (`google-colab-cli`)."""

    @staticmethod
    def is_enabled() -> bool:
        return _env_bool("COLAB_CLI_ENABLED", default=False)

    @staticmethod
    def cli_binary() -> Optional[str]:
        custom = os.getenv("COLAB_CLI_BIN", "").strip()
        if custom:
            return shutil.which(custom) or (custom if os.path.exists(custom) else None)
        return shutil.which("colab")

    @classmethod
    def is_available(cls) -> bool:
        if not cls.is_enabled():
            return False
        if not cls.cli_binary():
            logger.warning("[ColabRunner] COLAB_CLI_ENABLED=true, mas o binário 'colab' não foi encontrado no PATH.")
            return False
        return True

    @staticmethod
    def hub_min_pages() -> int:
        return _env_int("COLAB_HUB_MIN_PAGES", 15)

    @staticmethod
    def hub_min_mb() -> float:
        return _env_float("COLAB_HUB_MIN_MB", 5.0)

    @staticmethod
    def cefr_min_pages() -> int:
        return _env_int("COLAB_CEFR_MIN_PAGES", 30)

    @staticmethod
    def cefr_min_chars_per_page() -> int:
        return _env_int("COLAB_CEFR_OCR_MIN_CHARS_PER_PAGE", 120)

    @staticmethod
    def _classify_failure(stderr: str, stdout: str) -> bool:
        combined = f"{stderr}\n{stdout}".lower()
        return any(marker in combined for marker in _AUTH_OR_QUOTA_MARKERS)

    @staticmethod
    def auth_args() -> List[str]:
        """
        Retorna flags globais de autenticação para `colab` (`--auth adc` ou `--auth oauth2`).
        Em servidores headless (Docker/VPS), `--auth adc` usa `GOOGLE_APPLICATION_CREDENTIALS`
        sem depender de navegador local ou keyring gráfico.
        """
        mode = os.getenv("COLAB_AUTH_MODE", "").strip().lower()
        if mode in ("adc", "oauth2"):
            return ["--auth", mode]
        adc_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        if adc_path and os.path.isfile(adc_path):
            return ["--auth", "adc"]
        return []

    @classmethod
    def _run_cmd(
        cls,
        args: List[str],
        *,
        timeout: int,
        step_name: str,
    ) -> subprocess.CompletedProcess:
        cli = cls.cli_binary()
        if not cli:
            raise ColabUnavailableError("Binário 'colab' não instalado.")

        cmd = [cli, *cls.auth_args(), *args]
        logger.info(f"[ColabRunner] Executando etapa '{step_name}': {' '.join(cmd)}")
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ColabUnavailableError(
                f"Timeout na etapa '{step_name}' após {timeout}s."
            ) from exc
        except OSError as exc:
            raise ColabUnavailableError(
                f"Erro de sistema ao executar '{step_name}': {exc}"
            ) from exc

        if proc.returncode != 0:
            is_auth_or_quota = cls._classify_failure(proc.stderr or "", proc.stdout or "")
            snippet = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[:500]
            raise ColabUnavailableError(
                f"Falha na etapa '{step_name}' (exit={proc.returncode}): {snippet}",
                is_auth_or_quota=is_auth_or_quota,
            )
        return proc

    @classmethod
    def _stop_session_safely(cls, session_name: str) -> None:
        cli = cls.cli_binary()
        if not cli:
            return
        try:
            proc = subprocess.run(
                [cli, *cls.auth_args(), "stop", "-s", session_name],
                capture_output=True,
                text=True,
                timeout=45,
                check=False,
            )
            if proc.returncode == 0:
                logger.info(f"[ColabRunner] Sessão '{session_name}' encerrada com sucesso.")
            else:
                logger.warning(
                    f"[ColabRunner] Aviso ao encerrar sessão '{session_name}' "
                    f"(exit={proc.returncode}): {(proc.stderr or proc.stdout or '').strip()[:250]}"
                )
        except Exception as exc:
            logger.warning(f"[ColabRunner] Erro ao tentar encerrar sessão '{session_name}': {exc}")

    @classmethod
    def _acquire_lock(cls, lock_token: str, ttl_seconds: int, wait_timeout: int = 180) -> bool:
        """Aguarda e adquire lock exclusivo no Redis (no máximo 1 VM Colab ativa por vez)."""
        deadline = time.monotonic() + max(1, wait_timeout)
        while True:
            try:
                if cache.add(COLAB_LOCK_KEY, lock_token, timeout=ttl_seconds):
                    return True
            except Exception as exc:
                logger.warning(f"[ColabRunner] Cache indisponível para lock Redis ({exc}); seguindo sem lock.")
                return True

            if time.monotonic() >= deadline:
                return False
            time.sleep(2.0)

    @classmethod
    def _release_lock(cls, lock_token: str) -> None:
        try:
            current = cache.get(COLAB_LOCK_KEY)
            if current == lock_token:
                cache.delete(COLAB_LOCK_KEY)
        except Exception:
            pass

    @classmethod
    def run_ephemeral_job(
        cls,
        *,
        job_name: str,
        script_path: str,
        uploads: Dict[str, str],
        remote_output_path: str,
        local_output_path: str,
        gpu: Optional[str] = None,
        high_mem: bool = True,
        timeout_sec: Optional[int] = None,
        lock_wait_sec: int = 180,
    ) -> ColabJobResult:
        """
        Executa um job isolado e efêmero no Google Colab:
        1. Adquire lock global no Redis (`colab:job:lock`).
        2. Provisiona VM via `colab new -s <sess>` (`--high-mem` ou `--gpu T4|L4`).
        3. Faz upload de todos os arquivos de entrada (`uploads: {local_path: remote_path}`).
        4. Executa o script Python via `colab exec -s <sess> -f <script_path>`.
        5. Baixa o artefato final via `colab download`.
        6. SEMPRE chama `colab stop -s <sess>` no `finally` para não queimar Compute Units.
        """
        if not cls.is_available():
            raise ColabUnavailableError("Google Colab CLI desabilitado ou não instalado.")

        if not os.path.exists(script_path):
            raise ColabUnavailableError(f"Script Colab não encontrado: {script_path}")

        effective_timeout = timeout_sec or _env_int("COLAB_JOB_TIMEOUT_SEC", 600)
        session_name = f"tati-{job_name}-{uuid.uuid4().hex[:8]}"
        lock_token = f"{session_name}:{os.getpid()}"

        if not cls._acquire_lock(
            lock_token,
            ttl_seconds=effective_timeout + 120,
            wait_timeout=lock_wait_sec,
        ):
            raise ColabUnavailableError(
                f"Outro job Colab já está em execução há mais de {lock_wait_sec}s."
            )

        started_at = time.monotonic()
        session_created = False
        accelerator_label = f"GPU:{gpu}" if gpu else ("CPU:high-mem" if high_mem else "CPU:standard")

        try:
            new_args = ["new", "-s", session_name]
            if gpu:
                new_args.extend(["--gpu", gpu])
            if high_mem and (not gpu or gpu.upper() not in ("L4",)):
                new_args.append("--high-mem")

            cls._run_cmd(new_args, timeout=150, step_name="colab_new")
            session_created = True

            for local_src, remote_dst in uploads.items():
                cls._run_cmd(
                    ["upload", "-s", session_name, local_src, remote_dst],
                    timeout=180,
                    step_name=f"colab_upload:{os.path.basename(local_src)}",
                )

            exec_proc = cls._run_cmd(
                ["exec", "-s", session_name, "-f", script_path],
                timeout=effective_timeout,
                step_name=f"colab_exec:{os.path.basename(script_path)}",
            )

            os.makedirs(os.path.dirname(os.path.abspath(local_output_path)), exist_ok=True)
            cls._run_cmd(
                ["download", "-s", session_name, remote_output_path, local_output_path],
                timeout=180,
                step_name="colab_download",
            )

            if not os.path.exists(local_output_path) or os.path.getsize(local_output_path) == 0:
                raise ColabUnavailableError(
                    f"Artefato baixado do Colab está vazio ou ausente: {local_output_path}"
                )

            duration = round(time.monotonic() - started_at, 2)
            logger.info(
                f"[ColabRunner] Job '{job_name}' concluído no Colab ({accelerator_label}) em {duration}s."
            )
            try:
                from shared.ai_metrics import record_ai_call

                record_ai_call(
                    feature=f"colab_{job_name}",
                    provider="google_colab",
                    model=accelerator_label,
                    latency_ms=duration * 1000.0,
                    ok=True,
                )
            except Exception:
                pass
            return ColabJobResult(
                session_name=session_name,
                output_path=local_output_path,
                duration_sec=duration,
                stdout=exec_proc.stdout or "",
                accelerator=accelerator_label,
            )
        except ColabUnavailableError as err:
            try:
                from shared.ai_metrics import record_ai_call

                record_ai_call(
                    feature=f"colab_{job_name}",
                    provider="google_colab",
                    model=accelerator_label,
                    latency_ms=(time.monotonic() - started_at) * 1000.0,
                    ok=False,
                )
            except Exception:
                pass
            if err.is_auth_or_quota:
                send_colab_telegram_alert(
                    f"Falha de autenticação/cota no job '{job_name}' ({accelerator_label}): {err}\n"
                    "Verifique as credenciais ADC com `colab --auth adc whoami` na VPS ou seu saldo de unidades."
                )
            else:
                send_colab_telegram_alert(
                    f"Job '{job_name}' indisponível no Colab ({accelerator_label}): {err}"
                )
            raise
        finally:
            if session_created:
                cls._stop_session_safely(session_name)
            cls._release_lock(lock_token)

    @classmethod
    def check_health(cls, *, force_refresh: bool = False) -> Dict[str, object]:
        """
        Verifica saúde do Google Colab CLI sem provisionar nenhuma VM (zero compute units).
        Usa cache Redis de 60s para o comando `colab whoami` (ignorado quando `force_refresh=True`).
        """
        enabled = cls.is_enabled()
        binary = cls.cli_binary()
        auth_args = cls.auth_args()
        adc_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
        adc_exists = bool(adc_path and os.path.isfile(adc_path))
        lock_active = False
        try:
            lock_active = bool(cache.get(COLAB_LOCK_KEY))
        except Exception:
            pass

        result: Dict[str, object] = {
            "enabled": enabled,
            "available": bool(enabled and binary),
            "binary": binary or "",
            "auth_mode": auth_args[1] if len(auth_args) == 2 else "default",
            "adc_configured": adc_exists,
            "lock_active": lock_active,
            "authenticated": False,
            "email": "",
            "has_colaboratory_scope": False,
            "has_drive_scope": False,
            "error": "",
        }
        if not binary:
            result["error"] = "Binário 'colab' não instalado neste container."
            return result

        cache_key = "tati:colab:whoami_health"
        if not force_refresh:
            try:
                cached = cache.get(cache_key)
                if isinstance(cached, dict):
                    result.update(cached)
                    return result
            except Exception:
                pass

        try:
            proc = subprocess.run(
                [binary, *auth_args, "whoami"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            if proc.returncode == 0:
                email = ""
                for line in out.splitlines():
                    if line.lower().startswith("email:"):
                        email = line.split(":", 1)[1].strip()
                        break
                parsed = {
                    "authenticated": True,
                    "email": email,
                    "has_colaboratory_scope": "colaboratory" in out.lower(),
                    "has_drive_scope": "drive.file" in out.lower() or "auth/drive" in out.lower(),
                    "error": "",
                }
            else:
                parsed = {
                    "authenticated": False,
                    "email": "",
                    "has_colaboratory_scope": False,
                    "has_drive_scope": False,
                    "error": out.strip()[:240],
                }
            result.update(parsed)
            try:
                cache.set(cache_key, parsed, timeout=60)
            except Exception:
                pass
        except Exception as exc:
            result["error"] = str(exc)[:240]

        return result


def make_job_config_file(work_dir: str, config: dict, filename: str = "job_config.json") -> str:
    import json

    cfg_path = os.path.join(work_dir, filename)
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False)
    return cfg_path


def get_colab_script_path(script_name: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "colab_jobs", script_name)


__all__ = [
    "ColabRunner",
    "ColabUnavailableError",
    "ColabJobResult",
    "make_job_config_file",
    "get_colab_script_path",
    "send_colab_telegram_alert",
]
