import API.handlers.repo.formats as formats_repo


class GameFormat():
    def __init__(self, game_format_id:int = None):
        self.game_format_id = game_format_id

    async def create_game_format(self, game_format: str, format_code: str, game_layout_id: int,
                                   starting_life: int, commander_damage: bool,
                                   rules_description: str = None, max_commander_damage: int = None,
                                   has_poison_counters: bool = False, max_poison_counters: int = None,
                                   scryfall_format_code: str = None):
        game_format_id = await formats_repo.insert_game_format(
            game_format, format_code, game_layout_id, starting_life, commander_damage, rules_description,
            max_commander_damage, has_poison_counters, max_poison_counters, scryfall_format_code)
        if game_format_id is None:
            raise Exception("Unable to add Game Format")
        self.game_format_id = game_format_id
        return True

    async def patch_game_format(self, update_dict: dict):
        # -1 has always meant "leave this number unchanged".
        changes = {k: v for k, v in update_dict.items() if not (type(v) == int and v == -1)}
        return await formats_repo.patch_game_format(self.game_format_id, changes)

    async def set_game_format_layouts(self, layouts: list[dict]):
        """Replaces the extra layouts this format can be played on. Each item is
        {'gameLayoutId': int, 'startingLife': int | None}; the default layout is skipped."""
        return await formats_repo.set_game_format_layouts(self.game_format_id, layouts)

    async def delete_game_format(self):
        return await formats_repo.delete_game_format(self.game_format_id)
