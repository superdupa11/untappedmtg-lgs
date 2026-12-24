import API.handlers.repo.lookups as lookups
import API.handlers.sql_handler as sql
from fastapi.exceptions import HTTPException



class DeathMessage():
    def __init__(self, death_message:str = '', friendly:bool = False) -> None:
        self.death_message = death_message
        self.friendly = bool(friendly)

    async def create_message(self):
        death_message_id = await lookups.insert_death_message(self.death_message, self.friendly)
        if death_message_id is None:
            return False
        self.death_message_id = death_message_id
        return True

    async def patch_message(self, death_message_id: int, update_dict: dict):
        return await lookups.patch_death_message(death_message_id, update_dict)

    async def delete_message(self, death_message_id: int):
        try:
            rows = await sql.select("SELECT d.DeathMessageID FROM DeathMessages d WHERE d.DeathMessageID = ?",
                                    headers=['deathMessageId'], params=(death_message_id,))
            if len(rows) == 0:
                raise HTTPException(404, f"DELETE /death_message/{death_message_id} - Error=Message Not Found")
            if await lookups.delete_death_message(death_message_id):
                return True
        except HTTPException as exc:
            raise exc
        except Exception as exc:
            raise HTTPException(400, f"DELETE /death_message/{death_message_id} - Error={exc}")
