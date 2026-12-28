import asyncio
import json
import re
from fastapi import APIRouter, BackgroundTasks, Depends
from API.handlers.logs import Logging
from pydantic import BaseModel
from typing import Optional
from API.classes.c_deck import Deck
from API.classes.c_player import compose_display_name
from API.routers.scryfall import get_cached_image
import API.handlers.sql_handler as sql
import API.handlers.repo.reports as reports
from API.handlers.repo.common import percent
from fastapi.exceptions import HTTPException
from API.classes.c_auth import get_current_active_user, require_access, UserDB, updator_id


class SubmitDeck(BaseModel):
    name: str
    description: Optional[str] = ''
    game_format_id: int
    archidekt_id: Optional[int] = 1
    owner_id: int


class MergeDeck(BaseModel):
    sourceDeckId: int
    targetDeckId: int


class PatchDeck(BaseModel):
    name:Optional[str] = None
    description:Optional[str] = None
    gameFormatId:Optional[int] = None
    archidektId:Optional[str] = None
    ownerId:Optional[str] = None
    cost:Optional[float] = None
    active:Optional[bool] = None
    colorIdentityId:Optional[int] = None
    manaCost:Optional[str] = None
    cmc:Optional[float] = None  # half mana exists, and the forms step by 0.5


logger = Logging()
router = APIRouter(prefix="/api/decks", tags=['Decks'], dependencies=[Depends(get_current_active_user)])
public_router = APIRouter(prefix="/api/decks", tags=['Decks'])

# Scryfall image CDN URLs (https://cards.scryfall.io/{size}/front/{c1}/{c2}/{uuid}.{ext}) embed the
# print's stable Scryfall ID in the path — that ID outlives URL/CDN format changes, unlike the raw URL.
SCRYFALL_IMAGE_URL_PATTERN = re.compile(
    r"^https://cards\.scryfall\.io/.+/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\.\w+",
    re.IGNORECASE,
)


def parse_scryfall_id(image_url: str) -> Optional[str]:
    match = SCRYFALL_IMAGE_URL_PATTERN.match(image_url)
    return match.group(1).lower() if match else None


def commander_art_url(scryfall_id: Optional[str], image_url: Optional[str] = None) -> Optional[str]:
    """The commander art every page shows: Scryfall's own art_crop of the deck's chosen print,
    through the local image cache (get_cached_image() in routers/scryfall.py). The URL names the
    print, so choosing a different one changes it and the new art shows at once - the per-deck
    deckid_N.png files this replaced kept one URL, and browsers kept showing the old image.
    `image_url` only picks the face: reversible cards (e.g. Secret Lair double-sided reprints)
    carry a different illustration on each face of the same print, and the saved URL points at
    whichever face was chosen. None when the deck has no commander print."""
    if not scryfall_id:
        return None
    return f"/api/scryfall-cache/image/{scryfall_id}?size=art_crop&face={commander_art_face(image_url)}"


def commander_art_face(image_url: Optional[str]) -> str:
    """Which face of the commander print the saved art URL points at (see commander_art_url())."""
    return "back" if image_url and "/back/" in image_url else "front"


# Sizing Info: https://draftsim.com/mtg-card-size/#:~:text=The%20top%20colored%20border%20is,text%20box%20is%209.5mm.
def commander_crop_box(width: int, height: int, planeswalker: bool = False) -> tuple:
    """Crop box for the art region of a full card image, cutting off the border and text box.
    Only Dev_Tools/backfill_commander_scryfall_ids.py uses it now, re-cropping candidate prints
    to match them against the legacy per-deck images - pages show Scryfall's art_crop instead."""
    if planeswalker:
        left = (width * (0.143 * 0.5)) + 25
        right = width - left - 5
        upper = (height * (0.2 * 0.5))
        lower = ((height - upper) * 0.625) - 80
    else:
        left = (width * (0.143 * 0.5)) + 20
        right = width - left
        upper = (height * (0.2 * 0.5)) + 25
        lower = ((height - upper) * 0.625) - 20
    return (left, upper, right, lower)


@router.get("")
async def get_decks(active:bool = False, owner_id:int = 0, game_format_id:int=0):
    logger.info("/decks")
    parameters = []
    # commanderArtist is for Upkeep, which credits it on the art from /decks/{deck_id}/commander-image.
    query = """
        SELECT d.DeckID, d.Name, d.Description, d.GameFormatID, RTRIM(gf.GameFormatCode), d.OwnerId, p.PlayerName,
               ci.IdentityCode, d.ManaCost, d.Cost, d.ArchidektID, d.Active, d.ColorIdentityID, d.CMC,
               d.LegalityStatus, d.IllegalCardsJson,
               COALESCE(wins.WinCount, 0) AS WinCount,
               COALESCE(games.GamesCount, 0) AS GamesCount,
               NULL AS WinRate,
               p.RealName, u.Username,
               d.CommanderArtist
        FROM Decks d
        JOIN Players p ON p.PlayerID = d.OwnerID
        JOIN GameFormats gf ON gf.GameFormatID = d.GameFormatID
        LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID
        LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
        LEFT JOIN (
            SELECT gw.DeckID, COUNT(gw.GameID) AS WinCount
            FROM GameWinners gw
            GROUP BY gw.DeckID
        ) wins ON wins.DeckID = d.DeckID
        LEFT JOIN (
            SELECT DeckID, COUNT(GameID) AS GamesCount
            FROM GameDetails
            GROUP BY DeckID
        ) games ON games.DeckID = d.DeckID
        """
    filters, params = [], []
    if active:
        filters.append("d.Active = 1")
    if owner_id != 0:
        filters.append("d.OwnerId = ?")
        params.append(owner_id)
    if game_format_id != 0:
        filters.append("gf.GameFormatID = ?")
        params.append(game_format_id)
    if filters:
        query += "WHERE " + "\nAND ".join(filters) + "\n"
    query += 'ORDER BY d.Name, p.PlayerName, d.DeckID'
    decks:list[dict] = await sql.select(query, headers=['deckId','name','description','gameFormatId','gameFormatCode','ownerId','ownerName','colorIdentity','manaCost','cost','archidektId','active','colorIdentityId','cmc','legalityStatus','illegalCardsJson','winCount','gamesCount','winRate','ownerRealName','ownerUsername','commanderArtist'],
                                        params=tuple(params))
    for deck in decks:
        deck['winRate'] = percent(deck['winCount'], deck['gamesCount']) if deck['gamesCount'] > 0 else None
        if not deck.get('colorIdentity') is None:
            deck['colorIdentity'] = list(deck.get('colorIdentity'))
        deck['illegalCards'] = json.loads(deck['illegalCardsJson']) if deck.get('illegalCardsJson') else []
        del deck['illegalCardsJson']
        deck['ownerDisplayName'] = compose_display_name(deck['ownerRealName'], deck['ownerUsername'], deck['ownerName'])
    return decks


async def get_color_identities():
    return await sql.select(
        "SELECT IdentityID, IdentityName, IdentityCode, ColorCount FROM ColorIdentities ORDER BY ColorCount, IdentityCode",
        headers=['identityId', 'identityName', 'identityCode', 'colorCount']
    )


@router.get("/leaderboard-stats")
async def get_decks_leaderboard():
    logger.info("/decks/leaderboard-stats")
    (cd_dealt, cd_received, games_played, most_wins, win_rate, end_life_total) = await asyncio.gather(
        reports.deck_commander_damage(dealt=True), reports.deck_commander_damage(dealt=False),
        reports.deck_games_played(), reports.deck_most_wins(), reports.deck_win_rate(), reports.deck_ending_life_total(),
    )
    def named(rows, headers):
        return [dict(zip(headers, r)) for r in rows]
    cd_dealt = named(cd_dealt, ['deckId', 'name', 'damageDealt'])
    cd_received = named(cd_received, ['deckId', 'name', 'damageReceived'])
    games_played = named(games_played, ['deckId', 'name', 'gamesCount'])
    most_wins = named(most_wins, ['deckId', 'name', 'winCount'])
    win_rate = named(win_rate, ['deckId', 'name', 'winCount', 'gamesCount', 'winRate'])
    end_life_total = named(end_life_total, ['deckId', 'name', 'highestLifeTotal'])
    return {"commanderDamageDealt": cd_dealt, "commanderDamageReceived": cd_received, "gamesPlayed": games_played, "mostWins": most_wins, "winRate": win_rate, "endLifeTotal": end_life_total}


@router.get("/color-map")
async def get_deck_color_map():
    logger.info("/decks/color-map")
    rows = await sql.select(
        """SELECT d.DeckID, ci.IdentityCode
           FROM Decks d
           LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID
           ORDER BY d.DeckID""",
        headers=['deckId', 'colorIdentity']
    )
    for row in rows:
        if row.get('colorIdentity') is not None:
            row['colorIdentity'] = list(row['colorIdentity'])
        else:
            row['colorIdentity'] = []
    return rows


@router.get("/commander2-map")
async def get_deck_commander2_map():
    """Isolated lookup for which decks have a second (Partner) commander, kept out of the
    main get_decks() list query -- that one is called from a large number of Web routes, some
    of which may run against a DB that hasn't had this migration applied yet, and a bad column
    reference there would take down every page that lists decks. Callers merge this in by
    deckId only where they actually render commander art (deck list/leaderboard/player tiles)."""
    logger.info("/decks/commander2-map")
    rows = await sql.select(
        """SELECT d.DeckID, d.Commander2Name
           FROM Decks d
           WHERE d.Commander2ImageURL IS NOT NULL
           ORDER BY d.DeckID""",
        headers=['deckId', 'commander2Name']
    )
    return {row['deckId']: {'commander2Name': row['commander2Name'], 'hasCommander2': True} for row in rows}


@router.get("/commander-art-map")
async def get_deck_commander_art_map():
    """Isolated lookup for commander art (commanderArtUrl/commander2ArtUrl, see
    commander_art_url()) and its credit (artist/set code) across all decks, kept out of the main
    get_decks() list query for the same reason as get_deck_commander2_map above -- see its
    docstring. Callers merge this in by deckId wherever they render commander art."""
    logger.info("/decks/commander-art-map")
    rows = await sql.select(
        """SELECT d.DeckID, d.CommanderArtist, d.CommanderSetCode, d.Commander2Artist, d.Commander2SetCode,
                  d.CommanderImageScryfallID, d.CommanderImageURL, d.Commander2ImageScryfallID, d.Commander2ImageURL
           FROM Decks d
           WHERE d.CommanderImageURL IS NOT NULL
           ORDER BY d.DeckID""",
        headers=['deckId', 'commanderArtist', 'commanderSetCode', 'commander2Artist', 'commander2SetCode',
                 'commanderImageScryfallId', 'commanderImageUrl', 'commander2ImageScryfallId', 'commander2ImageUrl']
    )
    return {row['deckId']: {
        'commanderArtist': row['commanderArtist'],
        'commanderSetCode': row['commanderSetCode'],
        'commander2Artist': row['commander2Artist'],
        'commander2SetCode': row['commander2SetCode'],
        'commanderArtUrl': commander_art_url(row['commanderImageScryfallId'], row['commanderImageUrl']),
        'commander2ArtUrl': commander_art_url(row['commander2ImageScryfallId'], row['commander2ImageUrl']),
    } for row in rows}


@router.get("/{deck_id}")
async def get_deck(deck_id: int):
    logger.info(f"/decks/{deck_id}")
    deck = await sql.select("""
        SELECT d.DeckID, d.Name, d.Description, d.GameFormatID, RTRIM(gf.GameFormatCode), gf.GameFormatName,
               d.OwnerId, p.PlayerName, d.Cost, d.ArchidektID, d.Active,
               ci.IdentityCode, d.ColorIdentityID, d.CommanderArtist, d.CommanderSetCode,
               d.Commander2Name, d.Commander2Artist, d.Commander2SetCode, d.Commander2ImageURL,
               p.RealName, u.Username,
               d.CommanderImageURL, d.CommanderImageScryfallID, d.Commander2ImageScryfallID
        FROM Decks d
        JOIN Players p ON p.PlayerID = d.OwnerID
        JOIN GameFormats gf ON gf.GameFormatID = d.GameFormatID
        LEFT JOIN ColorIdentities ci ON ci.IdentityID = d.ColorIdentityID
        LEFT JOIN APIUsers u ON u.PlayerID = p.PlayerID
        WHERE d.DeckID = ?"""
        , headers=['deckId','name','description','gameFormatId','gameFormatCode','gameFormatName',
                   'ownerId','ownerName','cost','archidektId','active','colorIdentity','colorIdentityId',
                   'commanderArtist','commanderSetCode',
                   'commander2Name','commander2Artist','commander2SetCode','commander2ImageUrl',
                   'ownerRealName','ownerUsername',
                   'commanderImageUrl','commanderImageScryfallId','commander2ImageScryfallId'], params=(deck_id,))
    if not deck:
        raise HTTPException(404, f'/decks/deck_id - DeckID={deck_id} Not Found')
    result = deck[0]
    if result.get('colorIdentity') is not None:
        result['colorIdentity'] = list(result['colorIdentity'])
    result['ownerDisplayName'] = compose_display_name(result['ownerRealName'], result['ownerUsername'], result['ownerName'])
    result['commanderArtUrl'] = commander_art_url(result['commanderImageScryfallId'], result['commanderImageUrl'])
    result['commander2ArtUrl'] = commander_art_url(result['commander2ImageScryfallId'], result['commander2ImageUrl'])
    return result


@router.post("")
async def create_deck_record(deck: SubmitDeck, background_tasks: BackgroundTasks, current_user: UserDB = Depends(get_current_active_user)):
    if not current_user.can("decks", "edit") and current_user.player_id != deck.owner_id:
        raise HTTPException(status_code=403, detail="You can only create decks for your own player record")
    logger.info("/decks/create")
    deck:Deck = Deck(name=deck.name, description=deck.description, game_format_id=deck.game_format_id, archidekt_id=deck.archidekt_id, owner_id=deck.owner_id, active=1)
    logger.info(f"/decks/create | {str(deck)}")
    if await deck.create_deck(creator_id=updator_id(current_user)):
        from API.handlers.background_tasks import send_ntfy_notification
        background_tasks.add_task(send_ntfy_notification, f"Deck={deck.name} successfully created!")
        return {"deckId": deck.deck_id, "results": f"Name={deck.name} - created successfully"}


@router.delete("/{deck_id}")
async def delete_deck_record(deck_id: int, _: UserDB = Depends(require_access("decks", "edit"))):
    deck = Deck()
    logger.info(f"/decks/delete | DeckID: {deck_id}")
    if await deck.delete_deck(deck_id):
        return {"results": f"DeckID={deck_id} - deleted successfully"}


@router.post("/merge")
async def merge_deck_record(merge: MergeDeck, background_tasks: BackgroundTasks, user: UserDB = Depends(require_access("decks", "edit"))):
    logger.info(f"/decks/merge | SourceDeckID={merge.sourceDeckId} -> TargetDeckID={merge.targetDeckId}")
    if merge.sourceDeckId == merge.targetDeckId:
        raise HTTPException(status_code=400, detail="sourceDeckId and targetDeckId must be different")
    deck_check = await sql.select(
        "SELECT DeckID FROM Decks WHERE DeckID IN (?, ?)",
        headers=['deckId'], params=(merge.sourceDeckId, merge.targetDeckId))
    found_ids = {row['deckId'] for row in deck_check}
    if merge.sourceDeckId not in found_ids:
        raise HTTPException(status_code=404, detail=f"DeckID={merge.sourceDeckId} Not Found")
    if merge.targetDeckId not in found_ids:
        raise HTTPException(status_code=404, detail=f"DeckID={merge.targetDeckId} Not Found")
    deck = Deck()
    if await deck.merge_deck(merge.sourceDeckId, merge.targetDeckId, updator_id(user)):
        from API.handlers.background_tasks import send_ntfy_notification
        background_tasks.add_task(send_ntfy_notification, f"DeckID={merge.sourceDeckId} merged into DeckID={merge.targetDeckId}")
        return {"results": f"DeckID={merge.sourceDeckId} merged into DeckID={merge.targetDeckId} successfully"}
    raise HTTPException(status_code=500, detail=f"Failed to merge DeckID={merge.sourceDeckId} into DeckID={merge.targetDeckId}")


@router.get("/{deck_id}/stats")
async def get_deck_stats(deck_id: int):
    logger.info(f"/decks/stats | DeckID: {deck_id}")
    deck = Deck()
    stats = await deck.get_deck_stats(deck_id)
    return {"results": f"DeckID={deck_id} Stats", "stats": stats}


@router.get("/{deck_id}/players/deck-matchups")
async def get_most_played(deck_id:int, page:int=1, page_size:int=5):
    logger.info(f"/decks/{deck_id}/players/deck-matchups")
    rows = await reports.deck_matchups(deck_id, page, page_size)
    return [dict(zip(['deckId','name','totalCount','gamesWon','winPercentage'], r)) for r in rows]


# A day, not the image cache's year: this address stays the same when a deck's print changes, so
# a client that keeps the image (the Upkeep app keeps it until this runs out) checks back daily.
_DECK_ART_CACHE_CONTROL = "max-age=86400"


@public_router.get("/{deck_id}/commander-image")
async def get_commander_image(deck_id: int):
    """The deck's primary commander art at a fixed per-deck address. The Upkeep tablet app loads
    every deck's art from here; pages use commander_art_url() instead. Serves the same art_crop
    from the Scryfall image cache (get_cached_image()). This route used to serve the
    deckid_N.png files, and removing it with them left new decks without art on the tablet.

    No sign-in: a phone that joined a shared game has no account (Tududi 515)."""
    rows = await sql.select(
        "SELECT d.CommanderImageScryfallID, d.CommanderImageURL FROM Decks d WHERE d.DeckID = ?",
        headers=['scryfallId', 'imageUrl'], params=(deck_id,))
    if not rows or not rows[0]['scryfallId']:
        raise HTTPException(404, f"No commander art for DeckID={deck_id}")
    response = await get_cached_image(rows[0]['scryfallId'], face=commander_art_face(rows[0]['imageUrl']),
                                      size="art_crop", name=None)
    response.headers["Cache-Control"] = _DECK_ART_CACHE_CONTROL
    return response


@router.post("/{deck_id}/commander-image")
async def fetch_commander_image(deck_id: int, image_url: str, artist: Optional[str] = None,
                                 set_code: Optional[str] = None, slot: int = 1, name: Optional[str] = None,
                                 current_user: UserDB = Depends(get_current_active_user)):
    """slot=1 (default) is the deck's primary commander. slot=2 is an optional
    Partner/Partner-with commander, stored in the Commander2* columns instead. `name` is only
    meaningful for slot=2 (the primary's name is the deck's own Name field, set separately)."""
    if slot not in (1, 2):
        raise HTTPException(400, "slot must be 1 or 2")
    logger.info(f"/decks/fetch_commander_image - DeckID={deck_id} | Slot={slot} | URL={image_url}")
    deck_row = await sql.select("SELECT d.OwnerID FROM Decks d WHERE d.DeckID = ?", headers=['ownerId'], params=(deck_id,))
    if not deck_row:
        raise HTTPException(404, f"DeckID={deck_id} Not Found")
    if not current_user.can("decks", "edit") and current_user.player_id != deck_row[0]['ownerId']:
        raise HTTPException(status_code=403, detail="You can only update images for your own decks")
    if not await save_commander_image(deck_id, image_url, artist, set_code, slot, name, updator_id(current_user)):
        raise HTTPException(422, "Commander art must be a Scryfall card image")
    return {"results": "Commander art saved"}


async def save_commander_image(deck_id: int, image_url: str, artist: Optional[str] = None,
                               set_code: Optional[str] = None, slot: int = 1, name: Optional[str] = None,
                               updator: Optional[str] = None) -> bool:
    """Records a commander's Scryfall print as the deck's art. Nothing is downloaded or saved per
    deck: pages show that print's art_crop from the Scryfall image cache (commander_art_url()).
    Only a Scryfall CDN URL is accepted, so a deck's art is always a real Magic card, never an
    arbitrary image. Shared by the endpoint above and by importing a Central deck draft
    (API.handlers.draft_import)."""
    scryfall_id = parse_scryfall_id(image_url or "")
    if not scryfall_id:
        logger.error(f"save_commander_image: rejected non-Scryfall image URL for DeckID={deck_id}: {image_url!r}")
        return False

    prefix = "commander" if slot == 1 else "commander2"
    update_dict = {f"{prefix}ImageURL": image_url, f"{prefix}ImageScryfallID": scryfall_id}
    if artist:
        update_dict[f"{prefix}Artist"] = artist
    if set_code:
        update_dict[f"{prefix}SetCode"] = set_code
    if slot == 2 and name:
        update_dict["commander2Name"] = name
    return await Deck(deck_id).patch_deck(deck_id, update_dict, updator)


@router.delete("/{deck_id}/commander-image")
async def clear_commander_image(deck_id: int, slot: int = 2, current_user: UserDB = Depends(get_current_active_user)):
    """Clears a commander slot -- in practice only ever used for slot=2, to undo a Partner
    pairing (there's no UI path to clear slot=1, since every deck must have a primary commander).
    Slot=1 is still accepted for completeness/symmetry with POST."""
    if slot not in (1, 2):
        raise HTTPException(400, "slot must be 1 or 2")
    deck_row = await sql.select("SELECT d.OwnerID FROM Decks d WHERE d.DeckID = ?", headers=['ownerId'], params=(deck_id,))
    if not deck_row:
        raise HTTPException(404, f"DeckID={deck_id} Not Found")
    if not current_user.can("decks", "edit") and current_user.player_id != deck_row[0]['ownerId']:
        raise HTTPException(status_code=403, detail="You can only update images for your own decks")
    await Deck(deck_id).clear_commander_slot(deck_id, slot, updator_id(current_user))
    return {"results": f"DeckID={deck_id} slot={slot} commander image cleared"}


@router.patch("/{deck_id}")
async def patch_deck_record(deck_id: int, patchDeck: PatchDeck, current_user: UserDB = Depends(get_current_active_user)):
    logger.info(f"/decks/patch | {patchDeck.__dict__}")
    deck_query = await sql.select("""
        SELECT d.DeckID, d.Name, d.Description, d.GameFormatID, d.OwnerID, d.Cost, d.ArchidektID, d.Active, d.ColorIdentityID, d.ManaCost, d.CMC
        FROM Decks d
        WHERE d.DeckID = ?""",
        headers=['deckId', 'name', 'description', 'gameFormatId', 'ownerId', 'cost', 'archidektId', 'active', 'colorIdentityId', 'manaCost', 'cmc'],
        params=(deck_id,))
    if len(deck_query) == 0:
        raise HTTPException(404, f"DeckID={deck_id} Not Found", headers=None)
    if not current_user.can("decks", "edit") and current_user.player_id != deck_query[0]['ownerId']:
        raise HTTPException(status_code=403, detail="You can only edit your own decks")
    deck = Deck(deck_id)
    update_dict = {k: v for k, v in patchDeck.model_dump().items() if v is not None}
    if not await deck.patch_deck(deck_id, update_dict, updator_id(current_user)):
        raise HTTPException(500, f"DeckID={deck_id} update failed")
    return {"results": f"DeckID={deck_id} updated successfully", "reference": deck_query, "updates": update_dict}
