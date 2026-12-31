from fastapi import APIRouter, Depends
from fastapi.exceptions import HTTPException
from API.handlers.logs import Logging
import API.handlers.sql_handler as sql
from API.classes.c_game_turn import GameTurn, PatchGameTurn, PostGameTurn
from API.classes.c_auth import UserDB, get_current_active_user
from API.classes.c_game import CorrectionKey, refuse_if_finished


logger = Logging()
router = APIRouter(prefix="/api/gameTurns", tags=['Game Turns'], dependencies=[Depends(get_current_active_user)])


@router.get("/game/{game_id}")
async def game_turns_by_game(game_id: int):
    logger.info(f"/gameTurns/game/{game_id}")
    game_check = await sql.select(
        "SELECT g.GameID FROM Games g WHERE g.GameID = ?",
        headers=['gameId'], params=(game_id,))
    if len(game_check) == 0:
        raise HTTPException(status_code=404, detail=f"GameID={game_id} not found!")

    turns: list[dict] = await sql.select(
        """
        SELECT gt.GamePlayerTurnID, gt.GameID, gt.DeckID, d.Name, gt.TurnNumber, gt.GameTurnTime
        FROM GameTurns gt
        JOIN Decks d ON d.DeckID = gt.DeckID
        WHERE gt.GameID = ?
        ORDER BY gt.TurnNumber, gt.GamePlayerTurnID
        """,
        headers=['turnId','gameId','deckId','deckName','turnNumber','gameTurnTime'], params=(game_id,))

    if len(turns) == 0:
        return {"gameId": game_id, "turns": []}

    turn_ids = tuple(t['turnId'] for t in turns)
    in_turns = ','.join('?' for _ in turn_ids)

    player_states: list[dict] = await sql.select(
        f"""
        SELECT gtps.GamePlayerTurnID, gtps.DeckID, d.Name, gtps.LifeTotal, gtps.PoisonCounters, gtps.IsEliminated
        FROM GameTurnPlayerStates gtps
        JOIN Decks d ON d.DeckID = gtps.DeckID
        WHERE gtps.GamePlayerTurnID IN ({in_turns})
        ORDER BY gtps.GamePlayerTurnID, d.Name, gtps.GameTurnPlayerStateID
        """,
        headers=['turnId', 'deckId', 'deckName', 'lifeTotal', 'poisonCounters', 'isEliminated'], params=turn_ids)

    damage_events: list[dict] = await sql.select(
        f"""
        SELECT gtd.GamePlayerTurnID, gtd.SourceDeckID, src.Name, gtd.TargetDeckID, tgt.Name, gtd.CumulativeDamage, gtd.DamageTypeID, dt.TypeName
        FROM GameTurnDamage gtd
        JOIN Decks src ON src.DeckID = gtd.SourceDeckID
        JOIN Decks tgt ON tgt.DeckID = gtd.TargetDeckID
        JOIN DamageTypes dt ON dt.DamageTypeID = gtd.DamageTypeID
        WHERE gtd.GamePlayerTurnID IN ({in_turns})
        ORDER BY gtd.GameTurnDamageID
        """,
        headers=['turnId', 'sourceDeckId', 'sourceDeckName', 'targetDeckId', 'targetDeckName', 'cumulativeDamage', 'damageTypeId', 'damageType'],
        params=turn_ids)

    for turn in turns:
        turn['gameTurnTime'] = str(turn['gameTurnTime']) if turn.get('gameTurnTime') else None
        turn['playerStates'] = [{k: v for k, v in ps.items() if k != 'turnId'} for ps in player_states if ps['turnId'] == turn['turnId']]
        turn['damageEvents'] = [{k: v for k, v in de.items() if k != 'turnId'} for de in damage_events if de['turnId'] == turn['turnId']]

    return {"gameId": game_id, "turns": turns}


@router.post("/create", status_code=201)
async def create_game_turn(gt: PostGameTurn):
    logger.info(f"POST /gameTurns/create - GameID={gt.game_id} DeckID={gt.deck_id} TurnNumber={gt.turn_number}")
    game_check = await sql.select(
        "SELECT g.GameID, g.GameCompleted FROM Games g WHERE g.GameID = ?",
        headers=['gameId', 'gameCompleted'], params=(gt.game_id,))
    if len(game_check) == 0:
        raise HTTPException(status_code=404, detail=f"GameID={gt.game_id} not found!")
    if game_check[0].get('gameCompleted') is not None:
        raise HTTPException(status_code=409, detail=f"GameID={gt.game_id} is already completed. Turns cannot be added to a completed game.")
    deck_check = await sql.select(
        "SELECT d.DeckID FROM Decks d WHERE d.DeckID = ?",
        headers=['deckId'], params=(gt.deck_id,))
    if len(deck_check) == 0:
        raise HTTPException(status_code=404, detail=f"DeckID={gt.deck_id} not found!")
    turn_id = await gt.create_turn()
    if turn_id:
        await gt.create_player_states(turn_id)
        await gt.create_damage_events(turn_id)
        return {"message": "GameTurn created successfully!", "gameTurnId": turn_id}
    raise HTTPException(status_code=400, detail="Unable to process Create Turn request")


@router.get("/{turn_id}", status_code=200)
async def game_turn_by_id(turn_id: int):
    logger.info(f"/gameTurns/{turn_id}")
    turn: list[dict] = await sql.select(
        """
        SELECT gt.GamePlayerTurnID, gt.GameID, gt.DeckID, d.Name, gt.TurnNumber, gt.GameTurnTime
        FROM GameTurns gt
        JOIN Decks d ON d.DeckID = gt.DeckID
        WHERE gt.GamePlayerTurnID = ?
        """,
        headers=['turnId','gameId','deckId','deckName','turnNumber','gameTurnTime'], params=(turn_id,))
    if len(turn) == 0:
        raise HTTPException(status_code=404, detail=f"GameTurnID={turn_id} not found!")
    turn = turn[0]
    turn['gameTurnTime'] = str(turn['gameTurnTime']) if turn.get('gameTurnTime') else None

    turn['playerStates'] = await sql.select(
        """
        SELECT gtps.DeckID, d.Name, gtps.LifeTotal, gtps.PoisonCounters, gtps.IsEliminated
        FROM GameTurnPlayerStates gtps
        JOIN Decks d ON d.DeckID = gtps.DeckID
        WHERE gtps.GamePlayerTurnID = ?
        ORDER BY d.Name, gtps.GameTurnPlayerStateID
        """,
        headers=['deckId','deckName','lifeTotal','poisonCounters','isEliminated'], params=(turn_id,))

    turn['damageEvents'] = await sql.select(
        """
        SELECT gtd.SourceDeckID, src.Name, gtd.TargetDeckID, tgt.Name, gtd.CumulativeDamage, gtd.DamageTypeID, dt.TypeName
        FROM GameTurnDamage gtd
        JOIN Decks src ON src.DeckID = gtd.SourceDeckID
        JOIN Decks tgt ON tgt.DeckID = gtd.TargetDeckID
        JOIN DamageTypes dt ON dt.DamageTypeID = gtd.DamageTypeID
        WHERE gtd.GamePlayerTurnID = ?
        ORDER BY gtd.GameTurnDamageID
        """,
        headers=['sourceDeckId','sourceDeckName','targetDeckId','targetDeckName','cumulativeDamage','damageTypeId','damageType'],
        params=(turn_id,))

    return turn


@router.patch("/{turn_id}")
async def patch_game_turn(turn_id: int, turn: PatchGameTurn, current_user: UserDB = Depends(get_current_active_user),
                          key: CorrectionKey = None):
    """Replaces what a turn recorded: its deck, every player's state and the damage so far. Works on a
    finished game too, which takes no new turns, so the tablet can correct the final one. The game's
    damage stats are made from its turns when the game itself is patched, so do that after this."""
    logger.info(f"PATCH /gameTurns/{turn_id} - DeckID={turn.deck_id}")
    turn_check = await sql.select(
        "SELECT gt.GamePlayerTurnID, gt.GameID FROM GameTurns gt WHERE gt.GamePlayerTurnID = ?",
        headers=['turnId', 'gameId'], params=(turn_id,))
    if len(turn_check) == 0:
        raise HTTPException(status_code=404, detail=f"GameTurnID={turn_id} not found!")
    await refuse_if_finished(turn_check[0]['gameId'], current_user, key)
    deck_check = await sql.select(
        "SELECT d.DeckID FROM Decks d WHERE d.DeckID = ?",
        headers=['deckId'], params=(turn.deck_id,))
    if len(deck_check) == 0:
        raise HTTPException(status_code=404, detail=f"DeckID={turn.deck_id} not found!")
    if not await turn.replace_turn(turn_id):
        raise HTTPException(status_code=400, detail="Unable to update the turn")
    return {"message": f"GameTurnID={turn_id} updated successfully!", "gameTurnId": turn_id}


@router.delete("/{turn_id}", status_code=204)
async def delete_game_turn(turn_id: int, current_user: UserDB = Depends(get_current_active_user)):
    logger.info(f"DELETE /gameTurns/{turn_id}")
    turn_check = await sql.select(
        "SELECT gt.GamePlayerTurnID, gt.GameID FROM GameTurns gt WHERE gt.GamePlayerTurnID = ?",
        headers=['turnId', 'gameId'], params=(turn_id,))
    if len(turn_check) == 0:
        raise HTTPException(status_code=404, detail=f"GameTurnID={turn_id} not found!")
    await refuse_if_finished(turn_check[0]['gameId'], current_user)
    gt = GameTurn(game_player_turn_id=turn_id)
    if await gt.delete_turn():
        return {"message": f"GameTurnID={turn_id} deleted successfully!"}
