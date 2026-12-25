"""
Soniox usage tracking (service type VOICE_TO_TEXT).

Soniox bills by audio processed, so each recording session records how much
audio was streamed to Soniox. Audio is 16 kHz, 16-bit, mono PCM:
32,000 bytes = 1 second.

Every session is appended to a JSONL file (always on, the source of truth for
reconciliation). Writing to the database is opt-in (USAGE_DB_ENABLED=true)
until the target table (p_usage_event) is confirmed.

.env settings:
  SONIOX_RATE_PER_HOUR              USD per audio hour, transcription (default 0 = cost not estimated)
  SONIOX_TRANSLATION_RATE_PER_HOUR  extra USD per audio hour when translation is on (default 0)
  USAGE_LOG_PATH                    JSONL file (default backend/usage/voice_to_text_usage.jsonl)
  USAGE_DB_ENABLED                  "true" to also insert into voice_to_text_usage in DB_* database
"""

import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Optional

BYTES_PER_SECOND = 16000 * 2 * 1  # 16 kHz, 16-bit, mono
SERVICE_TYPE = "VOICE_TO_TEXT"
PROVIDER = "soniox"

_DEFAULT_LOG = os.path.join(os.path.dirname(__file__), "usage", "voice_to_text_usage.jsonl")
_write_lock = threading.Lock()


def _rate(name: str) -> float:
    try:
        return float(os.getenv(name, "0") or 0)
    except ValueError:
        return 0.0


def audio_seconds(audio_bytes: int) -> float:
    return round(audio_bytes / BYTES_PER_SECOND, 2)


def estimate_cost(seconds: float, translation: bool) -> Optional[float]:
    """Estimated USD cost, or None when no rate is configured."""
    rate = _rate("SONIOX_RATE_PER_HOUR")
    if translation:
        rate += _rate("SONIOX_TRANSLATION_RATE_PER_HOUR")
    if rate <= 0:
        return None
    return round(seconds / 3600 * rate, 6)


def build_record(*, audio_bytes: int, started_at: datetime, ended_at: datetime,
                 model: str, doctor_lang: str, patient_lang: str,
                 meta: Dict[str, Any]) -> Dict[str, Any]:
    seconds = audio_seconds(audio_bytes)
    translation = doctor_lang != patient_lang
    return {
        "service_type": SERVICE_TYPE,
        "provider": PROVIDER,
        "model": model,
        "started_at": started_at.isoformat(),
        "ended_at": ended_at.isoformat(),
        "wall_seconds": round((ended_at - started_at).total_seconds(), 2),
        "audio_bytes": audio_bytes,
        "audio_seconds": seconds,
        "translation": translation,
        "doctor_lang": doctor_lang,
        "patient_lang": patient_lang,
        "tenant_id": meta.get("tenant_id") or None,
        "role": meta.get("role") or None,
        "doctor_id": meta.get("doctor_id") or None,
        "patient_id": meta.get("patient_id") or None,
        "estimated_cost_usd": estimate_cost(seconds, translation),
    }


def _append_jsonl(record: Dict[str, Any]) -> None:
    path = os.getenv("USAGE_LOG_PATH") or _DEFAULT_LOG
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with _write_lock, open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def _insert_db(record: Dict[str, Any]) -> None:
    import psycopg2
    conn = psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "pces_base"),
        user=os.getenv("DB_USER", "pcesuser"),
        password=os.getenv("DB_PASSWORD"),
        connect_timeout=10,
    )
    try:
        with conn, conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS voice_to_text_usage (
                    id SERIAL PRIMARY KEY,
                    service_type VARCHAR(32) NOT NULL,
                    provider VARCHAR(32) NOT NULL,
                    model VARCHAR(64),
                    started_at TIMESTAMPTZ NOT NULL,
                    ended_at TIMESTAMPTZ NOT NULL,
                    audio_seconds NUMERIC(12,2) NOT NULL,
                    translation BOOLEAN NOT NULL,
                    doctor_lang VARCHAR(10),
                    patient_lang VARCHAR(10),
                    tenant_id VARCHAR(64),
                    role VARCHAR(32),
                    doctor_id VARCHAR(64),
                    patient_id VARCHAR(64),
                    estimated_cost_usd NUMERIC(12,6),
                    created_at TIMESTAMPTZ DEFAULT NOW()
                )
            """)
            cur.execute("""
                INSERT INTO voice_to_text_usage
                (service_type, provider, model, started_at, ended_at, audio_seconds, translation,
                 doctor_lang, patient_lang, tenant_id, role, doctor_id, patient_id, estimated_cost_usd)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """, (record["service_type"], record["provider"], record["model"],
                  record["started_at"], record["ended_at"], record["audio_seconds"],
                  record["translation"], record["doctor_lang"], record["patient_lang"],
                  record["tenant_id"], record["role"],
                  None if record["doctor_id"] is None else str(record["doctor_id"]),
                  None if record["patient_id"] is None else str(record["patient_id"]),
                  record["estimated_cost_usd"]))
    finally:
        conn.close()


def record_usage(record: Dict[str, Any]) -> None:
    """Persist one session's usage. Never raises: usage tracking must not break a session."""
    if record.get("audio_bytes", 0) <= 0:
        return
    try:
        _append_jsonl(record)
        print(f"📊 {SERVICE_TYPE}: {record['audio_seconds']}s audio, cost={record['estimated_cost_usd']}")
    except Exception as e:
        print(f"⚠️ Usage log write failed: {e}")
    if os.getenv("USAGE_DB_ENABLED", "").lower() == "true":
        try:
            _insert_db(record)
        except Exception as e:
            print(f"⚠️ Usage DB insert failed: {e}")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)
