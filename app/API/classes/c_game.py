import hashlib
import hmac
import uuid
import API.handlers.sql_handler as sql
import API.handlers.repo.games as games_repo
from .c_auth import SECRET_KEY
from .c_player import PlayerApi
from fastapi import Header, HTTPException
from pydantic import BaseModel
from typing import Annotated, Optional


def seat_position(position_id: Optional[int]) -> Optional[int]:
    """A seat's place on the tablet's layout (1 to n), or None when the tablet sent none. 0 is a
    seat the layout never placed, so it can't tell seats apart either."""
    return position_id if position_id is not None and position_id > 0 else None


# What correction_key gave the device, sent back with each correction.
CorrectionKey = Annotated[Optional[str], Header(alias="X-Correction-Key")]


def correction_key(game_id: int) -> str:
    """Proves a request comes from the device that recorded this game. Only that device is told it, in
    the reply that made the game, and it forgets it when its next game starts."""
    return hmac.new(SECRET_KEY.encode(), f"correct-game:{game_id}".encode(), hashlib.sha256).hexdigest()


def is_from_recorder(game_id: int, key: Optional[str]) -> bool:
    """Whether [key] is the game's correction_key."""
    return bool(key) and hmac.compare_digest(key.encode(), correction_key(game_id).encode())


async def refuse_if_finished(game_id: int, user, key: Optional[str] = None):
    """A 403 once the game has a result, unless the user's role edits games or [key] is the game's
    correction_key: the tablet can put a game right after submitting it, whoever is signed in there.
    While it's being played, any signed-in account may change it."""
    if is_from_recorder(game_id, key):
        return
    if not user.can("games", "edit") and await games_repo.is_finished(game_id):
        raise HTTPException(403, "This game is finished. Only staff can change it now.")


async def claim_game_seat(game_id: int, position_id: int, player_id: int, deck_id: int,
                          turn_order: Optional[int] = None, team: Optional[str] = None) -> Optional[int]:
    """Puts player_id and deck_id in the seat at position_id and returns that seat's GameDetails ID,
    or None if the database call failed. The seat's row is updated if it has one and added if not,
    in one locked step: a request sent twice still leaves one row for the seat, and two seats on the
    same deck each keep their own row."""
    return await games_repo.claim_game_seat(game_id, position_id, player_id, deck_id, turn_order, team)


class Game():
    def __init__(self, players:list = [], winning_deck_id: int = None, game_format_id: int = 0, game_time: str = None, game_uuid: str = None):
        self.game_id:int = None
        self.game_uuid: str = game_uuid
        self.game_format:int = game_format_id
        self.players: list[PlayerApi] = players
        self.winning_deck_id = winning_deck_id
        self.game_time = game_time
        self.game_details: list[dict] = []

    async def data_validation_checks(self):
        try:
            if not self.players:
                return

            deck_id_list = [player.deck_id for player in self.players]
            player_id_list = [player.player_id for player in self.players]

            ids_to_validate = list(set(deck_id_list))
            if self.winning_deck_id is not None:
                ids_to_validate.append(self.winning_deck_id)
            deck_ids = sorted(set(ids_to_validate))
            player_ids = sorted(set(player_id_list))

            decks_query = await sql.select(f"SELECT DeckID FROM Decks WHERE DeckID IN ({','.join('?' for _ in deck_ids)})",
                                           headers=['deckId'], params=tuple(deck_ids))
            valid_deck_ids = {row['deckId'] for row in decks_query}

            if self.winning_deck_id is not None and self.winning_deck_id not in valid_deck_ids:
                raise ValueError(f"Invalid winning_deck_id | winning_deck_id={self.winning_deck_id}")

            players_query = await sql.select(f"SELECT PlayerID FROM Players WHERE PlayerID IN ({','.join('?' for _ in player_ids)})",
                                             headers=['playerId'], params=tuple(player_ids))
            valid_player_ids = {row['playerId'] for row in players_query}

            for player in self.players:
                if player.player_id not in valid_player_ids:
                    raise ValueError(f"Invalid player_id submitted | player_id={player.player_id}")
                if player.deck_id not in valid_deck_ids:
                    raise ValueError(f"Invalid deck_id submitted | deck_id={player.deck_id}")

            if len(deck_id_list) != len(set(deck_id_list)):
                raise ValueError(f"Duplicate deck_ids not allowed | deck_ids={deck_id_list}")

            if self.winning_deck_id is not None and self.winning_deck_id not in deck_id_list:
                raise ValueError(f"Invalid winning_deck_id not in submitted deck list | winning_deck_id={self.winning_deck_id} | deck_ids={deck_id_list}")
        except Exception as exc:
            raise Exception(exc)

    async def create_game(self):
        try:
            game_uuid = self.game_uuid or str(uuid.uuid4())
            game_id = await games_repo.insert_game(self.game_format, game_uuid, self.winning_deck_id, self.game_time)
            if game_id is None:
                raise SystemError("Unable to create game")
            self.game_id = game_id
            return True
        except Exception as exc:
            raise Exception(exc)

    async def create_game_details(self):
        self.game_details = []
        for player in self.players:
            detail_id = await games_repo.insert_game_details(
                self.game_id, player.deck_id, player.player_id, player.turn_order, player.poison_counters,
                player.life_total, player.elimination_method_id, player.elimination_method_card_id, player.team,
                seat_position(player.position_id))
            if detail_id is None:
                raise Exception(f"Failed to insert GameDetails for PlayerID={player.player_id}, DeckID={player.deck_id}, GameID={self.game_id}")
        rows = await sql.select(
            "SELECT ID, PlayerID, TurnOrder, PositionID FROM GameDetails WHERE GameID = ? ORDER BY ID",
            headers=['gameDetailId', 'playerId', 'turnOrder', 'positionId'], params=(self.game_id,)
        )
        self.game_details = rows

    async def create_game_damage_stats(self):
        if not any(p.commander_damage_received for p in self.players):
            return
        for player in self.players:
            for player_damaged in self.players:
                player_damaged:PlayerApi
                if player_damaged.position_id == player.position_id:
                    continue
                if player_damaged.commander_damage_received is None:
                    continue
                damage = player_damaged.commander_damage_received.get(f'player{player.position_id}', 0)
                await games_repo.insert_game_damage_stats(self.game_id, player_damaged.deck_id, player.deck_id,
                                                          commander_damage=damage)

    async def patch_game(self, game_id: int, update_dict: dict):
        completed = bool(update_dict.get('gameCompleted'))
        changes = {k: v for k, v in update_dict.items() if k != 'gameCompleted' and (completed or k != 'completedAt')}
        return await games_repo.patch_game(game_id, changes, completed=completed)



class GameDetails(BaseModel):
    playerId:Optional[int] = None
    deckId:Optional[int] = None
    turnOrder:Optional[int] = None
    poisonCounters:Optional[int] = None
    lifeTotal:Optional[int] = None
    eliminationMethodId:Optional[int] = None
    eliminationMethodCardId:Optional[int] = None
    team:Optional[str] = None

    async def patch_game_details(self, game_detail_id: int):
        """Fields that are left out or null keep their value, except how the seat was eliminated: a
        null sent for that clears it, for a player who turns out not to have been."""
        fields = {k: v for k, v in self.__dict__.items() if v is not None}
        clear = [k for k in ('eliminationMethodId', 'eliminationMethodCardId')
                 if k in self.model_fields_set and getattr(self, k) is None]
        return await games_repo.patch_game_details(game_detail_id, fields, clear)
