"""Fan speed list ordering and the shown-speed -> unit-speed mapping."""
from __future__ import annotations

_SPEED_RANK = [
    "auto", "silent", "quiet", "mute", "sleep", "lowest", "low", "mid-low", "middle-low",
    "medium-low", "mid", "middle", "medium", "mid-high", "middle-high", "medium-high",
    "high", "highest", "strong", "top", "turbo", "max", "full",
]


def speed_order(modes: list[str]) -> list[str]:
    """Sort fan speeds slowest to fastest when their names are known (selects often
    list them alphabetically); unknown names keep their place after the known ones."""
    rank = {name: i for i, name in enumerate(_SPEED_RANK)}
    known = sorted((m for m in modes if m.lower() in rank), key=lambda m: rank[m.lower()])
    return known + [m for m in modes if m.lower() not in rank]


def parse_speed_map(text: str | None) -> list[tuple[str, str]]:
    """Parse lines like "High=Strong" into [(shown, unit speed)]. Empty means no
    mapping (show the unit's own speeds). Raises ValueError on a bad line."""
    pairs: list[tuple[str, str]] = []
    for raw_line in (text or "").replace(",", "\n").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if "=" not in line:
            raise ValueError(f"'{line}' has no '='")
        shown, unit = (part.strip() for part in line.split("=", 1))
        if not shown or not unit:
            raise ValueError(f"'{line}' is missing a name")
        if any(s.lower() == shown.lower() for s, _ in pairs):
            raise ValueError(f"'{shown}' is listed twice")
        pairs.append((shown, unit))
    return pairs


def resolve(name: str, available: list[str]) -> str | None:
    """The unit's own spelling of a speed name, matched case-insensitively."""
    return next((a for a in available if a.lower() == name.lower()), None)


def nearest_shown(raw: str, pairs: list[tuple[str, str]], ordered_raw: list[str]) -> str | None:
    """The shown speed for a unit speed: its own mapping if it has one, otherwise the
    shown speed whose unit speed is nearest in the slow-to-fast order (ties go to the
    slower one; Auto only matches Auto)."""
    for shown, unit in pairs:
        if unit.lower() == raw.lower():
            return shown
    lower = [r.lower() for r in ordered_raw]
    if raw.lower() not in lower:
        return None
    i = lower.index(raw.lower())
    best: tuple[int, int, str] | None = None
    for shown, unit in pairs:
        if unit.lower() == "auto" or unit.lower() not in lower:
            continue
        j = lower.index(unit.lower())
        key = (abs(j - i), j)
        if best is None or key < best[:2]:
            best = (key[0], key[1], shown)
    return best[2] if best else None
