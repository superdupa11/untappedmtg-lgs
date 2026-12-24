import API.handlers.repo.lookups as lookups


class EliminationMethod():
    def __init__(self, elimination_method_id: int = None):
        self.elimination_method_id = elimination_method_id

    async def create_elimination_method(self, elimination_method: str, has_card_reference: bool):
        elimination_method_id = await lookups.insert_elimination_method(elimination_method, has_card_reference)
        if elimination_method_id is None:
            raise Exception("Unable to add Elimination Method")
        self.elimination_method_id = elimination_method_id
        return True

    async def patch_elimination_method(self, update_dict: dict):
        return await lookups.patch_elimination_method(self.elimination_method_id, update_dict)

    async def delete_elimination_method(self):
        return await lookups.delete_elimination_method(self.elimination_method_id)

    async def create_elimination_method_card(self, scryfall_oracle_id: str):
        if not await lookups.insert_elimination_method_card(self.elimination_method_id, scryfall_oracle_id):
            raise Exception("Unable to add Elimination Method Card")
        return True

    async def delete_elimination_method_card(self, elimination_method_card_id: int):
        return await lookups.delete_elimination_method_card(elimination_method_card_id)
