import API.handlers.repo.games as games_repo
from pydantic import BaseModel, Field, field_validator
from typing import Optional


class PlayerStateSnapshot(BaseModel):
    deck_id: int
    life_total: int
    poison_counters: int = 0
    is_eliminated: Optional[bool] = None


class DamageEventSnapshot(BaseModel):
    source_deck_id: int
    target_deck_id: int
    damage_type_id: int
    cumulative_damage: int


class RecordedTurn(BaseModel):
    deck_id: int
    turn_number: int
    game_turn_time: Optional[str] = None
    player_states: list[PlayerStateSnapshot]
    damage_events: Optional[list[DamageEventSnapshot]] = None

    @field_validator('game_turn_time')
    @classmethod
    def normalize_turn_time(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if len(v.split(':')) == 2:
            return f"00:{v}"
        return v


class PostGameTurn(RecordedTurn):
    game_id: int

    async def create_turn(self):
        try:
            turn_id = await games_repo.insert_game_turn(self.game_id, self.deck_id, self.turn_number, self.game_turn_time)
            if turn_id is None:
                raise SystemError("Unable to create GameTurn")
            return turn_id
        except Exception as exc:
            raise Exception(exc)

    async def create_player_states(self, turn_id: int):
        for state in self.player_states:
            await games_repo.insert_turn_player_state(turn_id, state.deck_id, state.life_total, state.poison_counters,
                                                      state.is_eliminated)

    async def create_damage_events(self, turn_id: int):
        if not self.damage_events:
            return
        for de in self.damage_events:
            await games_repo.insert_turn_damage(turn_id, de.source_deck_id, de.target_deck_id, de.cumulative_damage,
                                                de.damage_type_id)


class GameTurnLog(BaseModel):
    """Every turn of a game."""
    turns: list[RecordedTurn] = Field(min_length=1)

    def deck_ids(self) -> set[int]:
        return {deck for t in self.turns for deck in (
            t.deck_id, *(s.deck_id for s in t.player_states),
            *(d for e in t.damage_events or [] for d in (e.source_deck_id, e.target_deck_id)))}

    async def replace(self, game_id: int) -> bool:
        return await games_repo.replace_game_turns(game_id, self.turns)


class GameTurn(BaseModel):
    game_player_turn_id: Optional[int] = None
    game_id: Optional[int] = None
    deck_id: Optional[int] = None
    turn_number: Optional[int] = None

    async def delete_turn(self):
        return await games_repo.delete_game_turn(self.game_player_turn_id)
