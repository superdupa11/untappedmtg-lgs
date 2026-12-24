"""MTG color identity helpers for the Web templates' identity rings, color dots and guild names.

The ColorIdentities table stores codes in color-pie order ('GW', 'RGW') and the API hands decks'
colors over as a list of those letters; rings and dots are drawn in WUBRG order, so everything is
normalized through color_identity_chars(). Same helpers as UntappedMTG Central's
API/handlers/colors.py, except that lists are accepted too.
"""
from typing import Optional

_ORDER = "WUBRGC"

# Same names as the ColorIdentities seed data, keyed by color set so any ordering works.
_NAMES = {frozenset(code): name for code, name in {
    "W": "Mono White", "U": "Mono Blue", "B": "Mono Black", "R": "Mono Red", "G": "Mono Green",
    "WU": "Azorius", "UB": "Dimir", "BR": "Rakdos", "RG": "Gruul", "GW": "Selesnya",
    "WB": "Orzhov", "UR": "Izzet", "BG": "Golgari", "RW": "Boros", "UG": "Simic",
    "WUB": "Esper", "UBR": "Grixis", "BRG": "Jund", "RGW": "Naya", "WUG": "Bant",
    "WBG": "Abzan", "WUR": "Jeskai", "UBG": "Sultai", "WBR": "Mardu", "URG": "Temur",
    "WUBR": "Yore", "UBRG": "Glint", "WBRG": "Dune", "WURG": "Ink", "WUBG": "Witch",
    "WUBRG": "Five Color", "C": "Colorless",
}.items()}


def color_identity_chars(code) -> list:
    """Splits a color identity code ('GW') or list of letters (['G', 'W']) into its color letters
    in WUBRG order, then C. Unknown characters and duplicates are dropped."""
    if not code:
        return []
    text = "".join(str(c) for c in code) if isinstance(code, (list, tuple)) else str(code)
    return sorted({c for c in text.upper() if c in _ORDER}, key=_ORDER.index)


def color_identity_code(code) -> Optional[str]:
    """Normalized code ('GW' -> 'WG'), or None when there are no colors."""
    return "".join(color_identity_chars(code)) or None


def color_identity_name(code) -> str:
    """Guild/shard/wedge name for a code ('UG' -> 'Simic'), or '' when unknown or empty."""
    return _NAMES.get(frozenset(color_identity_chars(code)), "")
