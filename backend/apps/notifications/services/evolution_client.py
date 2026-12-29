from __future__ import annotations

import base64
import io
import logging
import os
import time
from typing import Any, Optional

import httpx
from shared.cache import sync_cache_get, sync_cache_set
from shared.url_safety import sanitize_safe_identifier

logger = logging.getLogger(__name__)

_QR_CACHE_PREFIX = "evolution_qr_b64_v1:"


def _map_evolution_state(raw_state: Any) -> str:
    state = str(raw_state or "").strip().lower()
    if state in ("open", "connected", "working"):
        return "WORKING"
    if state in ("connecting", "qrcode", "scan_qr_code", "pairing"):
        return "SCAN_QR_CODE"
    if state in ("close", "closed", "disconnected", "stopped", "refused"):
        return "STOPPED"
    if not state:
        return "STOPPED"
    return state.upper()


def _decode_b64_image(raw_b64: str) -> Optional[bytes]:
    if not raw_b64 or not isinstance(raw_b64, str):
        return None
    cleaned = raw_b64.strip()
    if "," in cleaned and cleaned.lower().startswith("data:image"):
        cleaned = cleaned.split(",", 1)[1]
    try:
        data = base64.b64decode(cleaned)
        return data if len(data) > 100 else None
    except Exception:
        return None


def _render_qr_code_png(qr_text: str) -> Optional[bytes]:
    if not qr_text or not isinstance(qr_text, str) or len(qr_text.strip()) < 10:
        return None
    try:
        import qrcode

        img = qrcode.make(qr_text.strip())
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        data = buf.getvalue()
        return data if len(data) > 100 else None
    except Exception:
        return None


def _extract_qr_png_from_payload(data: Any) -> tuple[Optional[bytes], str]:
    if not isinstance(data, dict):
        return None, ""
    qr_obj = data.get("qrcode") if isinstance(data.get("qrcode"), dict) else {}
    qr_b64 = str(data.get("base64") or qr_obj.get("base64") or "").strip()
    img = _decode_b64_image(qr_b64)
    if img:
        return img, qr_b64
    qr_code = str(data.get("code") or qr_obj.get("code") or "").strip()
    if qr_code:
        rendered = _render_qr_code_png(qr_code)
        if rendered:
            return rendered, base64.b64encode(rendered).decode("ascii")
    return None, ""


class EvolutionClient:
    """Cliente HTTP completo para Evolution API v2."""

    @classmethod
    def get_api_url(cls) -> str:
        return (os.getenv("EVOLUTION_API_URL") or "").strip().rstrip("/")

    @classmethod
    def get_api_key(cls) -> str:
        return (os.getenv("EVOLUTION_API_KEY") or "").strip()

    @classmethod
    def is_configured(cls) -> bool:
        return bool(cls.get_api_url())

    @classmethod
    def get_headers(cls, content_type: Optional[str] = None) -> dict[str, str]:
        headers: dict[str, str] = {}
        if content_type:
            headers["Content-Type"] = content_type
        api_key = cls.get_api_key()
        if api_key:
            headers["apikey"] = api_key
        return headers

    @staticmethod
    def _clean_instance(instance_name: str) -> str:
        return sanitize_safe_identifier(instance_name, fallback="professor")

    @classmethod
    def _cache_qr(cls, instance_name: str, qr_b64: str) -> None:
        if qr_b64 and isinstance(qr_b64, str) and len(qr_b64) > 100:
            try:
                sync_cache_set(f"{_QR_CACHE_PREFIX}{instance_name}", qr_b64, ttl=55)
            except Exception:
                pass

    @classmethod
    def _get_cached_qr_bytes(cls, instance_name: str) -> Optional[bytes]:
        try:
            cached = sync_cache_get(f"{_QR_CACHE_PREFIX}{instance_name}")
            if isinstance(cached, str):
                return _decode_b64_image(cached)
        except Exception:
            pass
        return None

    @classmethod
    def fetch_instances(cls) -> list[dict[str, Any]]:
        api_url = cls.get_api_url()
        if not api_url:
            return []
        try:
            with httpx.Client(timeout=8.0) as client:
                res = client.get(
                    f"{api_url}/instance/fetchInstances", headers=cls.get_headers()
                )
                if res.status_code != 200:
                    logger.warning(
                        "[Evolution] fetchInstances HTTP %s: %s",
                        res.status_code,
                        res.text[:200],
                    )
                    return []
                raw_list = res.json()
                if not isinstance(raw_list, list):
                    return []
                normalized: list[dict[str, Any]] = []
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    inst_obj = (
                        item.get("instance")
                        if isinstance(item.get("instance"), dict)
                        else item
                    )
                    name = str(
                        inst_obj.get("instanceName") or item.get("name") or ""
                    ).strip()
                    if not name:
                        continue
                    raw_state = (
                        item.get("connectionStatus")
                        or inst_obj.get("status")
                        or inst_obj.get("state")
                        or "close"
                    )
                    owner_jid = str(
                        item.get("ownerJid") or inst_obj.get("owner") or ""
                    ).strip()
                    profile_name = str(
                        item.get("profileName") or inst_obj.get("profileName") or ""
                    ).strip()
                    normalized.append(
                        {
                            "name": name,
                            "status": _map_evolution_state(raw_state),
                            "raw_status": str(raw_state),
                            "engine": "evolution",
                            "provider": "evolution",
                            "me": (
                                {"id": owner_jid, "pushName": profile_name}
                                if (owner_jid or profile_name)
                                else None
                            ),
                        }
                    )
                return normalized
        except Exception as exc:
            logger.warning("[Evolution] Erro ao listar instâncias: %s", exc)
            return []

    @classmethod
    def get_connection_state(cls, instance_name: str) -> str:
        clean = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return "STOPPED"
        try:
            with httpx.Client(timeout=6.0) as client:
                res = client.get(
                    f"{api_url}/instance/connectionState/{clean}",
                    headers=cls.get_headers(),
                )
                if res.status_code == 200:
                    data = res.json() if res.content else {}
                    inst = data.get("instance") if isinstance(data, dict) else {}
                    raw = (inst or {}).get("state") or (
                        data.get("state") if isinstance(data, dict) else ""
                    )
                    return _map_evolution_state(raw)
        except Exception as exc:
            logger.debug("[Evolution] get_connection_state(%s) erro: %s", clean, exc)
        return "STOPPED"

    @classmethod
    def start_instance(cls, instance_name: str) -> dict[str, Any]:
        clean = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return {
                "success": False,
                "session": clean,
                "status": "STOPPED",
                "error": "EVOLUTION_API_URL não configurada.",
            }

        headers = cls.get_headers(content_type="application/json")
        try:
            state = cls.get_connection_state(clean)
            if state == "WORKING":
                return {
                    "success": True,
                    "session": clean,
                    "status": "WORKING",
                    "provider": "evolution",
                }

            with httpx.Client(timeout=15.0) as client:
                # 1. Tenta conectar instância existente
                conn_res = client.get(
                    f"{api_url}/instance/connect/{clean}", headers=cls.get_headers()
                )
                if conn_res.status_code == 200:
                    data = conn_res.json() if conn_res.content else {}
                    qr_b64 = (
                        data.get("base64")
                        or (data.get("qrcode") or {}).get("base64")
                        or ""
                    )
                    if qr_b64:
                        cls._cache_qr(clean, qr_b64)
                    return {
                        "success": True,
                        "session": clean,
                        "status": "SCAN_QR_CODE" if qr_b64 else "STARTING",
                        "provider": "evolution",
                        "pairing_code": data.get("pairingCode") or "",
                        "data": data,
                    }

                # 2. Se não existe (404), cria instância nova com Baileys + QR Code
                create_payload = {
                    "instanceName": clean,
                    "qrcode": True,
                    "integration": "WHATSAPP-BAILEYS",
                }
                create_res = client.post(
                    f"{api_url}/instance/create",
                    headers=headers,
                    json=create_payload,
                )
                if create_res.status_code in (200, 201):
                    data = create_res.json() if create_res.content else {}
                    qr_obj = (
                        data.get("qrcode")
                        if isinstance(data.get("qrcode"), dict)
                        else {}
                    )
                    qr_b64 = qr_obj.get("base64") or data.get("base64") or ""
                    if qr_b64:
                        cls._cache_qr(clean, qr_b64)
                    return {
                        "success": True,
                        "session": clean,
                        "status": "SCAN_QR_CODE" if qr_b64 else "STARTING",
                        "provider": "evolution",
                        "pairing_code": qr_obj.get("pairingCode") or "",
                        "data": data,
                    }

                # 3. Se já existia (403/409), força /instance/connect
                retry_res = client.get(
                    f"{api_url}/instance/connect/{clean}", headers=cls.get_headers()
                )
                if retry_res.status_code == 200:
                    data = retry_res.json() if retry_res.content else {}
                    qr_b64 = (
                        data.get("base64")
                        or (data.get("qrcode") or {}).get("base64")
                        or ""
                    )
                    if qr_b64:
                        cls._cache_qr(clean, qr_b64)
                    return {
                        "success": True,
                        "session": clean,
                        "status": "SCAN_QR_CODE" if qr_b64 else "STARTING",
                        "provider": "evolution",
                        "data": data,
                    }
                return {
                    "success": False,
                    "session": clean,
                    "status": "STOPPED",
                    "error": f"Evolution HTTP {create_res.status_code}: {create_res.text[:200]}",
                }
        except Exception as exc:
            logger.warning("[Evolution] Erro ao iniciar instância %s: %s", clean, exc)
            return {
                "success": False,
                "session": clean,
                "status": "STOPPED",
                "error": str(exc)[:200],
            }

    @classmethod
    def restart_instance(cls, instance_name: str) -> dict[str, Any]:
        clean = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return {
                "success": False,
                "session": clean,
                "error": "EVOLUTION_API_URL não configurada.",
            }
        try:
            current_state = cls.get_connection_state(clean)
            if current_state == "STOPPED":
                # Evita crash do Baileys ao chamar /restart em instância já fechada
                return cls.start_instance(clean)
            with httpx.Client(timeout=15.0) as client:
                r = client.post(
                    f"{api_url}/instance/restart/{clean}", headers=cls.get_headers()
                )
                if r.status_code not in (200, 201):
                    client.put(
                        f"{api_url}/instance/restart/{clean}", headers=cls.get_headers()
                    )
                time.sleep(1.2)
            return cls.start_instance(clean)
        except Exception as exc:
            logger.warning("[Evolution] Erro ao reiniciar instância %s: %s", clean, exc)
            return {"success": False, "session": clean, "error": str(exc)[:200]}

    @classmethod
    def stop_instance(cls, instance_name: str) -> dict[str, Any]:
        clean = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return {"success": True, "status": "STOPPED"}
        try:
            with httpx.Client(timeout=12.0) as client:
                client.delete(
                    f"{api_url}/instance/logout/{clean}", headers=cls.get_headers()
                )
        except Exception as exc:
            logger.warning(
                "[Evolution] Erro ao desconectar instância %s: %s", clean, exc
            )
        return {
            "success": True,
            "session": clean,
            "status": "STOPPED",
            "provider": "evolution",
        }

    @classmethod
    def get_qr_image(cls, instance_name: str) -> Optional[bytes]:
        clean = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return None
        try:
            with httpx.Client(timeout=15.0) as client:
                for attempt in range(5):
                    res = client.get(
                        f"{api_url}/instance/connect/{clean}", headers=cls.get_headers()
                    )
                    if res.status_code == 404:
                        cls.start_instance(clean)
                        cached = cls._get_cached_qr_bytes(clean)
                        if cached:
                            return cached
                        time.sleep(1.2)
                        continue
                    if res.status_code == 200 and res.content:
                        data = res.json()
                        img_bytes, b64_str = _extract_qr_png_from_payload(data)
                        if img_bytes:
                            cls._cache_qr(clean, b64_str)
                            return img_bytes
                    # Baileys gera o QR de forma assíncrona após o 1º /connect (retorna {"count": 0} inicialmente)
                    if attempt < 4:
                        time.sleep(1.2)
        except Exception as exc:
            logger.warning(
                "[Evolution] Erro ao buscar QR da instância %s: %s", clean, exc
            )
        return cls._get_cached_qr_bytes(clean)

    @classmethod
    def fetch_all_groups(
        cls, instance_name: str, *, get_participants: bool = False
    ) -> list[dict[str, Any]]:
        """Busca todos os grupos em que a instância conectada participa na Evolution API."""
        clean = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return []
        qp = "true" if get_participants else "false"
        try:
            with httpx.Client(timeout=20.0) as client:
                res = client.get(
                    f"{api_url}/group/fetchAllGroups/{clean}?getParticipants={qp}",
                    headers=cls.get_headers(),
                )
                if res.status_code != 200:
                    logger.warning(
                        "[Evolution] fetchAllGroups(%s) HTTP %s: %s",
                        clean,
                        res.status_code,
                        res.text[:200],
                    )
                    return []
                raw = res.json()
                if not isinstance(raw, list):
                    return []
                groups: list[dict[str, Any]] = []
                for g in raw:
                    if not isinstance(g, dict):
                        continue
                    jid = str(g.get("id") or g.get("jid") or "").strip()
                    subject = str(g.get("subject") or g.get("name") or "").strip()
                    if not jid or not subject:
                        continue
                    participants = g.get("participants")
                    size = g.get("size")
                    if size is None and isinstance(participants, list):
                        size = len(participants)
                    groups.append(
                        {
                            "jid": jid,
                            "subject": subject,
                            "participants_count": int(size or 0),
                            "picture_url": str(g.get("pictureUrl") or ""),
                        }
                    )
                groups.sort(key=lambda x: x["subject"].lower())
                return groups
        except Exception as exc:
            logger.warning("[Evolution] Erro ao listar grupos (%s): %s", clean, exc)
            return []

    @staticmethod
    def _normalize_target(target: str) -> str:
        t = (target or "").strip()
        if not t:
            return ""
        if "@g.us" in t or "@s.whatsapp.net" in t or "@lid" in t:
            return t
        digits = "".join(c for c in t if c.isdigit())
        if len(digits) in (10, 11) and not digits.startswith("55"):
            digits = f"55{digits}"
        return digits

    @classmethod
    def send_text(cls, instance_name: str, target: str, text: str) -> tuple[bool, str]:
        clean_inst = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return False, "EVOLUTION_API_URL não configurada."
        dest = cls._normalize_target(target)
        if not dest:
            return False, "Destinatário inválido."
        if not (text or "").strip():
            return False, "Mensagem vazia."

        clean_text = text.strip()
        # WhatsApp/Evolution tem limite confortável ~4000 caracteres por mensagem; quebra em partes se muito longo
        chunks: list[str] = []
        if len(clean_text) <= 3800:
            chunks = [clean_text]
        else:
            buf = ""
            for line in clean_text.splitlines():
                if len(buf) + len(line) + 1 <= 3750:
                    buf = f"{buf}\n{line}" if buf else line
                else:
                    if buf:
                        chunks.append(buf)
                    buf = line[:3750]
            if buf:
                chunks.append(buf)

        try:
            with httpx.Client(timeout=20.0) as client:
                for idx, chunk in enumerate(chunks):
                    payload = {"number": dest, "text": chunk}
                    res = client.post(
                        f"{api_url}/message/sendText/{clean_inst}",
                        headers=cls.get_headers(content_type="application/json"),
                        json=payload,
                    )
                    if res.status_code not in (200, 201):
                        err = f"HTTP {res.status_code}: {res.text[:200]}"
                        logger.warning(
                            "[Evolution] Falha sendText(%s -> %s): %s",
                            clean_inst,
                            dest,
                            err,
                        )
                        return False, err
                    if idx + 1 < len(chunks):
                        time.sleep(0.4)
            logger.info(
                "[Evolution] Texto enviado para %s (%d parte(s), instância=%s)",
                dest,
                len(chunks),
                clean_inst,
            )
            return True, ""
        except Exception as exc:
            logger.error(
                "[Evolution] Erro sendText(%s -> %s): %s", clean_inst, dest, exc
            )
            return False, str(exc)[:200]

    @classmethod
    def send_media(
        cls,
        instance_name: str,
        target: str,
        *,
        media_base64: str = "",
        media_url: str = "",
        caption: str = "",
        mimetype: str = "image/png",
        filename: str = "atividade.png",
        mediatype: str = "image",
    ) -> tuple[bool, str]:
        """Envia imagem/mídia via Evolution API v2 (`POST /message/sendMedia/{instance}`)."""
        clean_inst = cls._clean_instance(instance_name)
        api_url = cls.get_api_url()
        if not api_url:
            return False, "EVOLUTION_API_URL não configurada."
        dest = cls._normalize_target(target)
        if not dest:
            return False, "Destinatário inválido."

        media_value = (media_url or "").strip()
        if media_base64:
            raw_b64 = media_base64.strip()
            if "," in raw_b64 and raw_b64.lower().startswith("data:"):
                raw_b64 = raw_b64.split(",", 1)[1]
            media_value = raw_b64
        if not media_value:
            return False, "Mídia não informada."

        payload = {
            "number": dest,
            "mediatype": mediatype or "image",
            "mimetype": mimetype or "image/png",
            "caption": (caption or "").strip(),
            "media": media_value,
            "fileName": filename or "atividade.png",
        }
        try:
            with httpx.Client(timeout=30.0) as client:
                res = client.post(
                    f"{api_url}/message/sendMedia/{clean_inst}",
                    headers=cls.get_headers(content_type="application/json"),
                    json=payload,
                )
            if res.status_code in (200, 201):
                logger.info(
                    "[Evolution] Mídia enviada para %s (instância=%s)", dest, clean_inst
                )
                return True, ""
            err = f"HTTP {res.status_code}: {res.text[:200]}"
            logger.warning(
                "[Evolution] Falha sendMedia(%s -> %s): %s", clean_inst, dest, err
            )
            return False, err
        except Exception as exc:
            logger.error(
                "[Evolution] Erro sendMedia(%s -> %s): %s", clean_inst, dest, exc
            )
            return False, str(exc)[:200]

    @classmethod
    def check_and_recover_instance(
        cls,
        instance_name: str = "professor",
        wait_seconds: float = 4.0,
    ) -> dict[str, Any]:
        clean = cls._clean_instance(instance_name)
        state = cls.get_connection_state(clean)
        if state == "WORKING":
            return {
                "ok": True,
                "session": clean,
                "status": "WORKING",
                "recovered": False,
                "needs_qr": False,
                "provider": "evolution",
            }
        # Tenta soft restart uma vez
        cls.restart_instance(clean)
        if wait_seconds > 0:
            time.sleep(min(wait_seconds, 6.0))
        new_state = cls.get_connection_state(clean)
        if new_state == "WORKING":
            return {
                "ok": True,
                "session": clean,
                "status": "WORKING",
                "recovered": True,
                "needs_qr": False,
                "provider": "evolution",
            }
        return {
            "ok": False,
            "session": clean,
            "status": new_state,
            "recovered": False,
            "needs_qr": new_state in ("SCAN_QR_CODE", "STOPPED"),
            "provider": "evolution",
        }
