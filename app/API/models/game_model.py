from datetime import datetime
from typing import Optional, List
from pydantic import BaseModel
from API.classes.c_player import PlayerApi
from API.classes.c_game_turn import PlayerStateSnapshot, DamageEventSnapshot


class GameCreate(BaseModel):
    players: List[PlayerApi] = []
    game_format_id: int
    winning_deck_id: Optional[int] = None
    game_time: Optional[int] = None


class GamePatch(BaseModel):
    gameNotes: Optional[str] = None
    gameTime: Optional[str] = None
    gameFormatID: Optional[int] = None
    winningDeckId: Optional[int] = None
    gameCompleted: Optional[bool] = None
    # When the game ended, with gameCompleted: a tablet that lost the server sends the result later.
    completedAt: Optional[datetime] = None


class GamePlayerAdd(BaseModel):
    player_id: int
    deck_id: int
    turn_order: Optional[int] = None
    team: Optional[str] = None
    # The seat's place on the tablet's layout (1 to n). With it, only that seat's own row is reused.
    position_id: Optional[int] = None

class GameImportTurn(BaseModel):
    deck_id: int
    turn_number: int
    game_turn_time: Optional[str] = None
    player_states: List[PlayerStateSnapshot] = []
    damage_events: Optional[List[DamageEventSnapshot]] = None


class GameImport(BaseModel):
    """A game played offline on a device, uploaded in one request once connectivity returns.
    game_uuid is generated on the device and doubles as the idempotency key."""
    game_uuid: str
    game_format_id: int
    played_at: datetime
    game_time: Optional[str] = None
    winning_deck_id: Optional[int] = None
    players: List[PlayerApi]
    turns: List[GameImportTurn] = []
