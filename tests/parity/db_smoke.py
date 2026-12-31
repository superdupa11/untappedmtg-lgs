"""Drives the LGS's write paths over HTTP with throwaway rows, checks what they wrote, and removes
everything it created (docs/postgres_migration.md). Pairs with snapshot_endpoints.py, which only
reads: between them, a refactor or an engine switch that changes behavior shows up as a failed
check or as a difference between two runs' --json-out files.

usage: .venv/bin/python tests/parity/db_smoke.py --base-url http://127.0.0.1:8765 --as-user ADMIN \\
           [--json-out FILE] [--keep]

Run the server against the test copy with Central sync, mail and ntfy off, the same way as for
snapshots (docs/postgres_migration.md, "Parity harness"), plus SERVER_INFO_NTFY_URL="". This script
reads the database itself through tests/parity/dbconn.py, which follows the same [SQL-Info] and
SQL_INFO_* settings as the server, and refuses the prod database.

Every row it creates is named or tagged "zz-smoke-<tag>"; the observed state replaces the tag, the
IDs it created and every timestamp with stable labels, so runs on different builds or engines
compare directly. --cleanup removes leftovers from an interrupted run.

Covered: players, decks (patch, commander art, merge), the tablet's game flow (seats, turns with
player states and damage, details, notes, finishing and the background ELO / damage / leaderboard
work), a correction to a finished game, a result sent long after its game ended, a one-shot game, an
offline import and its retry, game and turn deletes, game formats and layouts, damage types, death
messages, elimination methods and their cards, users (create, link, role, rename), device sign-in
sessions, an event from draft to complete, and staff's corrections to one (drops and results set by
hand). Not covered: Central sync, Archidekt and Scryfall, which need the network.
"""
import argparse
import datetime as dt
import decimal
import json
import re
import sys
import time
import uuid
from pathlib import Path

import requests
from jose import jwt

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dbconn  # noqa: E402
from snapshot_endpoints import secret_key  # noqa: E402

PREFIX = "zz-smoke-"


class Smoke:
    def __init__(self, base_url: str, admin: str):
        self.base_url = base_url.rstrip("/")
        self.db = dbconn.Connection()
        self.tag = PREFIX + uuid.uuid4().hex[:8]
        self.admin_token = self.token(admin)
        self.labels: dict[tuple[str, object], str] = {}
        self.observed: dict[str, object] = {}
        self.passed = self.failed = 0

    # ── plumbing ──────────────────────────────────────────────────────
    @staticmethod
    def token(username: str) -> str:
        return jwt.encode({"sub": username, "exp": int(time.time()) + 3600}, secret_key(), algorithm="HS256")

    def call(self, method: str, path: str, expect=(200, 201, 204), token: str = None, key: str = None, **kwargs):
        headers = {"Authorization": f"Bearer {token or self.admin_token}", **({"X-Correction-Key": key} if key else {})}
        resp = requests.request(method, self.base_url + path, headers=headers, timeout=120, **kwargs)
        try:
            body = resp.json()
        except ValueError:
            body = resp.text
        self.check(f"{method} {path.replace(self.tag, '{TAG}')} -> {resp.status_code}", resp.status_code in expect,
                   body)
        return resp.status_code, body

    def check(self, label: str, ok: bool, detail=None) -> bool:
        if ok:
            self.passed += 1
        else:
            self.failed += 1
            print(f"FAIL  {label}  {str(detail)[:400]}")
        return ok

    def name(self, label: str) -> str:
        return f"{self.tag} {label}"

    def remember(self, kind: str, value, label: str):
        self.labels[(kind, value)] = label
        return value

    def q(self, query: str, params: tuple = ()) -> list[dict]:
        return self.db.execute(query, params)

    def one(self, query: str, params: tuple = ()):
        rows = self.q(query, params)
        return next(iter(rows[0].values())) if rows else None

    def norm(self, value, kind: str = None):
        if kind and value is not None:
            return self.labels.get((kind, value), f"other {kind}")
        if isinstance(value, (dt.datetime, dt.date)) and not isinstance(value, dt.time):
            return "<set>"
        if isinstance(value, dt.time):
            return value.isoformat()
        if isinstance(value, decimal.Decimal):
            return str(value.normalize())
        if isinstance(value, float):
            return round(value, 4)
        if isinstance(value, uuid.UUID):
            return str(value)
        if isinstance(value, str):
            return value.replace(self.tag, "{TAG}")
        return value

    JSON_REFS = {"deckid": "deck", "playerid": "player", "gameid": "game", "tournamentid": "event", "entrantid": "entrant"}

    def norm_json(self, value, key: str = ""):
        """An API response with this run's IDs (by key name, and `DeckID=n` in text) replaced by labels."""
        if isinstance(value, dict):
            return {k: self.norm_json(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [self.norm_json(v, key) for v in value]
        kind = self.JSON_REFS.get(key.lower())
        if kind and isinstance(value, int):
            return self.labels.get((kind, value), value)
        if isinstance(value, str):
            value = re.sub(r"(DeckID|PlayerID|GameID)=(\d+)", lambda m: f"{m.group(1)}=" + str(self.labels.get(
                ({"DeckID": "deck", "PlayerID": "player", "GameID": "game"}[m.group(1)], int(m.group(2))), m.group(2))), value)
            return value.replace(self.tag, "{TAG}")
        return value

    def observe(self, label: str, query: str, params: tuple = (), refs: dict = None) -> list[dict]:
        """Records rows with IDs this run created replaced by labels (refs maps a column to its
        kind), timestamps by "<set>", and the run's tag by {TAG}. Column names are compared in
        lowercase, since Postgres folds unquoted aliases."""
        refs = {k.lower(): v for k, v in (refs or {}).items()}
        rows = [{k.lower(): self.norm(v, refs.get(k.lower())) for k, v in r.items()} for r in self.q(query, params)]
        self.observed[label] = rows
        return rows

    def settle(self, query: str, params: tuple = (), timeout: float = 20.0) -> None:
        """Waits for background tasks: until the query's result stops changing for a second."""
        last, stable_since, start = None, None, time.time()
        while time.time() - start < timeout:
            rows = self.q(query, params)
            if rows == last:
                if time.time() - stable_since >= 1.0:
                    return
            else:
                last, stable_since = rows, time.time()
            time.sleep(0.25)
        self.check(f"settle: {query[:80]}", False, "still changing after timeout")

    # ── reference data from the copy ──────────────────────────────────
    def lookups(self):
        self.cmdr = self.one("SELECT GameFormatID FROM GameFormats WHERE GameFormatCode = 'CMDR'")
        self.duel = self.one("SELECT GameFormatID FROM GameFormats WHERE GameFormatCode = 'DUEL'")
        damage = {r["TypeName"]: r["DamageTypeID"] for r in self.q("SELECT DamageTypeID, TypeName FROM DamageTypes")}
        self.commander_damage = damage.get("Commander") or min(damage.values())
        self.combat_damage = damage.get("Combat") or max(damage.values())
        self.elimination = self.one("SELECT MIN(EliminationMethodID) AS id FROM EliminationMethods")
        self.oracle_id = self.one("SELECT MIN(CAST(ScryfallOracleID AS VARCHAR(36))) AS id FROM ScryfallCards")
        self.layout = self.q("SELECT MIN(GameLayoutID) AS id FROM GameLayouts")[0]["id"]
        self.check("reference data", all([self.cmdr, self.duel, self.elimination, self.oracle_id, self.layout]),
                   (self.cmdr, self.duel, self.elimination, self.oracle_id, self.layout))

    # ── players and decks ─────────────────────────────────────────────
    def players_and_decks(self):
        self.players, self.decks = [], []
        for i in range(1, 6):
            body = {"playerName": self.name(f"Player {i}")}
            if i == 1:
                body.update(favoriteCardName="Sol Ring", favoriteCardSetCode="cmm", favoriteCardFace="front",
                            favoriteColorIdentityId=1, favoriteCardArtist="Volkan Baǵa")
            if i == 5:
                body.update(active=False, realName=f"O'Brien {self.tag}")
            self.call("POST", "/api/players", json=body)
            pid = self.one("SELECT PlayerID FROM Players WHERE PlayerName = ?", (body["playerName"],))
            self.check(f"player {i} created", pid is not None)
            self.players.append(self.remember("player", pid, f"P{i}"))

        self.call("PATCH", f"/api/players/{self.players[1]}",
                  json={"playerName": self.name("Pläyer 2 ★ Baǵa"), "realName": "Real 'Two'", "optionalEmails": False,
                        "favoriteCardArtFocusX": 0.25, "favoriteCardArtFocusY": 0.75, "active": True})
        self.call("GET", f"/api/players/{self.players[1]}")

        for i, owner in enumerate([0, 1, 2, 3, 0, 4], start=1):
            body = {"name": self.name(f"Deck {i}"), "description": f"Deck {i}'s list", "game_format_id": self.cmdr,
                    "owner_id": self.players[owner]}
            status, resp = self.call("POST", "/api/decks", json=body)
            deck_id = resp.get("deckId") if isinstance(resp, dict) else None
            self.check(f"deck {i} created", deck_id is not None, resp)
            self.decks.append(self.remember("deck", deck_id, f"D{i}"))

        self.call("PATCH", f"/api/decks/{self.decks[0]}",
                  json={"name": self.name("Dëck 1 ★"), "description": "It's ★ Baǵa", "colorIdentityId": 5,
                        "manaCost": "{2}{G}{U}", "cmc": 4, "cost": 123.45})
        self.call("POST", f"/api/decks/{self.decks[0]}/commander-image",
                  params={"image_url": "https://cards.scryfall.io/art_crop/front/0/0/00000000-0000-4000-8000-000000000001.jpg",
                          "artist": "Volkan Baǵa", "set_code": "cmm", "slot": 2, "name": "Partner ★"})
        self.call("POST", f"/api/decks/{self.decks[1]}/commander-image",
                  params={"image_url": "https://cards.scryfall.io/art_crop/front/0/0/00000000-0000-4000-8000-000000000002.jpg",
                          "artist": "Rebecca Guay", "set_code": "lea"})
        self.call("DELETE", f"/api/decks/{self.decks[0]}/commander-image", params={"slot": 2})
        self.call("POST", f"/api/decks/{self.decks[0]}/commander-image",
                  params={"image_url": "https://example.com/not-scryfall.jpg"}, expect=(422,))

        self.observe("players", """
            SELECT PlayerID, PlayerName, RealName, Active, FavoriteCardName, FavoriteCardSetCode, FavoriteCardFace,
                   FavoriteColorIdentityID, FavoriteCardArtist, FavoriteCardArtFocusX, FavoriteCardArtFocusY,
                   OptionalEmails, PlayerUUID AS HasUUID, CreateDate, UpdateDate, CreatorID, UpdatorID
            FROM Players WHERE PlayerName LIKE ? ORDER BY PlayerID""", (self.tag + "%",), {"PlayerID": "player"})
        for row in self.observed["players"]:
            row["hasuuid"] = row["hasuuid"] is not None
        self.observe("decks", """
            SELECT DeckID, Name, Description, GameFormatID, ArchidektID, OwnerID, Active, ColorIdentityID, ManaCost, CMC, Cost,
                   CommanderImageURL, CommanderImageScryfallID, CommanderArtist, CommanderSetCode,
                   Commander2Name, Commander2ImageURL, Commander2ImageScryfallID, Commander2Artist, Commander2SetCode,
                   CreateDate, UpdateDate, CreatorID, UpdatorID
            FROM Decks WHERE Name LIKE ? ORDER BY DeckID""", (self.tag + "%",), {"DeckID": "deck", "OwnerID": "player"})

    def merge_decks(self):
        # Deck 6 (owned by P5) merges into deck 5: its games and ownership move, it's recorded in MergedDecks.
        self.call("POST", "/api/decks/merge", json={"sourceDeckId": self.decks[5], "targetDeckId": self.decks[4]})
        self.call("POST", "/api/decks/merge", json={"sourceDeckId": self.decks[4], "targetDeckId": self.decks[4]}, expect=(400,))
        self.observe("merged decks", """
            SELECT SourceDeckID, TargetDeckID, SourceDeckName, SourceDeckUUID, MergedAt, CentralSyncedAt FROM MergedDecks
            WHERE SourceDeckName LIKE ?""", (self.tag + "%",), {"SourceDeckID": "deck", "TargetDeckID": "deck"})
        for row in self.observed["merged decks"]:
            row["sourcedeckuuid"] = row["sourcedeckuuid"] is not None
        self.observe("deck 6 after merge", "SELECT DeckID FROM Decks WHERE DeckID = ?", (self.decks[5],), {"DeckID": "deck"})

    # ── games ─────────────────────────────────────────────────────────
    def seat(self, i: int, position: int, **extra) -> dict:
        seat = {"player_id": self.players[i], "position_id": position, "deck_id": self.decks[i], "turn_order": position,
                "poison_counters": 0, "life_total": 40}
        seat.update(extra)
        return seat

    def observe_game(self, label: str, game_id: int):
        p = (game_id,)
        self.observe(f"{label}: game", """
            SELECT GameID, GameFormatID, WinningDeckID, GameTime, GameNotes, GameCompleted, GameUUID, CreateDate,
                   UpdateDate, CreatorID, UpdatorID FROM Games WHERE GameID = ?""", p, {"GameID": "game", "WinningDeckID": "deck"})
        for row in self.observed[f"{label}: game"]:
            row["gameuuid"] = row["gameuuid"] is not None
        self.observe(f"{label}: details", """
            SELECT PlayerID, DeckID, TurnOrder, PoisonCounters, LifeTotal, EliminationMethodID, EliminationMethodCardID,
                   Team, PositionID, CreateDate, UpdateDate, CreatorID, UpdatorID
            FROM GameDetails WHERE GameID = ? ORDER BY PositionID, DeckID""", p, {"PlayerID": "player", "DeckID": "deck"})
        self.observe(f"{label}: turns", """
            SELECT gt.DeckID, gt.TurnNumber, gt.GameTurnTime, gtps.DeckID AS StateDeckID, gtps.LifeTotal,
                   gtps.PoisonCounters, gtps.IsEliminated
            FROM GameTurns gt LEFT JOIN GameTurnPlayerStates gtps ON gtps.GamePlayerTurnID = gt.GamePlayerTurnID
            WHERE gt.GameID = ? ORDER BY gt.TurnNumber, gt.DeckID, gtps.DeckID""", p,
                     {"DeckID": "deck", "StateDeckID": "deck"})
        self.observe(f"{label}: turn damage", """
            SELECT gt.TurnNumber, gtd.SourceDeckID, gtd.TargetDeckID, gtd.CumulativeDamage, gtd.DamageTypeID
            FROM GameTurns gt JOIN GameTurnDamage gtd ON gtd.GamePlayerTurnID = gt.GamePlayerTurnID
            WHERE gt.GameID = ? ORDER BY gt.TurnNumber, gtd.SourceDeckID, gtd.TargetDeckID, gtd.DamageTypeID""", p,
                     {"SourceDeckID": "deck", "TargetDeckID": "deck"})
        self.observe(f"{label}: damage stats", """
            SELECT DealingDeckID, DamagedDeckID, CommanderDamage, CombatDamage, PoisonDamage
            FROM GameDamageStats WHERE GameID = ? ORDER BY DealingDeckID, DamagedDeckID""", p,
                     {"DealingDeckID": "deck", "DamagedDeckID": "deck"})
        self.observe(f"{label}: leaderboard snapshots", """
            SELECT PlayerID, GamesPlayed, Wins, WinRate, CurrentStreak FROM PlayerLeaderboardSnapshots
            WHERE GameID = ? ORDER BY PlayerID""", p, {"PlayerID": "player"})

    def tablet_game(self):
        """The Upkeep tablet's flow: an empty game, seats claimed one by one, turns as they're played."""
        status, resp = self.call("POST", "/api/games", json={"players": [], "game_format_id": self.cmdr})
        game_id = self.remember("game", resp["gameId"], "G1")
        details = {}
        for i in range(4):
            status, resp = self.call("POST", f"/api/games/{game_id}/players",
                                     json={"player_id": self.players[i], "deck_id": self.decks[i], "turn_order": i + 1,
                                           "position_id": i + 1})
            details[i] = resp.get("gameDetailId")
        status, resp = self.call("POST", f"/api/games/{game_id}/players",
                                 json={"player_id": self.players[3], "deck_id": self.decks[3], "turn_order": 4, "position_id": 4})
        self.check("resent seat keeps its row", resp.get("gameDetailId") == details[3], resp)
        # A seat switched to another deck mid-claim, and a keyless (older tablet) registration.
        self.call("POST", f"/api/games/{game_id}/players",
                  json={"player_id": self.players[3], "deck_id": self.decks[4], "turn_order": 4, "position_id": 4})
        self.call("POST", f"/api/games/{game_id}/players",
                  json={"player_id": self.players[3], "deck_id": self.decks[3], "turn_order": 4, "position_id": 4})

        turn_ids = []
        for n in range(1, 5):
            states = [{"deck_id": self.decks[i], "life_total": 40 - n * (i + 1), "poison_counters": 1 if i == 2 and n > 2 else 0,
                       "is_eliminated": (i == 3 and n == 4)} for i in range(4)]
            damage = [{"source_deck_id": self.decks[0], "target_deck_id": self.decks[1], "damage_type_id": self.commander_damage,
                       "cumulative_damage": n * 3},
                      {"source_deck_id": self.decks[2], "target_deck_id": self.decks[3], "damage_type_id": self.combat_damage,
                       "cumulative_damage": n * 2}]
            status, resp = self.call("POST", "/api/gameTurns/create",
                                     json={"game_id": game_id, "deck_id": self.decks[(n - 1) % 4], "turn_number": n,
                                           "game_turn_time": f"0{n}:15", "player_states": states, "damage_events": damage})
            turn_ids.append(resp.get("gameTurnId"))
        self.call("GET", f"/api/gameTurns/{turn_ids[0]}")
        self.call("DELETE", f"/api/gameTurns/{turn_ids[3]}")
        self.call("DELETE", f"/api/gameTurns/{turn_ids[3]}", expect=(404,))
        self.call("POST", "/api/gameTurns/create", json={"game_id": game_id, "deck_id": 999999999, "turn_number": 9,
                                                        "player_states": []}, expect=(404,))

        self.call("PATCH", f"/api/games/details/{details[3]}",
                  json={"lifeTotal": 0, "poisonCounters": 2, "eliminationMethodId": self.elimination, "team": "B"})
        self.call("PATCH", f"/api/games/{game_id}", json={"gameNotes": "Notes: it's ★ Baǵa", "gameTime": "01:05:30"})
        self.call("PATCH", f"/api/games/{game_id}", json={"winningDeckId": 999999999}, expect=(404,))
        self.call("PATCH", f"/api/games/{game_id}", json={"winningDeckId": self.decks[0], "gameCompleted": True})
        self.settle("SELECT COUNT(*) AS n FROM PlayerLeaderboardSnapshots WHERE GameID = ?", (game_id,))
        self.call("POST", "/api/gameTurns/create", json={"game_id": game_id, "deck_id": self.decks[0], "turn_number": 9,
                                                        "player_states": []}, expect=(409,))
        self.observe_game("tablet game", game_id)
        self.correct_tablet_game(game_id, details)
        self.call("GET", f"/api/games/{game_id}")
        self.game_tablet = game_id

    def correct_tablet_game(self, game_id: int, details: dict):
        """Submitting a finished game again, after another turn: seat 4 won it after all, on 5 life."""
        before = self.one("SELECT GameCompleted FROM Games WHERE GameID = ?", (game_id,))
        log = [{"deck_id": t["deckId"], "turn_number": t["turnNumber"], "game_turn_time": t["gameTurnTime"],
                "player_states": [{"deck_id": s["deckId"], "life_total": s["lifeTotal"], "poison_counters": s["poisonCounters"],
                                   "is_eliminated": s["isEliminated"]} for s in t["playerStates"]],
                "damage_events": [{"source_deck_id": d["sourceDeckId"], "target_deck_id": d["targetDeckId"],
                                   "damage_type_id": d["damageTypeId"], "cumulative_damage": d["cumulativeDamage"]} for d in t["damageEvents"]]}
               for t in self.call("GET", f"/api/gameTurns/game/{game_id}")[1]["turns"]]
        turns = self.observed["tablet game: turns"]
        self.call("PUT", f"/api/gameTurns/game/{game_id}", json={"turns": log})
        self.observe_game("same turns again", game_id)
        self.check("the same turns again change nothing", self.observed["same turns again: turns"] == turns, turns)
        log.append({"deck_id": self.decks[3], "turn_number": 4, "game_turn_time": "03:20",
                    "player_states": [{"deck_id": self.decks[i], "life_total": 5 if i == 3 else 0, "is_eliminated": i != 3}
                                      for i in range(4)],
                    "damage_events": [{"source_deck_id": self.decks[3], "target_deck_id": self.decks[0],
                                       "damage_type_id": self.combat_damage, "cumulative_damage": 31}]})
        for _ in range(2):  # sent twice
            self.call("PUT", f"/api/gameTurns/game/{game_id}", json={"turns": log})
        self.call("PUT", "/api/gameTurns/game/999999999", json={"turns": log}, expect=(404,))
        self.call("PUT", f"/api/gameTurns/game/{game_id}", json={"turns": []}, expect=(422,))
        self.call("PUT", f"/api/gameTurns/game/{game_id}", json={"turns": [log[0], {**log[1], "deck_id": 999999999}]}, expect=(404,))
        # The database refuses this turn number, after the old turns were taken out.
        self.call("PUT", f"/api/gameTurns/game/{game_id}", json={"turns": [log[0], {**log[1], "turn_number": 2 ** 40}]}, expect=(400,))
        self.call("PATCH", f"/api/games/details/{details[3]}",
                  json={"lifeTotal": 5, "eliminationMethodId": None, "eliminationMethodCardId": None})
        self.call("PATCH", f"/api/games/details/{details[0]}",
                  json={"lifeTotal": 0, "eliminationMethodId": self.elimination, "eliminationMethodCardId": None})
        self.call("PATCH", f"/api/games/{game_id}", json={"winningDeckId": self.decks[3]})
        self.settle("SELECT DealingDeckID, CombatDamage FROM GameDamageStats WHERE GameID = ? ORDER BY 1, 2", (game_id,))
        self.observe_game("corrected game", game_id)
        self.check("a correction keeps when the game was completed",
                   self.one("SELECT GameCompleted FROM Games WHERE GameID = ?", (game_id,)) == before)
        won, lost = self.observed["corrected game: details"][3], self.observed["corrected game: details"][0]
        self.check("the winner's elimination is cleared", won["eliminationmethodid"] is None and won["lifetotal"] == 5, won)
        self.check("the loser's is set", lost["eliminationmethodid"] is not None, lost)
        now = self.observed["corrected game: turns"]
        self.check("the earlier turns are kept, even when a later one was refused", now[:len(turns)] == turns, now)
        self.check("the extra turn is there once", len(now) == len(turns) + 4 and sum(not r["iseliminated"] for r in now[len(turns):]) == 1, now)
        dealt = {(r["dealingdeckid"], r["damageddeckid"]): r["combatdamage"] for r in self.observed["corrected game: damage stats"]}
        self.check("the damage stats follow", dealt.get((self.labels[("deck", self.decks[3])], self.labels[("deck", self.decks[0])])) == 31,
                   dealt)
        self.correct_deck(game_id, details)

    def correct_as_player(self, token: str, other_key: str):
        """An ordinary player at the tablet corrects the game it just submitted. Nobody else can without
        its key, and another game's key is no use."""
        _, resp = self.call("POST", "/api/games", json={"players": [], "game_format_id": self.duel}, token=token)
        game_id, key = self.remember("game", resp["gameId"], "G-key"), resp["correctionKey"]
        d1, d2 = self.decks[:2]
        details = [self.call("POST", f"/api/games/{game_id}/players", token=token,
                             json={"player_id": self.players[i], "deck_id": self.decks[i], "position_id": i + 1})[1]["gameDetailId"]
                   for i in range(2)]
        states = [{"deck_id": d1, "life_total": 9}, {"deck_id": d2, "life_total": 0, "is_eliminated": True}]
        self.call("POST", "/api/gameTurns/create", token=token, json={
            "game_id": game_id, "deck_id": d1, "turn_number": 1, "player_states": states})
        self.call("PATCH", f"/api/games/{game_id}", json={"winningDeckId": d1, "gameCompleted": "true", "gameTime": "00:10:00"}, token=token)

        def correct(expect, **sent):
            self.call("PUT", f"/api/gameTurns/game/{game_id}", token=token, expect=expect, **sent, json={"turns": [
                {"deck_id": d, "turn_number": n + 1, "player_states": states} for n, d in enumerate((d1, d2))]})
            self.call("PATCH", f"/api/games/details/{details[1]}", json={"lifeTotal": 4}, token=token, expect=expect, **sent)
            self.call("POST", f"/api/games/{game_id}/players", token=token, expect=expect, **sent,
                      json={"player_id": self.players[1], "deck_id": d2, "position_id": 2})
            self.call("PATCH", f"/api/games/{game_id}", json={"winningDeckId": d2}, token=token, expect=expect, **sent)

        winner = lambda: self.one("SELECT WinningDeckID FROM Games WHERE GameID = ?", (game_id,))
        correct((403,))
        correct((403,), key=other_key)
        self.check("nothing changed without the game's key", winner() == d1, winner())
        correct((200,), key=key)
        self.check("the tablet corrected its game", winner() == d2, winner())
        count = lambda: self.one("SELECT COUNT(*) AS n FROM GameTurns WHERE GameID = ?", (game_id,))
        self.check("and played another turn", count() == 2, count())
        self.call("PATCH", f"/api/games/{game_id}", token=token, key=key, json={"winningDeckId": d2, "gameCompleted": "true", "gameTime": "00:25:00"})
        time = self.one("SELECT GameTime FROM Games WHERE GameID = ?", (game_id,))
        self.check("the same winner, later on", str(time) == "00:25:00", time)
        turn = self.one("SELECT GamePlayerTurnID FROM GameTurns WHERE GameID = ? AND TurnNumber = 2", (game_id,))
        self.call("DELETE", f"/api/gameTurns/{turn}", token=token, key=key, expect=(403,))

    def finished_later(self):
        """The tablet lost the server during these games, so their results came later than they ended."""
        now = dt.datetime.now(dt.timezone.utc)
        hour = dt.timedelta(hours=1)
        for label, ended, expected in (("when the tablet says", now - hour, now - hour),
                                       ("not before it was made", now - 9 * hour, now - 3 * hour),
                                       ("not in the future", now + 9 * hour, now)):
            game_id = self.remember("game", self.call("POST", "/api/games", json={"players": [], "game_format_id": self.duel})[1]["gameId"],
                                    f"G-later-{label}")
            for i in range(2):
                self.call("POST", f"/api/games/{game_id}/players",
                          json={"player_id": self.players[i], "deck_id": self.decks[i], "position_id": i + 1})
            self.db.execute("UPDATE Games SET CreateDate = CreateDate - INTERVAL '3 hours' WHERE GameID = ?", (game_id,))
            self.call("PATCH", f"/api/games/{game_id}", json={"winningDeckId": self.decks[0], "gameCompleted": True, "gameTime": "00:30:00",
                                                              "completedAt": ended.isoformat()})
            off = self.one("SELECT EXTRACT(EPOCH FROM GameCompleted::timestamptz) FROM Games WHERE GameID = ?", (game_id,))
            off = float(off) - expected.timestamp()
            self.check(f"a game finished later was completed {label}", abs(off) < 30, off)

    def rows_on(self, game_id: int, deck: int) -> tuple:
        """How many rows name a deck in a game: turns, player states, damage, damage stats, wins."""
        among = "GamePlayerTurnID IN (SELECT GamePlayerTurnID FROM GameTurns WHERE GameID = ?)"
        return tuple(self.one(f"SELECT COUNT(*) AS n FROM {table} WHERE {where}", (game_id, deck)) for table, where in (
            ("GameTurns", "GameID = ? AND DeckID = ?"),
            ("GameTurnPlayerStates", f"{among} AND DeckID = ?"),
            ("GameTurnDamage", f"{among} AND ? IN (SourceDeckID, TargetDeckID)"),
            ("GameDamageStats", "GameID = ? AND ? IN (DealingDeckID, DamagedDeckID)"),
            ("Games", "GameID = ? AND WinningDeckID = ?")))

    def correct_deck(self, game_id: int, details: dict):
        """Seat 4, the winner, was on deck 5 all along: everything recorded for it moves there."""
        d1, _, _, d4, d5 = self.decks[:5]
        was, none = self.rows_on(game_id, d4), (0, 0, 0, 0, 0)
        self.check("the seat has something recorded everywhere", all(was) and self.rows_on(game_id, d5) == none, was)
        self.call("PATCH", f"/api/games/details/{details[3]}", json={"deckId": d5})
        self.check("a corrected deck takes the seat's rows along",
                   (self.rows_on(game_id, d4), self.rows_on(game_id, d5)) == (none, was), self.rows_on(game_id, d5))
        # The same through a seat claim, back again.
        self.call("POST", f"/api/games/{game_id}/players", json={"player_id": self.players[3], "deck_id": d4, "position_id": 4})
        self.check("so does a seat claimed again", (self.rows_on(game_id, d4), self.rows_on(game_id, d5)) == (was, none),
                   self.rows_on(game_id, d4))
        # Seats 1 and 4 swap decks: nobody's rows may end up mixed.
        both = [self.rows_on(game_id, d1), self.rows_on(game_id, d4)]
        for first, second in ((d4, d1), (d1, d4)):
            self.call("PATCH", f"/api/games/details/{details[0]}", json={"deckId": first})
            self.call("PATCH", f"/api/games/details/{details[3]}", json={"deckId": second})
            self.check("a swap mixes nobody's rows", [self.rows_on(game_id, d1), self.rows_on(game_id, d4)] == both,
                       [self.rows_on(game_id, d1), self.rows_on(game_id, d4)])

    def one_shot_game(self):
        """A game sent whole, with commander damage per seat (older tablets, and the web form)."""
        seats = [self.seat(i, i + 1, commander_damage_received={f"player{j + 1}": (i + j) % 5 for j in range(4) if j != i})
                 for i in range(4)]
        seats[1]["team"] = "A"
        seats[2]["elimination_method_id"] = self.elimination
        status, resp = self.call("POST", "/api/games", json={"players": seats, "game_format_id": self.cmdr,
                                                            "winning_deck_id": self.decks[1], "game_time": 95})
        game_id = self.remember("game", resp["gameId"], "G2")
        self.check("a game sent whole has no correction key", "correctionKey" not in resp, resp)
        self.call("POST", "/api/games", json={"players": [self.seat(0, 1), self.seat(0, 2)], "game_format_id": self.cmdr},
                  expect=(400,))
        self.observe_game("one-shot game", game_id)
        self.game_one_shot = game_id

    def imported_game(self):
        game_uuid = str(uuid.uuid4())
        turns = [{"deck_id": self.decks[i % 2], "turn_number": i + 1, "game_turn_time": f"00:0{i + 1}:00",
                  "player_states": [{"deck_id": self.decks[j], "life_total": 20 - i - j, "poison_counters": 0} for j in range(2)],
                  "damage_events": [{"source_deck_id": self.decks[0], "target_deck_id": self.decks[1],
                                     "damage_type_id": self.combat_damage, "cumulative_damage": i + 1}]} for i in range(3)]
        body = {"game_uuid": game_uuid, "game_format_id": self.duel, "played_at": "2026-11-28T19:30:00",
                "game_time": "00:25:10", "winning_deck_id": self.decks[1],
                "players": [self.seat(0, 1, life_total=0), self.seat(1, 2, life_total=17)], "turns": turns}
        status, resp = self.call("POST", "/api/games/import", json=body)
        game_id = self.remember("game", resp["gameId"], "G3")
        status, again = self.call("POST", "/api/games/import", json=body)
        self.check("import retry returns the same game", again.get("duplicate") is True and again.get("gameId") == game_id, again)
        self.check("only the first import has the correction key", "correctionKey" in resp and "correctionKey" not in again, again)
        self.settle("SELECT COUNT(*) AS n FROM PlayerLeaderboardSnapshots WHERE GameID = ?", (game_id,))
        self.observe_game("imported game", game_id)
        self.observe("imported game dates", """
            SELECT CreateDate, GameCompleted FROM Games WHERE GameID = ?""", (game_id,))
        rows = self.q("SELECT CreateDate, GameCompleted FROM Games WHERE GameID = ?", (game_id,))
        self.observed["imported game dates"] = [{k.lower(): str(v)[:19] for k, v in r.items()} for r in rows]
        self.game_import = game_id

    def stats_reads(self):
        for path in (f"/api/players/{self.players[0]}/stats", f"/api/decks/{self.decks[0]}/stats",
                     f"/api/players/{self.players[0]}/decks/most-played", f"/api/decks/{self.decks[0]}/players/deck-matchups"):
            status, body = self.call("GET", path)
            self.observed[f"read {path.replace(str(self.players[0]), 'P1').replace(str(self.decks[0]), 'D1')}"] = \
                self.norm_json(json.loads(json.dumps(body, default=str)))
        self.observe("players' ELO", "SELECT PlayerID, ELO FROM Players WHERE PlayerName LIKE ? ORDER BY PlayerID",
                     (self.tag + "%",), {"PlayerID": "player"})

    def delete_game(self):
        self.call("DELETE", f"/api/games/{self.game_one_shot}")
        self.call("DELETE", f"/api/games/{self.game_one_shot}", expect=(404,))
        self.observe("deleted game", """
            SELECT WinningDeckID, DeletedBy, DeleteReason, DeletedAt, GameCreateDate FROM DeletedGames WHERE GameID = ?""",
                     (self.game_one_shot,), {"WinningDeckID": "deck"})
        self.observe("deleted game's rows", """
            SELECT (SELECT COUNT(*) FROM Games WHERE GameID = ?) AS games,
                   (SELECT COUNT(*) FROM GameDetails WHERE GameID = ?) AS details,
                   (SELECT COUNT(*) FROM GameDamageStats WHERE GameID = ?) AS damage""", (self.game_one_shot,) * 3)

    # ── reference tables ──────────────────────────────────────────────
    def lookups_crud(self):
        status, resp = self.call("POST", "/api/damageTypes/create", params={"type_name": self.name("Type"), "description": "It's new"})
        damage_type = self.remember("damage type", resp.get("damageTypeId"), "DT1")
        self.call("PATCH", f"/api/damageTypes/{damage_type}", json={"description": "Baǵa ★"})
        self.observe("damage type", "SELECT TypeName, Description FROM DamageTypes WHERE DamageTypeID = ?", (damage_type,))
        self.call("DELETE", f"/api/damageTypes/{damage_type}")

        status, resp = self.call("POST", "/api/deathMessages/create", params={"death_message": self.name("{player} fell"), "friendly": True})
        message = self.remember("death message", resp.get("deathMessageId"), "DM1")
        self.call("PATCH", f"/api/deathMessages/{message}", json={"deathMessage": self.name("{player} ★ fell"), "friendly": False})
        self.observe("death message", "SELECT DeathMessage, Friendly FROM DeathMessages WHERE DeathMessageID = ?", (message,))
        self.call("DELETE", f"/api/deathMessages/deathMessages/{message}")

        status, resp = self.call("POST", "/api/eliminationMethods/create",
                                 params={"elimination_method": self.name("Method"), "has_card_reference": True})
        method = self.remember("elimination method", resp.get("eliminationMethodId"), "EM1")
        self.call("PATCH", f"/api/eliminationMethods/{method}", json={"eliminationMethod": self.name("Méthod ★")})
        self.call("POST", f"/api/eliminationMethods/{method}/cards/create", params={"scryfall_oracle_id": self.oracle_id})
        cards = self.q("SELECT EliminationMethodCardID FROM EliminationMethodCards WHERE EliminationMethodID = ?", (method,))
        self.observe("elimination method", """
            SELECT em.EliminationMethod, em.HasCardReference, LOWER(CAST(emc.ScryfallOracleID AS VARCHAR(36))) AS OracleID
            FROM EliminationMethods em LEFT JOIN EliminationMethodCards emc ON emc.EliminationMethodID = em.EliminationMethodID
            WHERE em.EliminationMethodID = ?""", (method,))
        self.call("GET", f"/api/eliminationMethods/{method}")
        if cards:
            self.call("DELETE", f"/api/eliminationMethods/{method}/cards/{cards[0]['EliminationMethodCardID']}")
        self.call("DELETE", f"/api/eliminationMethods/{method}")

    def formats_and_layouts(self):
        status, layouts = self.call("GET", "/api/gameLayouts")
        source = next((l for l in layouts if l.get("gameLayoutId") == self.layout), layouts[0])
        params = {"layout_key": self.tag + "-layout", "layout_name": self.name("Layout"),
                  "default_player_count": source["defaultPlayerCount"], "default_starting_life": 30,
                  "default_has_teams": False}
        components = json.loads(source["componentsJson"])
        body = {"components": components}
        if source.get("phoneComponentsJson"):
            body["phoneComponents"] = json.loads(source["phoneComponentsJson"])
        status, resp = self.call("POST", "/api/gameLayouts/create", params=params, json=body)
        layout_id = self.remember("layout", resp.get("gameLayoutId") if isinstance(resp, dict) else None, "L1")
        self.call("PATCH", f"/api/gameLayouts/{layout_id}", params={**params, "layout_name": self.name("Layöut ★"),
                                                                    "default_starting_life": 25, "default_has_teams": True},
                  json={"components": components})
        self.observe("layout", """
            SELECT LayoutKey, LayoutName, DefaultPlayerCount, DefaultStartingLife, DefaultHasTeams, SharedTeamResources
            FROM GameLayouts WHERE GameLayoutID = ?""", (layout_id,))

        status, resp = self.call("POST", "/api/gameFormats/create",
                                 params={"format_name": self.name("Format"), "format_code": "ZZSMOKE", "game_layout_id": layout_id,
                                         "starting_life": 30, "commander_damage": True, "rules_description": "It's ★",
                                         "max_commander_damage": 21, "has_poison_counters": True, "max_poison_counters": 10,
                                         "scryfall_format_code": "commander"},
                                 json={"layouts": [{"gameLayoutId": self.layout}]})
        format_id = self.one("SELECT GameFormatID FROM GameFormats WHERE GameFormatName = ?", (self.name("Format"),))
        self.remember("format", format_id, "F1")
        self.call("PATCH", f"/api/gameFormats/{format_id}",
                  json={"gameFormatName": self.name("Förmat ★"), "rulesDescription": "Baǵa", "startingLife": 25,
                        "hasPoisonCounters": 0, "active": 0, "layouts": []})
        self.observe("format", """
            SELECT GameFormatName, RTRIM(GameFormatCode) AS GameFormatCode, RulesDescription, StartingLife, CommanderDamage,
                   MaxCommanderDamage, HasPoisonCounters, MaxPoisonCounters, Active, GameLayoutID, ScryfallFormatCode
            FROM GameFormats WHERE GameFormatID = ?""", (format_id,), {"GameLayoutID": "layout"})
        self.observe("format layouts", "SELECT GameLayoutID FROM GameFormatLayouts WHERE GameFormatID = ?", (format_id,),
                     {"GameLayoutID": "layout"})
        self.call("GET", f"/api/gameFormats/{format_id}")
        self.call("DELETE", f"/api/gameFormats/{format_id}")
        self.call("DELETE", f"/api/gameLayouts/{layout_id}")

    # ── users and device sign-in ──────────────────────────────────────
    def users_and_devices(self):
        username = self.tag + "-user"
        self.call("POST", "/api/users", data={"username": username, "email": f"{self.tag}@example.invalid",
                                             "password": "smoke-password", "active": "true"})
        self.call("POST", "/api/users", data={"username": username, "password": "x", "active": "true"}, expect=(400,))
        user_id = self.remember("user", self.one("SELECT UserID FROM APIUsers WHERE Username = ?", (username,)), "U1")
        self.call("PATCH", f"/api/users/{user_id}", json={"playerId": self.players[0], "active": True})
        self.call("PATCH", f"/api/admin/users/{user_id}/role", json={"role_id": 2})
        self.call("GET", f"/api/users/{user_id}")
        self.observe("user", """
            SELECT Username, Email, Active, PlayerID, RoleID FROM APIUsers WHERE UserID = ?""", (user_id,), {"PlayerID": "player"})

        # A player's rename, with the same session before and after it. Elimination methods are
        # staff's to change, not theirs.
        login = requests.post(self.base_url + "/api/token", data={"username": username, "password": "smoke-password"}, timeout=120)
        session_token = login.json().get("access_token")
        self.check("user signs in", login.status_code == 200, login.text)
        username = self.tag + "-renamed"
        self.call("PATCH", "/api/users/me", json={"username": username}, token=session_token)
        self.call("GET", "/api/eliminationMethods", token=session_token)
        self.call("POST", "/api/eliminationMethods/create", token=session_token, expect=(403,),
                  params={"elimination_method": self.name("Not allowed"), "has_card_reference": False})
        self.observe("renamed user", "SELECT Username FROM APIUsers WHERE UserID = ?", (user_id,))

        user_token = self.token(username)
        # The tablet's game has a result by now, so an ordinary player can't join it.
        status, resp = self.call("POST", "/api/device/session", json={"game_id": self.game_tablet, "position_id": 1})
        refused = resp.get("sessionId") if isinstance(resp, dict) else None
        self.call("POST", f"/api/device/session/{refused}/confirm", json={"deck_id": self.decks[0]}, token=user_token, expect=(403,))
        status, resp = self.call("POST", "/api/games", json={"players": [], "game_format_id": self.cmdr})
        game_id = self.remember("game", resp["gameId"], "G-join")
        self.correct_as_player(user_token, resp["correctionKey"])
        status, resp = self.call("POST", "/api/device/session", json={"game_id": game_id, "position_id": 1})
        session = resp.get("sessionId") or resp.get("session_id") if isinstance(resp, dict) else None
        self.check("device session created", bool(session), resp)
        self.call("GET", f"/api/device/session/{session}")
        self.call("POST", f"/api/device/session/{session}/confirm", json={"deck_id": self.decks[0]}, token=user_token)
        self.call("GET", f"/api/device/session/{session}")
        self.observe("device session", """
            SELECT GameID, PositionID, Status, PlayerID, DeckID FROM DeviceAuthSessions WHERE SessionID = ?""", (session,),
                     {"GameID": "game", "PlayerID": "player", "DeckID": "deck"})
        status, resp = self.call("POST", "/api/device/session", json={})
        other = resp.get("sessionId") or resp.get("session_id") if isinstance(resp, dict) else None
        self.call("DELETE", f"/api/device/session/{other}")
        self.observe("cancelled session", "SELECT Status FROM DeviceAuthSessions WHERE SessionID = ?", (other,))
        self.call("POST", "/api/device/token", token=user_token)
        self.sessions = [refused, session, other]

        self.call("DELETE", f"/api/users/{user_id}", expect=(204,))
        self.check("user deleted", self.one("SELECT COUNT(*) AS n FROM APIUsers WHERE UserID = ?", (user_id,)) == 0)

    # ── events ────────────────────────────────────────────────────────
    def event(self):
        today = dt.date.today().isoformat()
        status, resp = self.call("POST", "/api/events", json={"name": self.name("Event"), "gameFormatId": self.duel,
                                                             "startDate": today, "bestOf": 1, "groupCount": 1, "playoffSize": 2})
        event = self.remember("event", resp.get("tournamentId"), "E1")
        self.call("PATCH", f"/api/events/{event}", json={"name": self.name("Évent ★")})
        entrants = []
        for i in range(3):
            status, resp = self.call("POST", f"/api/events/{event}/entrants",
                                     json={"name": self.name(f"Entrant {i + 1}"), "players": [{"playerId": self.players[i],
                                                                                               "deckId": self.decks[i]}]})
            entrants.append(self.remember("entrant", resp.get("entrantId") if isinstance(resp, dict) else None, f"N{i + 1}"))
        if entrants[2] is None:
            entrants = [self.remember("entrant", r["EntrantID"], f"N{n + 1}") for n, r in enumerate(self.q(
                "SELECT EntrantID FROM TournamentEntrants WHERE TournamentID = ? ORDER BY EntrantID", (event,)))]
        self.call("PATCH", f"/api/events/entrants/{entrants[2]}", json={"name": self.name("Entrant Three")})
        # Listed first, the third entrant has round 1's bye, so the first two play in the round being played.
        self.call("POST", f"/api/events/entrants/{entrants[2]}/move", json={"offset": -1})
        self.call("POST", f"/api/events/entrants/{entrants[2]}/move", json={"offset": -1})
        self.call("POST", f"/api/events/{event}/start")

        # A finished duel between the first two entrants attaches to their match by itself.
        status, resp = self.call("POST", "/api/games", json={"players": [self.seat(0, 1, life_total=0), self.seat(1, 2, life_total=12)],
                                                            "game_format_id": self.duel})
        duel = self.remember("game", resp["gameId"], "G4")
        self.call("PATCH", f"/api/games/{duel}", json={"winningDeckId": self.decks[1], "gameCompleted": True})
        self.settle("SELECT COUNT(*) AS n FROM TournamentGames WHERE GameID = ?", (duel,))
        self.call("GET", f"/api/events/{event}")
        matches = self.q("SELECT MatchID FROM TournamentMatches WHERE TournamentID = ? ORDER BY MatchID", (event,))
        for n, m in enumerate(matches):
            self.remember("match", m["MatchID"], f"M{n + 1}")
        self.call("DELETE", f"/api/events/games/{duel}")
        attach_to = self.one("SELECT MatchID FROM TournamentGames WHERE GameID = ?", (duel,))
        self.check("detached game left its match", attach_to is None)
        match = next((m["MatchID"] for m in self.q(
            "SELECT MatchID, Entrant1ID, Entrant2ID FROM TournamentMatches WHERE TournamentID = ? AND Stage = 'Group'", (event,))
            if {m["Entrant1ID"], m["Entrant2ID"]} == {entrants[0], entrants[1]}), None)
        if match:
            self.call("POST", f"/api/events/matches/{match}/games", json={"gameId": duel})
        others = [m["MatchID"] for m in matches if m["MatchID"] != match]
        if others:
            self.call("POST", f"/api/events/matches/{others[0]}/call-time", json={"called": True})
        self.call("POST", f"/api/events/{event}/ties", json={"entrantIds": entrants[::-1]}, expect=(200, 400))
        self.call("DELETE", f"/api/events/{event}/ties")
        self.call("POST", f"/api/events/{event}/end", expect=(200, 400))
        self.call("POST", f"/api/events/{event}/reopen", expect=(200, 400))
        self.observe("event", """
            SELECT Name, GameFormatID, Status, BestOf, GroupCount, PlayoffSize, StartDate, EndDate FROM Tournaments
            WHERE TournamentID = ?""", (event,))
        self.observe("event entrants", """
            SELECT EntrantID, Name, EntryOrder, GroupNumber, Seed, Placement, StaffTiebreak FROM TournamentEntrants
            WHERE TournamentID = ? ORDER BY EntrantID""", (event,), {"EntrantID": "entrant"})
        self.observe("event matches", """
            SELECT MatchID, Stage, GroupNumber, RoundNumber, BracketSlot, Entrant1ID, Entrant2ID, Entrant1Wins, Entrant2Wins,
                   WinnerEntrantID, Status, TimeCalledAt FROM TournamentMatches WHERE TournamentID = ?
            ORDER BY Stage, GroupNumber, RoundNumber, BracketSlot""", (event,),
                     {"MatchID": "match", "Entrant1ID": "entrant", "Entrant2ID": "entrant", "WinnerEntrantID": "entrant"})
        self.observe("event games", "SELECT MatchID, GameID FROM TournamentGames WHERE TournamentID = ?", (event,),
                     {"MatchID": "match", "GameID": "game"})
        self.observe("event standings", """
            SELECT TeamID, PlayerID, DeckID, Placement FROM TournamentStandings WHERE TournamentID = ?
            ORDER BY Placement, PlayerID""", (event,), {"PlayerID": "player", "DeckID": "deck"})
        self.call("DELETE", f"/api/events/entrants/{entrants[2]}", expect=(200, 400))
        self.call("DELETE", f"/api/events/{event}")
        self.observe("deleted event", "SELECT Status FROM Tournaments WHERE TournamentID = ?", (event,))
        self.event_id, self.game_duel = event, duel

    def event_corrections(self):
        """Staff drop someone from a round robin, bring them back, and set a match's result by hand."""
        _, resp = self.call("POST", "/api/events", json={"name": self.name("Corrections"), "gameFormatId": self.duel,
                                                         "startDate": dt.date.today().isoformat(), "bestOf": 3, "groupCount": 1, "playoffSize": 0})
        event = resp.get("tournamentId")
        for i in range(3):
            self.call("POST", f"/api/events/{event}/entrants", json={"players": [{"playerId": self.players[i], "deckId": self.decks[i]}]})
        self.call("POST", f"/api/events/{event}/start")
        gone, *others = [r["EntrantID"] for r in self.q(
            "SELECT EntrantID FROM TournamentEntrants WHERE TournamentID = ? ORDER BY EntryOrder", (event,))]

        def matches() -> dict:
            return {frozenset((m["Entrant1ID"], m["Entrant2ID"])): m for m in self.q("""
                SELECT MatchID, Entrant1ID, Entrant2ID, Entrant1Wins, Entrant2Wins, WinnerEntrantID, Status, StaffEntrant1Wins
                FROM TournamentMatches WHERE TournamentID = ? AND Status <> 'Bye'""", (event,))}

        def event_status() -> str:
            return self.one("SELECT Status FROM Tournaments WHERE TournamentID = ?", (event,))

        self.call("POST", f"/api/events/entrants/{gone}/drop", json={"dropped": True})
        after = matches()
        self.check("a drop loses their unfinished matches", all(after[frozenset((gone, o))]["WinnerEntrantID"] == o for o in others), after)
        self.check("a drop leaves the others' match open", after[frozenset(others)]["Status"] == "Open", after)

        match = after[frozenset(others)]
        result = f"/api/events/matches/{match['MatchID']}/result"
        self.call("POST", result, json={"entrant1Wins": 2, "entrant2Wins": 2}, expect=(400,))
        self.call("POST", result, json={"entrant1Wins": 1, "entrant2Wins": 2})
        saved = matches()[frozenset(others)]
        self.check("staff's result is saved", (saved["Entrant1Wins"], saved["Entrant2Wins"], saved["WinnerEntrantID"], saved["Status"])
                   == (1, 2, match["Entrant2ID"], "Complete"), saved)
        self.check("the last result finishes the event", event_status() == "Complete")
        menu = f"/events/{event}/matches/{match['MatchID']}"
        staff = {"access_token": self.admin_token}
        page = requests.get(self.base_url + menu, cookies=staff, timeout=60)
        self.check("the matchup menu shows staff's result", page.status_code == 200 and "won 2–1 · set by staff" in page.text, page.text)
        self.check("the matchup menu needs a sign-in", requests.get(self.base_url + menu, timeout=60).status_code == 401)
        self.check("the matchup menu needs a match of that event",
                   requests.get(f"{self.base_url}/events/{event}/matches/0", cookies=staff, timeout=60).status_code == 404)
        edits = [f"#match-{match['MatchID']}" in requests.get(f"{self.base_url}/events/{event}", cookies=c, timeout=60).text for c in (staff, {})]
        self.check("only staff can edit from the live page", edits == [True, False], edits)
        self.call("GET", f"/api/events/{event}")
        self.call("POST", f"/api/events/entrants/{gone}/drop", json={"dropped": False})
        self.check("bringing them back reopens the event and their matches",
                   (event_status(), sum(m["Status"] == "Open" for m in matches().values())) == ("Live", 2), matches())
        self.call("DELETE", result)
        self.check("taking the result back reopens its match", matches()[frozenset(others)]["Status"] == "Open")
        self.call("DELETE", f"/api/events/{event}")

    # ── cleanup ───────────────────────────────────────────────────────
    def cleanup(self, tag_prefix: str):
        like = tag_prefix + "%"
        games = {gid for (kind, gid) in self.labels if kind == "game"} | {r["GameID"] for r in self.q(
            "SELECT gd.GameID FROM GameDetails gd JOIN Players p ON p.PlayerID = gd.PlayerID "
            "WHERE p.PlayerName LIKE ? GROUP BY gd.GameID", (like,))}
        for game_id in sorted(games):
            requests.delete(f"{self.base_url}/api/games/{game_id}", timeout=60,
                            headers={"Authorization": f"Bearer {self.admin_token}"})
            self.q("DELETE FROM DeletedGames WHERE GameID = ?", (game_id,))
        for table, key in (("TournamentStandings", "TournamentID"), ("TournamentGames", "TournamentID"),
                           ("TournamentMatches", "TournamentID")):
            self.q(f"DELETE FROM {table} WHERE {key} IN (SELECT TournamentID FROM Tournaments WHERE Name LIKE ?)", (like,))
        self.q("DELETE FROM TournamentEntrantPlayers WHERE EntrantID IN (SELECT e.EntrantID FROM TournamentEntrants e "
               "JOIN Tournaments t ON t.TournamentID = e.TournamentID WHERE t.Name LIKE ?)", (like,))
        self.q("DELETE FROM TournamentEntrants WHERE TournamentID IN (SELECT TournamentID FROM Tournaments WHERE Name LIKE ?)", (like,))
        self.q("DELETE FROM Tournaments WHERE Name LIKE ?", (like,))
        self.q("DELETE FROM DeviceAuthSessions WHERE PlayerID IN (SELECT PlayerID FROM Players WHERE PlayerName LIKE ?)", (like,))
        for s in getattr(self, "sessions", []):
            if s:
                self.q("DELETE FROM DeviceAuthSessions WHERE SessionID = ?", (s,))
        self.q("DELETE FROM MergedDecks WHERE SourceDeckName LIKE ?", (like,))
        self.q("DELETE FROM Decks WHERE Name LIKE ?", (like,))
        self.q("DELETE FROM APIUsers WHERE Username LIKE ?", (like,))
        self.q("DELETE FROM Players WHERE PlayerName LIKE ?", (like,))
        self.q("DELETE FROM DamageTypes WHERE TypeName LIKE ?", (like,))
        self.q("DELETE FROM DeathMessages WHERE DeathMessage LIKE ?", (like,))
        self.q("DELETE FROM EliminationMethodCards WHERE EliminationMethodID IN "
               "(SELECT EliminationMethodID FROM EliminationMethods WHERE EliminationMethod LIKE ?)", (like,))
        self.q("DELETE FROM EliminationMethods WHERE EliminationMethod LIKE ?", (like,))
        self.q("DELETE FROM GameFormatLayouts WHERE GameFormatID IN (SELECT GameFormatID FROM GameFormats WHERE GameFormatName LIKE ?)", (like,))
        self.q("DELETE FROM GameFormats WHERE GameFormatName LIKE ?", (like,))
        self.q("DELETE FROM GameLayouts WHERE LayoutName LIKE ? OR LayoutKey LIKE ?", (like, like))

    def leftovers(self, tag_prefix: str) -> dict:
        like = tag_prefix + "%"
        checks = {"Players": "PlayerName", "Decks": "Name", "APIUsers": "Username", "Tournaments": "Name",
                  "GameFormats": "GameFormatName", "GameLayouts": "LayoutName", "DamageTypes": "TypeName",
                  "DeathMessages": "DeathMessage", "EliminationMethods": "EliminationMethod", "MergedDecks": "SourceDeckName"}
        return {t: n for t, c in checks.items() if (n := self.one(f"SELECT COUNT(*) AS n FROM {t} WHERE {c} LIKE ?", (like,)))}


def main():
    ap = argparse.ArgumentParser(description="Drive the LGS's write paths with throwaway rows and check them.")
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--as-user", required=True, help="an admin's APIUsers username")
    ap.add_argument("--json-out", help="write the observed state here, for diffing two runs")
    ap.add_argument("--keep", action="store_true", help="leave this run's rows in place")
    ap.add_argument("--cleanup", action="store_true", help=f"only remove rows left by earlier runs ({PREFIX}*)")
    args = ap.parse_args()

    smoke = Smoke(args.base_url, args.as_user)
    print(f"database {smoke.db.database}, tag {smoke.tag}")
    if args.cleanup:
        smoke.cleanup(PREFIX)
        print("leftovers:", smoke.leftovers(PREFIX) or "none")
        return
    try:
        smoke.lookups()
        smoke.players_and_decks()
        smoke.tablet_game()
        smoke.one_shot_game()
        smoke.imported_game()
        smoke.stats_reads()
        smoke.delete_game()
        smoke.merge_decks()
        smoke.lookups_crud()
        smoke.formats_and_layouts()
        smoke.users_and_devices()
        smoke.event()
        smoke.event_corrections()
        smoke.finished_later()
    except Exception as exc:
        smoke.check(f"scenario raised {type(exc).__name__}", False, exc)
        import traceback
        traceback.print_exc()
    finally:
        if not args.keep:
            smoke.cleanup(smoke.tag)
            left = smoke.leftovers(smoke.tag)
            smoke.check("cleanup removed everything", not left, left)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(smoke.observed, indent=1, sort_keys=True, ensure_ascii=False, default=str) + "\n",
                                       encoding="utf-8")
    print(f"\n{smoke.passed} passed, {smoke.failed} failed")
    sys.exit(1 if smoke.failed else 0)


if __name__ == "__main__":
    main()
