import json
import API.handlers.repo.formats as formats_repo


def _json(value) -> str | None:
    return None if value is None else json.dumps(value)


class GameLayout():
    def __init__(self, game_layout_id: int = None):
        self.game_layout_id = game_layout_id

    async def create_game_layout(self, layout_key: str, layout_name: str,
                                  default_player_count: int, default_starting_life: int,
                                  default_has_teams: bool = False, components: list = None,
                                  shared_team_resources: bool = False, phone_components: list = None):
        layout_id = await formats_repo.insert_game_layout(
            layout_key, layout_name, default_player_count, default_starting_life, default_has_teams,
            _json(components), shared_team_resources, _json(phone_components))
        if layout_id is None:
            raise Exception("Unable to add Game Layout")
        self.game_layout_id = layout_id
        return True

    async def update_game_layout(self, layout_key: str, layout_name: str,
                                  default_player_count: int, default_starting_life: int,
                                  default_has_teams: bool = False, components: list = None,
                                  shared_team_resources: bool = False, set_phone_components: bool = False,
                                  phone_components: list = None):
        """With set_phone_components False the layout keeps its phone version; with True it's
        replaced by phone_components, and None clears it."""
        return await formats_repo.update_game_layout(
            self.game_layout_id, layout_key, layout_name, default_player_count, default_starting_life,
            default_has_teams, _json(components), shared_team_resources, _json(phone_components), set_phone_components)

    async def delete_game_layout(self):
        return await formats_repo.delete_game_layout(self.game_layout_id)
