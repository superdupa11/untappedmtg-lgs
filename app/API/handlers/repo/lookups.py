"""Damage types, death messages, elimination methods and their cards, and the Scryfall card and
print caches."""
import API.handlers.db as db
import API.handlers.sql_handler as sql
from API.handlers.repo.common import PATCH_UPDATOR, STATS_CREATOR, as_bool, clip, patch


# ── Damage types ─────────────────────────────────────────────────────

async def insert_damage_type(type_name: str, description: str = None) -> int | None:
    """MTG_Stats_Insert_DamageType."""
    return await sql.insert_returning_id(
        'DamageTypes', {'TypeName': clip(255)(type_name), 'Description': clip(255)(description),
                        'CreatorID': STATS_CREATOR, 'UpdatorID': STATS_CREATOR},
        'DamageTypeID', now_columns=['CreateDate', 'UpdateDate'])


async def patch_damage_type(damage_type_id: int, changes: dict, updator: str = None) -> bool:
    """MTG_Stats_Patch_DamageType."""
    return await patch('DamageTypes', 'DamageTypeID', damage_type_id, changes,
                       {'typename': ('TypeName', clip(255)), 'description': ('Description', clip(255))},
                       stamp={'UpdateDate': None, 'UpdatorID': updator or PATCH_UPDATOR})


async def delete_damage_type(damage_type_id: int) -> bool:
    """MTG_Stats_Delete_DamageType."""
    return await sql.execute_ok("DELETE FROM DamageTypes WHERE DamageTypeID = ?", (damage_type_id,))


# ── Death messages ───────────────────────────────────────────────────

async def insert_death_message(message: str, friendly: bool = False) -> int | None:
    """MTG_Stats_Insert_DeathMessage."""
    return await sql.insert_returning_id(
        'DeathMessages', {'DeathMessage': clip(255)(message), 'Friendly': as_bool(friendly),
                          'CreatorID': STATS_CREATOR, 'UpdatorID': STATS_CREATOR},
        'DeathMessageID', now_columns=['CreateDate', 'UpdateDate'])


async def patch_death_message(death_message_id: int, changes: dict, updator: str = None) -> bool:
    """MTG_Stats_Patch_DeathMessage."""
    return await patch('DeathMessages', 'DeathMessageID', death_message_id, changes,
                       {'deathmessage': ('DeathMessage', clip(100)), 'friendly': ('Friendly', as_bool)},
                       stamp={'UpdateDate': None, 'UpdatorID': updator or PATCH_UPDATOR})


async def delete_death_message(death_message_id: int) -> bool:
    """MTG_Stats_Delete_DeathMessage."""
    return await sql.execute_ok("DELETE FROM DeathMessages WHERE DeathMessageID = ?", (death_message_id,))


# ── Elimination methods ──────────────────────────────────────────────

async def insert_elimination_method(name: str, has_card_reference: bool) -> int | None:
    """MTG_Stats_Insert_EliminationMethod."""
    return await sql.insert_returning_id(
        'EliminationMethods', {'EliminationMethod': clip(50)(name), 'HasCardReference': as_bool(has_card_reference)},
        'EliminationMethodID')


async def patch_elimination_method(elimination_method_id: int, changes: dict) -> bool:
    """MTG_Stats_Patch_EliminationMethod (no UpdateDate/UpdatorID on this table)."""
    return await patch('EliminationMethods', 'EliminationMethodID', elimination_method_id, changes,
                       {'eliminationmethod': ('EliminationMethod', clip(50)),
                        'hascardreference': ('HasCardReference', as_bool)})


async def delete_elimination_method(elimination_method_id: int) -> bool:
    """MTG_Stats_Delete_EliminationMethod."""
    return await sql.execute_ok("DELETE FROM EliminationMethods WHERE EliminationMethodID = ?", (elimination_method_id,))


async def insert_elimination_method_card(elimination_method_id: int, scryfall_oracle_id: str) -> bool:
    """MTG_Stats_Insert_EliminationMethodCard."""
    return await sql.execute_ok(
        "INSERT INTO EliminationMethodCards (ScryfallOracleID, EliminationMethodID) VALUES (?, ?)",
        (scryfall_oracle_id, elimination_method_id))


async def delete_elimination_method_card(elimination_method_card_id: int) -> bool:
    """MTG_Stats_Delete_EliminationMethodCard."""
    return await sql.execute_ok("DELETE FROM EliminationMethodCards WHERE EliminationMethodCardID = ?",
                                (elimination_method_card_id,))


# ── Scryfall caches ──────────────────────────────────────────────────

async def insert_scryfall_card(scryfall_oracle_id: str, card_name: str) -> bool:
    """MTG_Stats_Insert_ScryfallCard: adds the card unless its oracle ID is already there."""
    try:
        async with db.transaction() as crsr:
            await crsr.execute("SELECT 1 FROM ScryfallCards WHERE ScryfallOracleID = ?", (scryfall_oracle_id,))
            if await crsr.fetchone() is None:
                await crsr.execute(
                    "INSERT INTO ScryfallCards (ScryfallOracleID, CardName, UpdatedDate) VALUES (?, ?, CURRENT_TIMESTAMP)",
                    (scryfall_oracle_id, clip(255)(card_name)))
        return True
    except Exception as exc:
        sql.logger.error(f"Insert ScryfallCard | ScryfallOracleID={scryfall_oracle_id} | Message: {exc}")
        return False


async def select_print_cache(card_name: str) -> list[dict]:
    """MTG_Stats_Select_ScryfallPrintCache."""
    return await sql.select("SELECT PrintsJson, TypeLine, UpdatedDate FROM ScryfallPrintCache WHERE CardName = ?",
                            headers=['printsJson', 'typeLine', 'updatedDate'], params=(card_name,))


async def upsert_print_cache(card_name: str, prints_json: str, type_line: str = None) -> bool:
    """MTG_Stats_Upsert_ScryfallPrintCache."""
    return await sql.execute_ok(
        db.upsert_sql('ScryfallPrintCache', ['CardName'], ['PrintsJson', 'TypeLine'], now_columns=['UpdatedDate']),
        (card_name, prints_json, clip(255)(type_line)))
