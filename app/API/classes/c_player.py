import uuid
import API.handlers.sql_handler as sql
import API.handlers.repo.players as players_repo
import API.handlers.repo.reports as reports
from pydantic import BaseModel, Field
from fastapi.exceptions import HTTPException
from typing import Optional, Dict, Literal


class PlayerApi(BaseModel):
    player_id: int
    position_id: int
    deck_id: int
    turn_order: int
    poison_counters: int
    life_total: int
    commander_damage_received: Optional[Dict[str, int]] = Field(
        default=None,
        examples=[{"player1": 0, "player2": 0, "player3": 0, "player4": 0}]
    )
    elimination_method_id: Optional[int] = None
    elimination_method_card_id: Optional[int] = None
    team: Optional[str] = None


class SubmitPlayer(BaseModel):
    playerName:str
    active:Optional[bool] = None
    favoriteCardName:Optional[str] = None
    favoriteCardScryfallId:Optional[str] = None
    favoriteColorIdentityId:Optional[int] = None
    realName:Optional[str] = None
    favoriteCardArtist:Optional[str] = None
    favoriteCardSetCode:Optional[str] = None
    favoriteCardFace:Optional[Literal['front', 'back']] = None


class PatchPlayer(BaseModel):
    playerName:Optional[str] = None
    active:Optional[bool] = None
    favoriteCardName:Optional[str] = None
    favoriteCardScryfallId:Optional[str] = None
    favoriteColorIdentityId:Optional[int] = None
    realName:Optional[str] = None
    favoriteCardArtFocusX:Optional[float] = None
    favoriteCardArtFocusY:Optional[float] = None
    favoriteCardArtist:Optional[str] = None
    favoriteCardSetCode:Optional[str] = None
    favoriteCardFace:Optional[Literal['front', 'back']] = None
    # The switch for optional emails (none today). Required ones, like sign-up codes, ignore it. No page
    # here sets it: Central's unsubscribe page does, through central_sync.py.
    optionalEmails:Optional[bool] = None


class PlayerStats(BaseModel):
    playerId:int


def compose_display_name(real_name: Optional[str], username: Optional[str], player_name: str) -> str:
    """The human-facing, searchable label: "RealName (Username)" for a player with a linked
    account, else the freeform PlayerName (no Username to pair it with)."""
    return f"{real_name} ({username})" if username else player_name


class Player():
    def __init__(self, player_name:str = '', real_name: str = None) -> None:
        self.player_name = player_name
        self.real_name = real_name
        # Set by create_player: the new row's PlayerUUID, which finds exactly that row afterwards.
        self.player_uuid: str | None = None

    def __dict__(self) -> dict:
        return {"player_name": self.player_name}

    def __str__(self) -> str:
        return f"PlayerName: {self.player_name}"

    async def create_player(self):
        self.player_uuid = str(uuid.uuid4())
        return await players_repo.insert_player(self.player_name, self.player_uuid, real_name=self.real_name or None)

    async def patch_player(self, player_id: int, update_dict: dict, updator_id: str = None):
        """updator_id: who made the change (c_auth.updator_id); None stamps 'MTG-PATCH-API'."""
        return await players_repo.patch_player(player_id, update_dict, updator_id)


    async def delete_player(self, player_id):
        try:
            rows = await sql.select("SELECT p.PlayerID FROM Players p WHERE p.PlayerID = ?",
                                    headers=['playerId'], params=(player_id,))
            if len(rows) == 0:
                raise HTTPException(404, f"DELETE /players/player_id - PlayerID={player_id} - Error=Player Not Found")
            if await players_repo.delete_player(player_id):
                return True
        except HTTPException as exc:
            raise exc
        except Exception as exc:
            raise HTTPException(400, f"DELETE /players/player_id - PlayerID={player_id} - Error={exc}")


    async def get_player_stats(self, player_id):
        response = {}
        decks_count = await sql.select("""
            SELECT d.OwnerID, d.Active, COUNT(d.DeckID) AS TotalCount
            FROM Decks d
            WHERE d.OwnerID = ?
            GROUP BY d.OwnerID, d.Active
            ORDER BY d.Active""", headers=['playerId','active','gamesCount'], params=(player_id,))
        active, inactive = 0, 0
        for d in decks_count:
            if d['active'] == 1:
                active = d['gamesCount']
            else:
                inactive = d['gamesCount']
        response['deckCount'] = {"active": active, "inactive": inactive}
        stat_headers = ['winCount', 'gamesPlayed', 'winRate', 'timePlayedMinutes']
        all_time = [dict(zip(stat_headers, r)) for r in await reports.player_stats(player_id)]
        response['allTime'] = all_time[0] if all_time else {'winCount': 0, 'gamesPlayed': 0, 'winRate': '0.00%', 'timePlayedMinutes': 0}
        response['allTime'] = {k:v for k, v in sorted(response['allTime'].items(), key=lambda item: item[0])}
        recent = [dict(zip(stat_headers, r)) for r in await reports.player_stats(player_id, previous_days=30)]
        response['recentGames'] = recent[0] if recent else {'winCount': 0, 'gamesPlayed': 0, 'winRate': '0.00%', 'timePlayedMinutes': 0}
        response['recentGames'] = {k:v for k, v in sorted(response['recentGames'].items(), key=lambda item: item[0])}
        most_played = await reports.player_most_played(player_id, page=1, page_size=1)
        if most_played:
            response['mostPlayedDeck'] = dict(zip(['deckId','deckName','gamesPlayed','gamesWon','winPercentage'], most_played[0]))
        else:
            response['mostPlayedDeck'] = {'deckId': 0, 'deckName': 0, 'gamesPlayed': 0, 'gamesWon': 0, 'winPercentage': '0.00%'}
        return response
