from pydantic import BaseModel


## Print Cache Helpers (shared by the live /scryfall-cache/prints lookup and the
## bulk-data ingestion path so both produce identically-shaped cached print records)
def trim_print(card: dict) -> dict:
    trimmed = {
        "id": card.get("id"),
        "set": card.get("set"),
        "setName": card.get("set_name"),
        "collectorNumber": card.get("collector_number"),
        "releasedAt": card.get("released_at"),
        # Scryfall's own finish list for this exact printing (e.g. ["nonfoil"] for a print with
        # no foil version) - lets a print picker only offer finishes that actually exist instead
        # of always showing Normal/Foil/Etched regardless of what Scryfall says is real.
        "finishes": card.get("finishes") or [],
        # Special foil treatments (e.g. "embossed", "surgefoil", "serialized") ride on top of a
        # regular finish rather than being their own finish value - Scryfall reports the same
        # "foil" finish for a $50 foil and an $800 embossed foil of the same card, so this is
        # needed separately for the UI to tell those printings apart.
        "promoTypes": card.get("promo_types") or [],
    }
    if "image_uris" in card:
        trimmed["imageUris"] = {
            "png": card["image_uris"].get("png"),
            "large": card["image_uris"].get("large"),
        }
    elif "card_faces" in card:
        trimmed["cardFaces"] = [
            {"imageUris": {
                "png": face.get("image_uris", {}).get("png"),
                "large": face.get("image_uris", {}).get("large"),
            }}
            for face in card["card_faces"]
        ]
    return trimmed


class ScryfallAddByOracleId(BaseModel):
    oracleId: str


class ScryfallAddByName(BaseModel):
    cardName: str


class ScryfallInfo(BaseModel):
    id: str
    name: str
    colors: list[str]
    colorIdentity: list[str]
    manaCost: str
    cmc: float
    oracleText: str

    def export_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "colors": self.colors,
            "colorIdentity": self.colorIdentity,
            "manaCost": self.manaCost,
            "cmc": self.cmc,
            "oracleText": self.oracleText
            }