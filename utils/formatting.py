from __future__ import annotations

import html
from typing import Dict

RARITY_EMOJI: Dict[str, str] = {
    "common": "⚪",
    "rare": "🔵",
    "epic": "🟣",
    "legendary": "🟡",
    "mythic": "🔴",
}

ELEMENT_EMOJI: Dict[str, str] = {
    "fire": "🔥",
    "water": "💧",
    "wind": "🌪",
    "earth": "🪨",
    "light": "✨",
    "dark": "🌑",
}


def format_stars(stars: int) -> str:
    stars = max(1, min(5, int(stars)))
    return "⭐" * stars


def format_number(value: int | float) -> str:
    if isinstance(value, float):
        return f"{value:,.1f}".replace(",", " ")
    return f"{int(value):,}".replace(",", " ")


def format_duration(seconds: int, lang: str = "uz") -> str:
    seconds = max(0, int(seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if lang == "ru":
        if hours > 0:
            return f"{hours}ч {minutes}м"
        if minutes > 0:
            return f"{minutes}м {secs}с"
        return f"{secs}с"
    if hours > 0:
        return f"{hours}s {minutes}d"
    if minutes > 0:
        return f"{minutes}d {secs}s"
    return f"{secs}s"


def escape_html(text: str) -> str:
    return html.escape(str(text or ""))


def truncate_text(text: str, max_len: int = 180) -> str:
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"
