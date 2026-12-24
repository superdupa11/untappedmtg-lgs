from asyncio import sleep, to_thread
from API.handlers.logs import Logging
from API.handlers.config import load_config
import API.handlers.sql_handler as sql
import API.handlers.repo.games as games_repo
import API.handlers.repo.lookups as lookups
import requests

         
async def send_ntfy_notification(message: str):
    logs = Logging()
    try:
        config = load_config("Server-Info")
        ntfy_url = config.get("ntfy_url")
        if not ntfy_url:
            logs.info("send_ntfy_notification | ntfy_url not configured")
            return
        await to_thread(requests.post, ntfy_url, data=message.encode("utf-8"))
        logs.info(f"send_ntfy_notification | Sent: {message}")
    except Exception as exc:
        logs.error(f"send_ntfy_notification | Error={exc}")


async def archidekt_updates(delay:int, active:bool, owner_id:int = None):
    logs = Logging()
    from API.routers.archidekt import pull_deck
    try:
        filters, params = ["d.ArchidektID NOT IN (0, 1)"], []
        if active:
            filters.append("d.Active = 1")
        if owner_id:
            filters.append("d.OwnerID = ?")
            params.append(owner_id)
        query = f"SELECT d.DeckID, d.ArchidektID, d.Active FROM Decks d WHERE {' AND '.join(filters)} ORDER BY d.DeckID"
        headers=['deckId', 'archidektId', 'active']
        decks:list[dict] = await sql.select(query, headers, params=tuple(params))
        # A deck whose cards came from UntappedMTG Central keeps them: Central's list is the newer
        # one, even if Central sync was turned off since (handlers/central_decklists.py).
        from API.handlers.central_decklists import deck_ids_with_lists
        from_central = await deck_ids_with_lists()
        decks = [d for d in decks if d.get('deckId') not in from_central]
        synced = 0
        for deck in decks:
            # One deck failing (e.g. a 404 for a private or deleted Archidekt deck) shouldn't end
            # the sweep for every deck after it.
            try:
                await pull_deck(deck.get('archidektId',0), deck.get('deckId',0))
                synced += 1
            except Exception as exc:
                logs.error(f"archidekt_updates | DeckID={deck.get('deckId')} ArchidektID={deck.get('archidektId')} | {exc}")
            await sleep(delay)
        return synced
    except Exception as exc:
        logs.error(exc)


async def update_player_elo(game_format_id: int = 1):
    logs = Logging()
    from API.handlers.elo import COMMANDER_FORMAT_ID, recalculate_and_persist_elo
    if game_format_id != COMMANDER_FORMAT_ID:
        return
    try:
        results = await recalculate_and_persist_elo()
        logs.info(f"update_player_elo | GameFormatID={game_format_id} | Updated={len(results)} players")
    except Exception as exc:
        logs.error(f"update_player_elo | GameFormatID={game_format_id} | Error={exc}")


async def tournament_game_changed(game_id: int):
    """Attaches a finished game to its event match, or recomputes the event it's already in.
    See API/handlers/tournaments.py."""
    logs = Logging()
    from API.handlers.tournaments import game_changed
    try:
        tournament_id = await game_changed(game_id)
        if tournament_id:
            logs.info(f"tournament_game_changed | GameID={game_id} | TournamentID={tournament_id}")
    except Exception as exc:
        logs.error(f"tournament_game_changed | GameID={game_id} | Error={exc}")
        return
    if tournament_id:
        await push_events_to_central()


async def recompute_tournament(tournament_id: int):
    logs = Logging()
    from API.handlers.tournaments import recompute_tournament as recompute
    try:
        await recompute(tournament_id)
    except Exception as exc:
        logs.error(f"recompute_tournament | TournamentID={tournament_id} | Error={exc}")
        return
    await push_events_to_central()


async def push_events_to_central():
    """Sends the store's changed events to Central right after a result, so Central's event pages
    run seconds behind the store instead of a sync interval behind. Only while Central-Sync is on
    and registered. The games themselves follow with the scheduled sync."""
    logs = Logging()
    from API.handlers.central_sync import push_tournaments
    try:
        await push_tournaments()
    except Exception as exc:
        logs.error(f"push_events_to_central | Error={exc}")


async def record_leaderboard_snapshots(game_id: int):
    """Writes one PlayerLeaderboardSnapshots row per participant of the just-completed game,
    capturing their Wins/GamesPlayed/WinRate/CurrentStreak from BEFORE this game - the
    baseline the /leaderboard Overview tab diffs the live leaderboard against to show
    move-up/down/flat badges. See Migrations/2026-08-02_add_player_leaderboard_snapshots.sql."""
    logs = Logging()
    from API.routers.players import _player_completed_game_history, _cumulative_leaderboard_stats
    try:
        participants = await sql.select(
            "SELECT DISTINCT PlayerID FROM GameDetails WHERE GameID = ? ORDER BY PlayerID",
            headers=['playerId'], params=(game_id,))
        history = await _player_completed_game_history()
        for row in participants:
            player_id = row['playerId']
            entries = history.get(player_id, [])
            game_index = next((i for i, e in enumerate(entries) if e['gameId'] == game_id), len(entries))
            prior = _cumulative_leaderboard_stats(entries[:game_index])
            await games_repo.insert_leaderboard_snapshot(game_id, player_id, prior['gamesPlayed'], prior['wins'],
                                                         prior['winRate'], prior['currentStreak'])
        logs.info(f"record_leaderboard_snapshots | GameID={game_id} | Snapshotted={len(participants)} players")
    except Exception as exc:
        logs.error(f"record_leaderboard_snapshots | GameID={game_id} | Error={exc}")


async def sync_damage_stats(game_id: int):
    logs = Logging()
    # Seeded DamageTypes rows (see Migrations/2026-06-21_generalize_damage_tracking.sql)
    COMBAT_DAMAGE_TYPE_ID = 1
    COMMANDER_DAMAGE_TYPE_ID = 2
    POISON_DAMAGE_TYPE_ID = 3
    try:
        await sql.execute_ok("DELETE FROM GameDamageStats WHERE GameID = ?", (game_id,))
        rows = await sql.select(
            """
            SELECT gtd.SourceDeckID, gtd.TargetDeckID, gtd.DamageTypeID, MAX(gtd.CumulativeDamage) AS MaxDamage
            FROM GameTurnDamage gtd
            JOIN GameTurns gt ON gt.GamePlayerTurnID = gtd.GamePlayerTurnID
            WHERE gt.GameID = ?
            GROUP BY gtd.SourceDeckID, gtd.TargetDeckID, gtd.DamageTypeID
            HAVING MAX(gtd.CumulativeDamage) > 0
            ORDER BY gtd.SourceDeckID, gtd.TargetDeckID, gtd.DamageTypeID
            """,
            headers=['dealingDeckId', 'damagedDeckId', 'damageTypeId', 'maxDamage'], params=(game_id,)
        )
        pairs: dict[tuple[int, int], dict] = {}
        for row in rows:
            key = (row['dealingDeckId'], row['damagedDeckId'])
            pairs.setdefault(key, {'combat': 0, 'commander': 0, 'poison': 0})
            if row['damageTypeId'] == COMBAT_DAMAGE_TYPE_ID:
                pairs[key]['combat'] = row['maxDamage']
            elif row['damageTypeId'] == COMMANDER_DAMAGE_TYPE_ID:
                pairs[key]['commander'] = row['maxDamage']
            elif row['damageTypeId'] == POISON_DAMAGE_TYPE_ID:
                pairs[key]['poison'] = row['maxDamage']
        for (dealing_deck_id, damaged_deck_id), dmg in pairs.items():
            await games_repo.insert_game_damage_stats(game_id, damaged_deck_id, dealing_deck_id, dmg['commander'],
                                                      dmg['combat'], dmg['poison'])
        logs.info(f"sync_damage_stats | GameID={game_id} | Synced {len(pairs)} pairs")
    except Exception as exc:
        logs.error(f"sync_damage_stats | GameID={game_id} | Error={exc}")


async def scryfall_win_condition_updates():
    logs = Logging()
    from API.routers.scryfall import search_scryfall_by_oracle_tag
    updates_made = 0
    try:
        query = """
            SELECT LOWER(CAST(ScryfallOracleID AS VARCHAR(36))) FROM EliminationMethodCards
            ORDER BY EliminationMethodCardID
            """
        response:list[dict] = await sql.select(query, headers=['oracleId'])
        existing_oracle_ids = [r['oracleId'] for r in response]
        cards:list[dict] = await search_scryfall_by_oracle_tag('alternate-win-condition')
        for c in cards:
            if c.get('oracle_id','') in existing_oracle_ids:
                continue
            oracle_text = str(c.get('oracle_text', '')).lower()
            if oracle_text.find('you win the game') > 0:
                elim_method_id = 6
            elif oracle_text.find('loses the game') > 0:
                elim_method_id = 7
            else:
                continue
            oracle_id = c.get('oracle_id')
            await lookups.insert_scryfall_card(oracle_id, str(c.get('name', '')))
            await lookups.insert_elimination_method_card(elim_method_id, oracle_id)
            updates_made += 1
        logs.info(f"/scryfall/win-condition-updates | UpdatesMade={updates_made}")
    except Exception as exc:
        logs.error(exc)