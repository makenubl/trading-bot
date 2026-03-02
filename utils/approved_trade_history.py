import json
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


APPROVED_HISTORY_FILE = os.path.join(
    os.path.dirname(os.path.dirname(__file__)),
    "data",
    "approved_trade_history.json",
)
_lock = threading.Lock()
_MAX_ENTRIES = 2000


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_entries() -> List[Dict[str, Any]]:
    try:
        if not os.path.exists(APPROVED_HISTORY_FILE):
            return []
        with open(APPROVED_HISTORY_FILE, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if isinstance(payload, dict):
            entries = payload.get("entries", [])
            return entries if isinstance(entries, list) else []
        if isinstance(payload, list):
            return payload
        return []
    except Exception:
        return []


def _save_entries(entries: List[Dict[str, Any]]) -> None:
    try:
        os.makedirs(os.path.dirname(APPROVED_HISTORY_FILE), exist_ok=True)
        trimmed = entries[-_MAX_ENTRIES:]
        payload = {
            "updated_at": _now_iso(),
            "count": len(trimmed),
            "entries": trimmed,
        }
        with open(APPROVED_HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def record_approved_signal(
    symbol: str,
    signal,
    source: str = "master_engine",
    meta: Optional[Dict[str, Any]] = None,
) -> str:
    """Create persistent record for an AI/engine-approved trade candidate."""
    approval_id = f"{symbol}:{int(datetime.now(timezone.utc).timestamp() * 1000)}"
    signal_type = getattr(getattr(signal, "signal_type", None), "name", None)
    signal_strength = getattr(signal, "strength", None)
    entry_price = getattr(signal, "entry_price", None)

    entry = {
        "approval_id": approval_id,
        "approved_at": _now_iso(),
        "symbol": symbol,
        "source": source,
        "signal_type": signal_type,
        "signal_strength": signal_strength,
        "entry_price": entry_price,
        "regime": (meta or {}).get("regime"),
        "ml_direction": (meta or {}).get("ml_direction"),
        "ml_confidence": (meta or {}).get("ml_confidence"),
        "agreement_score": (meta or {}).get("agreement_score"),
        "setup_grade": (meta or {}).get("setup_grade"),
        "rr_ratio": (meta or {}).get("rr_ratio"),
        "outcome": "pending",
        "outcome_at": None,
        "outcome_reason": None,
        "trade": None,
    }

    with _lock:
        entries = _load_entries()
        entries.append(entry)
        _save_entries(entries)

    return approval_id


def update_approved_outcome(
    approval_id: str,
    outcome: str,
    reason: Optional[str] = None,
    trade: Optional[Dict[str, Any]] = None,
) -> None:
    """Update previously recorded approved signal with final system action."""
    with _lock:
        entries = _load_entries()
        for idx in range(len(entries) - 1, -1, -1):
            if entries[idx].get("approval_id") == approval_id:
                entries[idx]["outcome"] = outcome
                entries[idx]["outcome_at"] = _now_iso()
                entries[idx]["outcome_reason"] = reason
                if trade is not None:
                    entries[idx]["trade"] = trade
                break
        _save_entries(entries)


def get_approved_history(limit: int = 200) -> List[Dict[str, Any]]:
    entries = _load_entries()
    if limit <= 0:
        return entries
    return entries[-limit:]
