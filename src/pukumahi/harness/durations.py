"""The short duration syntax of `/timer` and `/watch`: `90s`, `30m`, `2h`, `1h30m`, `1d`."""

from __future__ import annotations

import re

_DURATION = re.compile(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", re.IGNORECASE)
_UNIT_SECONDS = (86_400, 3_600, 60, 1)


def parse_duration(text: str) -> int | None:
    """Seconds in a duration such as `1h30m`, or None if `text` is not one (or is zero)."""
    match = _DURATION.fullmatch(text.strip())
    if match is None or not any(match.groups()):
        return None
    total = sum(
        int(part) * unit for part, unit in zip(match.groups(), _UNIT_SECONDS, strict=True) if part
    )
    return total or None


def format_duration(seconds: float) -> str:
    """`5400` -> `1h30m` (the syntax `parse_duration` reads); sub-second parts are dropped."""
    remaining = int(seconds)
    parts: list[str] = []
    for unit, suffix in zip(_UNIT_SECONDS, "dhms", strict=True):
        count, remaining = divmod(remaining, unit)
        if count:
            parts.append(f"{count}{suffix}")
    return "".join(parts) or "0s"
