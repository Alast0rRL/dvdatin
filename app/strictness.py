"""Пресеты строгости отбора: доля анкет, которые лайкает модель вкуса по фото."""
from __future__ import annotations

#: key -> (подпись, photo_taste.like_share)
STRICTNESS_PRESETS: dict[str, tuple[str, float]] = {
    "strict": ("Строго — большой город (верхние 20%)", 0.20),
    "medium": ("Средне (верхние 30%)", 0.30),
    "soft": ("Мягко — маленький город (верхние 40%)", 0.40),
}


def detect_strictness(like_share: float) -> str | None:
    """Ключ пресета с таким like_share (с точностью 0.001) или None."""
    for key, (_, share) in STRICTNESS_PRESETS.items():
        if abs(float(like_share) - share) < 0.001:
            return key
    return None


def read_like_share(config_path: object) -> float:
    """photo_taste.like_share из config.yaml (0.20, если нет или ошибка)."""
    import yaml

    try:
        with open(config_path, encoding="utf-8") as f:  # type: ignore[arg-type]
            raw = yaml.safe_load(f) or {}
        return float((raw.get("photo_taste") or {}).get("like_share", 0.20))
    except Exception:
        return 0.20
