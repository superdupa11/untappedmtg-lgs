"""Picks a color identity for a deck saved without one. The Archidekt sync fills empty ones this
way (routers/archidekt.py), and Dev_Tools/backfill_deck_color_identity.py applies the same rule
to decks from before it did.

A commander deck takes the union of its commanders' color identities. A deck with no commander
(Two Headed Giant Limited, Standard) takes a ColorIdentities name in its deck name ("Izzet
Spells" -> UR), else its land base: the colors its lands make. Lands that make any color (Crystal
Grotto, Command Tower) and fetches that make none (Evolving Wilds) say nothing about a deck's
colors, so they're skipped. Spell colors are never used, so a splash doesn't widen the base
(B/R lands with a few white cards stays BR).
"""
import re
from typing import Iterable

import API.handlers.sql_handler as sql
from API.handlers.colors import color_identity_code


async def color_identities() -> tuple[dict[str, int], dict[str, str]]:
    """ColorIdentities as (normalized code -> IdentityID, IdentityName -> normalized code)."""
    rows = await sql.select("SELECT IdentityID, IdentityCode, IdentityName FROM ColorIdentities",
                            headers=["id", "code", "name"])
    return ({color_identity_code(r["code"]): r["id"] for r in rows},
            {r["name"]: color_identity_code(r["code"]) for r in rows})


def identity_from_name(deck_name: str, codes_by_name: dict[str, str]) -> str | None:
    """The longest ColorIdentities name in the deck's name, as a whole word or phrase."""
    for name in sorted(codes_by_name, key=len, reverse=True):
        if re.search(rf"\b{re.escape(name)}\b", deck_name, re.IGNORECASE):
            return codes_by_name[name]
    return None


def identity_from_lands(land_mana: Iterable[Iterable[str]]) -> str | None:
    """`land_mana` holds the mana letters each of the deck's lands makes."""
    colors = set()
    for mana in land_mana:
        produced = {m for m in mana if m != "C"}
        if len(produced) < 5:
            colors |= produced
    return color_identity_code(sorted(colors))


def pick_color_identity(deck_name: str, commanders: list[Iterable[str]], land_mana: Iterable[Iterable[str]],
                        codes_by_name: dict[str, str]) -> tuple[str | None, str]:
    """(normalized code, where it came from). `commanders` holds each commander's color identity
    letters, empty for a deck with no commander. The code is None when nothing gives one."""
    if commanders:
        # Colorless commanders have an empty identity; the table files those under 'C'.
        return color_identity_code([c for identity in commanders for c in identity]) or "C", "commander"
    if code := identity_from_name(deck_name, codes_by_name):
        return code, "name"
    return identity_from_lands(land_mana), "lands"
