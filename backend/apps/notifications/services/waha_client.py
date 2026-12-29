import logging
import os
import time
from typing import Any, Optional

import httpx
from shared.url_safety import sanitize_safe_identifier

logger = logging.getLogger(__name__)


class WahaHttpClient:
    """Cliente HTTP base compartilhado para todas as chamadas à API WAHA."""

    DEFAULT_API_URL = "http://localhost:3010"

    @classmethod
    def get_api_url(cls, default: Optional[str] = None) -> str:
        fallback = cls.DEFAULT_API_URL if default is None else default
        return (os.getenv("WAHA_API_URL") or fallback).strip().rstrip("/")

    @classmethod
    def get_headers(cls, content_type: Optional[str] = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if content_type:
            headers["Content-Type"] = content_type
        api_key = (os.getenv("WAHA_API_KEY") or "").strip()
        if api_key:
            headers["X-Api-Key"] = api_key
        return headers

    @classmethod
    def build_url(cls, path: str, default: Optional[str] = None) -> str:
        base = cls.get_api_url(default=default)
        if not base:
            return ""
        clean_path = path if path.startswith("/") else f"/{path}"
        return f"{base}{clean_path}"

    @classmethod
    def client(cls, timeout: float = 10.0) -> httpx.Client:
        return httpx.Client(timeout=timeout)


class WahaService(WahaHttpClient):
    """Gerenciamento de sessões, QR code e keepalive do servidor WAHA."""

    @staticmethod
    def _get_api_url() -> str:
        return WahaHttpClient.get_api_url()

    @staticmethod
    def _get_headers() -> dict[str, str]:
        return WahaHttpClient.get_headers()

    @classmethod
    def get_sessions(cls, include_all: bool = False) -> list[dict[str, Any]]:
        from .evolution_client import EvolutionClient

        if EvolutionClient.is_configured():
            instances = EvolutionClient.fetch_instances()
            return instances if instances else []
        path = "/api/sessions?all=true" if include_all else "/api/sessions"
        url = cls.build_url(path)
        try:
            with cls.client(timeout=5.0) as client:
                res = client.get(url, headers=cls._get_headers())
                if res.status_code == 200:
                    data = res.json()
                    return data if isinstance(data, list) else []
        except Exception as e:
            logger.warning(f"[WAHA] Error listing sessions: {e}")
        return [{"name": "default", "status": "STOPPED"}]

    @staticmethod
    def _clean_session(session_name: str) -> str:
        return sanitize_safe_identifier(session_name, fallback="default")

    @classmethod
    def start_session(cls, session_name: str = "default") -> dict[str, Any]:
        from .evolution_client import EvolutionClient

        session_name = cls._clean_session(session_name)
        if EvolutionClient.is_configured():
            return EvolutionClient.start_instance(session_name)
        api_url = cls._get_api_url()
        headers = cls._get_headers()
        try:
            with cls.client(timeout=10.0) as client:
                # 1. Verifica status atual da sessão no WAHA
                status_res = client.get(
                    f"{api_url}/api/sessions/{session_name}", headers=headers
                )
                current_status = None
                if status_res.status_code == 200:
                    current_status = status_res.json().get("status")

                if current_status in ("WORKING", "CONNECTED"):
                    return {
                        "success": True,
                        "session": session_name,
                        "status": current_status,
                    }

                # Se a sessão estava em FAILED, WAHA exige /restart para reiniciar o pareamento
                if current_status == "FAILED":
                    logger.info(
                        f"[WAHA] Sessão {session_name} está em FAILED. Chamando /restart..."
                    )
                    res_restart = client.post(
                        f"{api_url}/api/sessions/{session_name}/restart",
                        headers=headers,
                    )
                    if res_restart.status_code in (200, 201):
                        return {
                            "success": True,
                            "session": session_name,
                            "status": "STARTING",
                            "data": res_restart.json(),
                        }

                # Tenta start normal
                url = f"{api_url}/api/sessions/{session_name}/start"
                res = client.post(url, headers=headers)
                if res.status_code in (200, 201):
                    res_json = res.json()
                    if res_json.get("status") == "FAILED":
                        res_restart = client.post(
                            f"{api_url}/api/sessions/{session_name}/restart",
                            headers=headers,
                        )
                        if res_restart.status_code in (200, 201):
                            return {
                                "success": True,
                                "session": session_name,
                                "status": "STARTING",
                                "data": res_restart.json(),
                            }
                    return {
                        "success": True,
                        "session": session_name,
                        "status": res_json.get("status", "STARTING"),
                        "data": res_json,
                    }

                # Tenta criar antes se não existir (404 / 422)
                create_url = f"{api_url}/api/sessions"
                res_create = client.post(
                    create_url, json={"name": session_name}, headers=headers
                )
                if res_create.status_code in (200, 201, 422):
                    res_start = client.post(url, headers=headers)
                    return {
                        "success": True,
                        "session": session_name,
                        "status": "STARTING",
                        "data": (
                            res_start.json()
                            if res_start.status_code in (200, 201)
                            else {}
                        ),
                    }
        except Exception as e:
            logger.warning(f"[WAHA] Error starting session {session_name}: {e}")
        return {"success": True, "session": session_name, "status": "STARTING"}

    @classmethod
    def restart_session(cls, session_name: str = "default") -> dict[str, Any]:
        from .evolution_client import EvolutionClient

        session_name = cls._clean_session(session_name)
        if EvolutionClient.is_configured():
            return EvolutionClient.restart_instance(session_name)
        api_url = cls._get_api_url()
        headers = cls._get_headers()
        try:
            with cls.client(timeout=10.0) as client:
                st_res = client.get(
                    f"{api_url}/api/sessions/{session_name}", headers=headers
                )
                if (
                    st_res.status_code == 200
                    and st_res.json().get("status") == "FAILED"
                ):
                    client.post(
                        f"{api_url}/api/sessions/{session_name}/logout", headers=headers
                    )
                    res_clean = client.post(
                        f"{api_url}/api/sessions/{session_name}/start", headers=headers
                    )
                    if res_clean.status_code in (200, 201):
                        return {
                            "success": True,
                            "session": session_name,
                            "status": res_clean.json().get("status", "SCAN_QR_CODE"),
                            "data": res_clean.json(),
                        }
                res = client.post(
                    f"{api_url}/api/sessions/{session_name}/restart", headers=headers
                )
                if res.status_code in (200, 201):
                    return {
                        "success": True,
                        "session": session_name,
                        "status": "STARTING",
                        "data": res.json(),
                    }
                # Fallback: stop -> start
                client.post(
                    f"{api_url}/api/sessions/{session_name}/stop", headers=headers
                )
                res_start = client.post(
                    f"{api_url}/api/sessions/{session_name}/start", headers=headers
                )
                return {
                    "success": True,
                    "session": session_name,
                    "status": "STARTING",
                    "data": (
                        res_start.json() if res_start.status_code in (200, 201) else {}
                    ),
                }
        except Exception as e:
            logger.warning(f"[WAHA] Error restarting session {session_name}: {e}")
            return {"success": False, "error": str(e)}

    @classmethod
    def stop_session(cls, session_name: str = "default") -> dict[str, Any]:
        from .evolution_client import EvolutionClient

        session_name = cls._clean_session(session_name)
        if EvolutionClient.is_configured():
            return EvolutionClient.stop_instance(session_name)
        url = cls.build_url(f"/api/sessions/{session_name}/stop")
        try:
            with cls.client(timeout=10.0) as client:
                client.post(url, headers=cls._get_headers())
                return {"success": True, "status": "STOPPED"}
        except Exception as e:
            logger.warning(f"[WAHA] Error stopping session: {e}")
        return {"success": True, "status": "STOPPED"}

    @classmethod
    def get_qr_image(cls, session_name: str = "default") -> Optional[bytes]:
        from .evolution_client import EvolutionClient

        session_name = cls._clean_session(session_name)
        if EvolutionClient.is_configured():
            return EvolutionClient.get_qr_image(session_name)
        url = cls.build_url(f"/api/{session_name}/auth/qr")
        headers = cls._get_headers()
        try:
            try:
                cls.start_session(session_name)
            except Exception:
                pass
            with cls.client(timeout=15.0) as client:
                res = client.get(url, headers=headers)
                if res.status_code == 200 and res.content and len(res.content) > 100:
                    return res.content
                if res.status_code in (404, 422):
                    logger.info(
                        f"[WAHA] QR endpoint returned {res.status_code} for {session_name}. "
                        "Auto-restarting session to generate fresh QR..."
                    )
                    try:
                        client.post(
                            cls.build_url(f"/api/sessions/{session_name}/restart"),
                            headers=headers,
                        )
                    except Exception as re_err:
                        logger.warning(f"[WAHA] Auto-restart attempt warning: {re_err}")
                    for _ in range(5):
                        time.sleep(1.0)
                        try:
                            retry_res = client.get(url, headers=headers)
                            if (
                                retry_res.status_code == 200
                                and retry_res.content
                                and len(retry_res.content) > 100
                            ):
                                return retry_res.content
                        except Exception:
                            pass
        except Exception as e:
            logger.warning(f"[WAHA] Error fetching QR for {session_name}: {e}")
        return None

    @classmethod
    def ping_keepalive(cls) -> bool:
        """
        Envia um ping ao WAHA (Render) para impedir que o serviço gratuito
        da Render entre em modo sleep/hibernação.
        """
        api_url = cls._get_api_url()
        if not api_url or "localhost" in api_url:
            return False
        try:
            with cls.client(timeout=10.0) as client:
                res = client.get(f"{api_url}/api/sessions", headers=cls._get_headers())
                logger.info(
                    f"[WAHA KeepAlive] Render WAHA ping response: {res.status_code}"
                )
                return res.status_code == 200
        except Exception as e:
            logger.debug(f"[WAHA KeepAlive] Falha no ping de keepalive: {e}")
            return False

    @classmethod
    def get_active_session_name(cls, preferred: str = "default") -> str:
        """
        Retorna o nome da sessão em estado WORKING no WAHA.
        """
        preferred = cls._clean_session(preferred)
        sessions = cls.get_sessions()
        working = [
            s.get("name")
            for s in sessions
            if s.get("status") in ("WORKING", "CONNECTED")
        ]
        if preferred in working:
            return preferred
        if working:
            return working[0]
        return preferred

    @classmethod
    def check_and_recover_session(
        cls,
        session_name: str = "professor",
        wait_seconds: float = 4.0,
    ) -> dict[str, Any]:
        """
        Monitora a sessão principal do WAHA (`professor`).
        - Se estiver WORKING/CONNECTED: retorna ok=True.
        - Se estiver FAILED/STOPPED: tenta um soft `/restart` (sem logout) para reconectar
          automaticamente sem exigir novo QR Code.
        - Se continuar fora do ar ou pedir novo QR (`SCAN_QR_CODE`): retorna ok=False
          para que o sistema notifique a Tatiana no painel.
        """
        from .evolution_client import EvolutionClient

        clean_name = cls._clean_session(session_name)
        if EvolutionClient.is_configured():
            return EvolutionClient.check_and_recover_instance(
                instance_name=clean_name,
                wait_seconds=wait_seconds,
            )
        api_url = cls._get_api_url()
        headers = cls._get_headers()

        try:
            with cls.client(timeout=8.0) as client:
                res = client.get(f"{api_url}/api/sessions?all=true", headers=headers)
                if res.status_code != 200:
                    return {
                        "ok": False,
                        "session": clean_name,
                        "status": f"HTTP_{res.status_code}",
                        "recovered": False,
                        "needs_qr": False,
                    }
                sessions = res.json() if isinstance(res.json(), list) else []
        except Exception as exc:
            logger.warning(f"[WAHA Health] Servidor WAHA inacessível: {exc}")
            return {
                "ok": False,
                "session": clean_name,
                "status": "UNREACHABLE",
                "recovered": False,
                "needs_qr": False,
                "error": str(exc),
            }

        target = next((s for s in sessions if s.get("name") == clean_name), None)
        if not target and sessions:
            target = next(
                (s for s in sessions if s.get("name") == "default"), sessions[0]
            )

        if not target:
            return {
                "ok": False,
                "session": clean_name,
                "status": "MISSING",
                "recovered": False,
                "needs_qr": True,
            }

        resolved_name = cls._clean_session(str(target.get("name") or clean_name))
        status = str(target.get("status") or "UNKNOWN").upper()

        if status in ("WORKING", "CONNECTED"):
            return {
                "ok": True,
                "session": resolved_name,
                "status": status,
                "recovered": False,
                "needs_qr": False,
            }

        if status == "SCAN_QR_CODE":
            return {
                "ok": False,
                "session": resolved_name,
                "status": status,
                "recovered": False,
                "needs_qr": True,
            }

        # Tenta auto-recuperar sessão em FAILED / STOPPED com soft restart (sem perder credenciais)
        if status in ("FAILED", "STOPPED"):
            logger.warning(
                f"[WAHA Health] Sessão '{resolved_name}' em {status}. Tentando /restart automático..."
            )
            try:
                with cls.client(timeout=12.0) as client:
                    client.post(
                        f"{api_url}/api/sessions/{resolved_name}/restart",
                        headers=headers,
                    )
                if wait_seconds > 0:
                    time.sleep(wait_seconds)
                with cls.client(timeout=8.0) as client:
                    recheck = client.get(
                        f"{api_url}/api/sessions/{resolved_name}", headers=headers
                    )
                    if recheck.status_code == 200:
                        new_status = str(
                            (recheck.json() or {}).get("status") or status
                        ).upper()
                    else:
                        new_status = status
            except Exception as exc:
                logger.warning(
                    f"[WAHA Health] Falha no auto-restart de '{resolved_name}': {exc}"
                )
                new_status = status

            if new_status in ("WORKING", "CONNECTED", "STARTING"):
                logger.info(
                    f"[WAHA Health] Sessão '{resolved_name}' recuperada automaticamente ({new_status})."
                )
                return {
                    "ok": True,
                    "session": resolved_name,
                    "status": new_status,
                    "recovered": True,
                    "needs_qr": False,
                }

            return {
                "ok": False,
                "session": resolved_name,
                "status": new_status,
                "recovered": False,
                "needs_qr": new_status == "SCAN_QR_CODE",
            }

        return {
            "ok": status == "STARTING",
            "session": resolved_name,
            "status": status,
            "recovered": False,
            "needs_qr": False,
        }


__all__ = ["WahaHttpClient", "WahaService"]
