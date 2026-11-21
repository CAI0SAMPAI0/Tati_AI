"""
Telemetria leve de latência, uso de tokens e erros de IA + Colab + Backups.

- Armazena contadores agregados no Redis (compartilhados entre réplicas Gunicorn e Celery, <10 KB de RAM).
- Nunca levanta exceção se o Redis estiver indisponível.
- Expõe resumo JSON para o Dashboard Admin (`/dashboard/system/health`) e formato Prometheus
  para scraping do Grafana (`/metrics/prometheus`).
"""

from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Dict, List

from django.core.cache import cache

logger = logging.getLogger("ai_metrics")

AI_METRICS_INDEX_KEY = "tati:ai_metrics:keys"
AI_METRICS_PREFIX = "tati:ai_metrics:bucket:"
AI_METRICS_TTL_SEC = 86400 * 2  # mantém janela de 48h


def _sanitize_label(value: str) -> str:
    return (
        str(value or "unknown")
        .strip()
        .replace('"', "")
        .replace("\n", "")
        .replace(" ", "_")[:64]
    )


def record_ai_call(
    *,
    feature: str,
    provider: str,
    model: str = "default",
    latency_ms: float = 0.0,
    input_tokens: int = 0,
    output_tokens: int = 0,
    ok: bool = True,
) -> None:
    """Registra uma chamada de IA ou job Colab no Redis e emite log estruturado para Loki/Grafana."""
    feat = _sanitize_label(feature)
    prov = _sanitize_label(provider)
    mod = _sanitize_label(model)
    total_tokens = max(0, int(input_tokens or 0)) + max(0, int(output_tokens or 0))
    lat = max(0.0, float(latency_ms or 0.0))

    logger.info(
        "[ai_metrics] feature=%s provider=%s model=%s ok=%s latency_ms=%.1f in_tok=%d out_tok=%d",
        feat,
        prov,
        mod,
        ok,
        lat,
        int(input_tokens or 0),
        int(output_tokens or 0),
    )

    try:
        bucket_id = f"{feat}|{prov}|{mod}"
        bucket_key = f"{AI_METRICS_PREFIX}{bucket_id}"

        existing = cache.get(bucket_key)
        if not isinstance(existing, dict):
            existing = {
                "feature": feat,
                "provider": prov,
                "model": mod,
                "calls": 0,
                "errors": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "total_latency_ms": 0.0,
                "max_latency_ms": 0.0,
                "last_seen": "",
            }

        existing["calls"] = int(existing.get("calls", 0)) + 1
        if not ok:
            existing["errors"] = int(existing.get("errors", 0)) + 1
        existing["input_tokens"] = int(existing.get("input_tokens", 0)) + max(0, int(input_tokens or 0))
        existing["output_tokens"] = int(existing.get("output_tokens", 0)) + max(0, int(output_tokens or 0))
        existing["total_tokens"] = int(existing.get("total_tokens", 0)) + total_tokens
        existing["total_latency_ms"] = round(float(existing.get("total_latency_ms", 0.0)) + lat, 2)
        existing["max_latency_ms"] = round(max(float(existing.get("max_latency_ms", 0.0)), lat), 2)
        existing["last_seen"] = datetime.now(timezone.utc).isoformat()

        cache.set(bucket_key, existing, timeout=AI_METRICS_TTL_SEC)

        index_list = cache.get(AI_METRICS_INDEX_KEY)
        if not isinstance(index_list, list):
            index_list = []
        if bucket_id not in index_list:
            index_list.append(bucket_id)
            if len(index_list) > 200:
                index_list = index_list[-200:]
            cache.set(AI_METRICS_INDEX_KEY, index_list, timeout=AI_METRICS_TTL_SEC)
    except Exception:
        pass


@contextmanager
def track_ai_call(feature: str, provider: str, model: str = "default"):
    """Context manager prático para medir latência de chamadas de IA."""
    t0 = time.perf_counter()
    state = {"input_tokens": 0, "output_tokens": 0, "ok": True, "model": model}
    try:
        yield state
    except Exception:
        state["ok"] = False
        raise
    finally:
        record_ai_call(
            feature=feature,
            provider=provider,
            model=state.get("model") or model,
            latency_ms=(time.perf_counter() - t0) * 1000.0,
            input_tokens=int(state.get("input_tokens") or 0),
            output_tokens=int(state.get("output_tokens") or 0),
            ok=bool(state.get("ok", True)),
        )


def get_ai_metrics_summary() -> Dict[str, Any]:
    """Retorna resumo agregado de uso de IA para o Dashboard Admin."""
    buckets: List[Dict[str, Any]] = []
    totals = {
        "total_calls": 0,
        "total_errors": 0,
        "total_tokens": 0,
        "avg_latency_ms": 0.0,
    }
    total_lat_sum = 0.0

    try:
        index_list = cache.get(AI_METRICS_INDEX_KEY) or []
        for bucket_id in index_list:
            b = cache.get(f"{AI_METRICS_PREFIX}{bucket_id}")
            if not isinstance(b, dict):
                continue
            calls = int(b.get("calls", 0))
            if calls <= 0:
                continue
            avg_lat = round(float(b.get("total_latency_ms", 0.0)) / calls, 1)
            entry = {
                "feature": b.get("feature", "unknown"),
                "provider": b.get("provider", "unknown"),
                "model": b.get("model", "default"),
                "calls": calls,
                "errors": int(b.get("errors", 0)),
                "total_tokens": int(b.get("total_tokens", 0)),
                "avg_latency_ms": avg_lat,
                "max_latency_ms": round(float(b.get("max_latency_ms", 0.0)), 1),
                "last_seen": b.get("last_seen", ""),
            }
            buckets.append(entry)
            totals["total_calls"] += calls
            totals["total_errors"] += entry["errors"]
            totals["total_tokens"] += entry["total_tokens"]
            total_lat_sum += float(b.get("total_latency_ms", 0.0))
    except Exception:
        pass

    if totals["total_calls"] > 0:
        totals["avg_latency_ms"] = round(total_lat_sum / totals["total_calls"], 1)

    buckets.sort(key=lambda x: x["calls"], reverse=True)
    return {
        **totals,
        "by_feature": buckets[:25],
    }


def render_prometheus_metrics() -> str:
    """Exporta métricas em formato texto Prometheus (`text/plain; version=0.0.4`)."""
    lines: List[str] = [
        "# HELP tati_ai_llm_calls_total Total de chamadas de IA/Colab registradas na janela recente",
        "# TYPE tati_ai_llm_calls_total counter",
    ]
    summary = get_ai_metrics_summary()
    for row in summary.get("by_feature", []):
        lbl = f'feature="{row["feature"]}",provider="{row["provider"]}",model="{row["model"]}"'
        lines.append(f'tati_ai_llm_calls_total{{{lbl}}} {row["calls"]}')

    lines.append("# HELP tati_ai_llm_errors_total Total de erros em chamadas de IA/Colab")
    lines.append("# TYPE tati_ai_llm_errors_total counter")
    for row in summary.get("by_feature", []):
        lbl = f'feature="{row["feature"]}",provider="{row["provider"]}",model="{row["model"]}"'
        lines.append(f'tati_ai_llm_errors_total{{{lbl}}} {row["errors"]}')

    lines.append("# HELP tati_ai_llm_tokens_total Total de tokens consumidos por feature/provedor")
    lines.append("# TYPE tati_ai_llm_tokens_total counter")
    for row in summary.get("by_feature", []):
        lbl = f'feature="{row["feature"]}",provider="{row["provider"]}",model="{row["model"]}"'
        lines.append(f'tati_ai_llm_tokens_total{{{lbl}}} {row["total_tokens"]}')

    lines.append("# HELP tati_ai_llm_latency_ms_avg Latência média em ms por feature/provedor")
    lines.append("# TYPE tati_ai_llm_latency_ms_avg gauge")
    for row in summary.get("by_feature", []):
        lbl = f'feature="{row["feature"]}",provider="{row["provider"]}",model="{row["model"]}"'
        lines.append(f'tati_ai_llm_latency_ms_avg{{{lbl}}} {row["avg_latency_ms"]}')

    # Estado do Colab CLI e último backup
    try:
        from shared.colab_runner import ColabRunner

        colab_up = 1 if ColabRunner.is_available() else 0
    except Exception:
        colab_up = 0
    lines.extend(
        [
            "# HELP tati_ai_colab_available Indica se o Google Colab CLI está habilitado e disponível (1=sim, 0=nao)",
            "# TYPE tati_ai_colab_available gauge",
            f"tati_ai_colab_available {colab_up}",
        ]
    )

    last_backup_ts = 0
    backup_drive_ok = 0
    try:
        from shared.backup_drive import read_backup_status

        st = read_backup_status()
        if st:
            last_backup_ts = int(st.get("completed_at_ts") or 0)
            backup_drive_ok = 1 if st.get("drive_uploaded") else 0
    except Exception:
        pass
    lines.extend(
        [
            "# HELP tati_ai_backup_last_success_timestamp Timestamp Unix do último backup concluído",
            "# TYPE tati_ai_backup_last_success_timestamp gauge",
            f"tati_ai_backup_last_success_timestamp {last_backup_ts}",
            "# HELP tati_ai_backup_drive_ok Indica se o último backup foi enviado ao Google Drive (1=sim, 0=nao)",
            "# TYPE tati_ai_backup_drive_ok gauge",
            f"tati_ai_backup_drive_ok {backup_drive_ok}",
        ]
    )

    return "\n".join(lines) + "\n"
