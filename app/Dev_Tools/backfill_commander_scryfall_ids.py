"""One-time backfill: identify the exact Scryfall print behind each legacy deck's commander image.

Decks created before CommanderImageURL/CommanderImageScryfallID existed only have their cropped
deckid_{id}.png (deckid_{id}_2.png for a Partner) on disk, so Central gets no
commanderImageScryfallId for them. For each such deck/slot this resolves the commander name via
Scryfall's fuzzy lookup, pulls every print of that card, re-crops each print the same way
fetch_commander_image() does (both normal and planeswalker boxes, plus Scryfall's art_crop), and
picks the print whose crop best matches the saved image. Matches are written through
MTG_Stats_Patch_Deck, which bumps UpdateDate so the normal Central delta sync picks them up.

Dry run by default. Run from the repo root:
    .venv/bin/python app/Dev_Tools/backfill_commander_scryfall_ids.py --images-dir /path/to/App_Files/Images
    .venv/bin/python app/Dev_Tools/backfill_commander_scryfall_ids.py --images-dir ... --deck-id 2
    .venv/bin/python app/Dev_Tools/backfill_commander_scryfall_ids.py --images-dir ... --apply
"""
import argparse
import asyncio
import csv
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import requests
from PIL import Image, ImageFilter

import API.handlers.sql_handler as sql
from API.classes.c_deck import Deck
from API.routers.decks import commander_crop_box
from API.routers.scryfall import BASE_URL, HEADERS, fetch_all_scryfall_pages, scryfall_get

COMPARE_SIZE = (48, 36)
DOWNLOAD_CONCURRENCY = 8
DOWNLOAD_TIMEOUT = 20
SKIP_LAYOUTS = {"art_series", "token", "double_faced_token", "emblem"}
REPORT_DIR = "./app/App_Files/Exports"


def _fingerprint(img: Image.Image) -> list[int]:
    """Small blurred RGB thumbnail - tolerant of the few-pixel offsets between crops made from
    different source sizes (png vs large vs normal) or older versions of the crop math."""
    small = img.convert("RGB").filter(ImageFilter.GaussianBlur(2)).resize(COMPARE_SIZE, Image.LANCZOS)
    return list(small.tobytes())


def _distance(a: list[int], b: list[int]) -> float:
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def _print_images(card: dict) -> dict | None:
    if card.get("image_uris"):
        return card["image_uris"]
    faces = card.get("card_faces") or []
    return faces[0].get("image_uris") if faces else None


def _download(url: str) -> Image.Image | None:
    try:
        response = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=DOWNLOAD_TIMEOUT)
        response.raise_for_status()
        return Image.open(BytesIO(response.content))
    except Exception as exc:
        print(f"    ! download failed {url}: {exc}")
        return None


def _score_print(target: list[int], card: dict) -> float | None:
    """Best (lowest) distance across the ways this print could have produced the saved crop."""
    images = _print_images(card)
    if not images:
        return None
    scores = []
    full = _download(images.get("png") or images.get("large") or images.get("normal"))
    if full is not None:
        for planeswalker in (False, True):
            scores.append(_distance(target, _fingerprint(full.crop(commander_crop_box(*full.size, planeswalker)))))
    if images.get("art_crop"):
        art = _download(images["art_crop"])
        if art is not None:
            scores.append(_distance(target, _fingerprint(art)))
    return min(scores) if scores else None


async def _resolve_prints(name: str) -> tuple[str | None, list[dict]]:
    response = await scryfall_get(f"{BASE_URL}/cards/named", params={"fuzzy": name})
    if response.status_code != 200:
        return None, []
    oracle_name = response.json()["name"]
    query = f'!"{oracle_name}" include:extras unique:prints'
    url = requests.Request("GET", f"{BASE_URL}/cards/search", params={"q": query}).prepare().url
    try:
        prints = await fetch_all_scryfall_pages(url)
    except LookupError:
        return oracle_name, []
    return oracle_name, [p for p in prints if p.get("layout") not in SKIP_LAYOUTS]


async def _match(image_path: str, name: str, threshold: float, margin: float, pool: ThreadPoolExecutor) -> dict:
    result = {"status": "", "oracleName": "", "score": "", "runnerUp": "", "scryfallId": "",
              "set": "", "artist": "", "imageUrl": "", "candidates": 0}
    oracle_name, prints = await _resolve_prints(name)
    result["oracleName"] = oracle_name or ""
    result["candidates"] = len(prints)
    if not oracle_name:
        result["status"] = "NO_CARD"
        return result
    if not prints:
        result["status"] = "NO_PRINTS"
        return result

    target = _fingerprint(Image.open(image_path))
    loop = asyncio.get_running_loop()
    scores = await asyncio.gather(*(loop.run_in_executor(pool, _score_print, target, p) for p in prints))
    scored = sorted(((s, p) for s, p in zip(scores, prints) if s is not None), key=lambda sp: sp[0])
    if not scored:
        result["status"] = "NO_MATCH"
        return result

    best_score, best = scored[0]
    # Reprints sharing an illustration_id are the same artwork, so they shouldn't count against
    # the margin - only the nearest *different* artwork makes a match ambiguous.
    best_art = best.get("illustration_id") or best["id"]
    runner_up = next((s for s, p in scored[1:] if (p.get("illustration_id") or p["id"]) != best_art), None)

    images = _print_images(best) or {}
    result.update({
        "score": round(best_score, 2),
        "runnerUp": round(runner_up, 2) if runner_up is not None else "",
        "scryfallId": best["id"].lower(),
        "set": best.get("set", ""),
        "artist": best.get("artist") or (best.get("card_faces") or [{}])[0].get("artist", ""),
        "imageUrl": images.get("png") or images.get("large") or "",
    })
    if best_score > threshold:
        result["status"] = "NO_MATCH"
    elif runner_up is not None and best_score > runner_up * margin:
        result["status"] = "AMBIGUOUS"
    else:
        result["status"] = "MATCHED"
    return result


async def main(args):
    await sql.init_pool()
    try:
        where = f"AND d.DeckID = {int(args.deck_id)}" if args.deck_id else ""
        decks = await sql.select(
            f"""SELECT d.DeckID, d.Name, d.CommanderImageScryfallID, d.Commander2Name, d.Commander2ImageScryfallID
                FROM Decks d
                WHERE (d.CommanderImageScryfallID IS NULL OR (d.Commander2Name IS NOT NULL AND d.Commander2ImageScryfallID IS NULL))
                {where}
                ORDER BY d.DeckID""",
            headers=["deckId", "name", "scryfallId", "name2", "scryfallId2"],
        )
        print(f"{len(decks)} deck(s) missing a commander Scryfall ID | images: {args.images_dir} | "
              f"{'APPLY' if args.apply else 'DRY RUN'}\n")

        rows = []
        counts: dict[str, int] = {}
        with ThreadPoolExecutor(DOWNLOAD_CONCURRENCY) as pool:
            for deck in decks:
                slots = []
                if not deck["scryfallId"]:
                    slots.append((1, deck["name"], f"deckid_{deck['deckId']}.png", "commander"))
                if deck["name2"] and not deck["scryfallId2"]:
                    slots.append((2, deck["name2"], f"deckid_{deck['deckId']}_2.png", "commander2"))
                for slot, name, filename, prefix in slots:
                    image_path = os.path.join(args.images_dir, filename)
                    if not os.path.isfile(image_path):
                        result = {"status": "NO_IMAGE"}
                    else:
                        result = await _match(image_path, name, args.threshold, args.margin, pool)

                    applied = False
                    if args.apply and result["status"] == "MATCHED":
                        applied = await Deck(deck["deckId"]).patch_deck(deck["deckId"], {
                            f"{prefix}ImageURL": result["imageUrl"],
                            f"{prefix}ImageScryfallID": result["scryfallId"],
                            f"{prefix}Artist": result["artist"],
                            f"{prefix}SetCode": result["set"],
                        })

                    counts[result["status"]] = counts.get(result["status"], 0) + 1
                    print(f"[{result['status']:<10}] deck {deck['deckId']:>5} slot {slot} | {name}"
                          + (f" -> {result['oracleName']} | {result['set']} / {result['artist']} | "
                             f"score {result['score']} (next art {result['runnerUp'] or '-'}) | {result['candidates']} prints"
                             if result.get("scryfallId") else "")
                          + (" | WRITTEN" if applied else ""))
                    rows.append({"deckId": deck["deckId"], "slot": slot, "deckName": name, **result,
                                 "applied": applied})

        os.makedirs(REPORT_DIR, exist_ok=True)
        report = os.path.join(REPORT_DIR, f"commander_scryfall_backfill_{datetime.now():%Y%m%d_%H%M%S}.csv")
        fields = ["deckId", "slot", "deckName", "status", "oracleName", "score", "runnerUp", "scryfallId",
                  "set", "artist", "imageUrl", "candidates", "applied"]
        with open(report, "w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nSummary: {counts}\nReport: {report}")
    finally:
        await sql.close_pool()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Write MATCHED results to the DB (default: dry run)")
    parser.add_argument("--deck-id", type=int, help="Only process this deck")
    parser.add_argument("--images-dir", default="./app/App_Files/Images", help="Folder holding deckid_*.png")
    parser.add_argument("--threshold", type=float, default=30.0, help="Max distance (0-255) to accept a match")
    parser.add_argument("--margin", type=float, default=0.75,
                        help="Best score must be <= margin x the nearest different artwork's score")
    asyncio.run(main(parser.parse_args()))
