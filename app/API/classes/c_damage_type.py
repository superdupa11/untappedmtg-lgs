import API.handlers.repo.lookups as lookups


class DamageType():
    def __init__(self, damage_type_id:int = None):
        self.damage_type_id = damage_type_id

    async def create_damage_type(self, type_name:str, description:str):
        damage_type_id = await lookups.insert_damage_type(type_name, description)
        if damage_type_id is None:
            raise Exception("Unable to add Damage Type")
        self.damage_type_id = damage_type_id
        return True

    async def patch_damage_type(self, update_dict: dict):
        return await lookups.patch_damage_type(self.damage_type_id, update_dict)

    async def delete_damage_type(self):
        return await lookups.delete_damage_type(self.damage_type_id)
