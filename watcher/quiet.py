"""Тихий режим: пока он включён, громких тревог нет, всё приходит тихими сообщениями.
Выключается сам через заданное время, чтобы не забыть и не проспать важную тревогу."""
import json
import time
from pathlib import Path

_FILE = Path("quiet.json")


def _until() -> float:
    try:
        return float(json.loads(_FILE.read_text(encoding="utf-8")).get("until", 0))
    except Exception:
        return 0.0


def set_quiet(hours: float) -> None:
    """hours > 0 включает тихий режим на это время, 0 выключает."""
    until = time.time() + hours * 3600 if hours > 0 else 0
    try:
        _FILE.write_text(json.dumps({"until": until}), encoding="utf-8")
    except Exception:
        pass


def is_quiet() -> bool:
    return time.time() < _until()


def mode_text() -> str:
    left = _until() - time.time()
    if left <= 0:
        return "🔔 Режим: громкий"
    h, m = int(left // 3600), int(left % 3600 // 60)
    return f"🔕 Режим: тихий, ещё {h} ч {m} мин"
