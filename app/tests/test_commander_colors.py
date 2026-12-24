"""The Color Identity dropdown on the deck forms follows both commanders (static/commander-colors.js).
The script runs in Node, so those tests are skipped on a machine without it."""
import json
import re
import shutil
import subprocess
import unittest
from unittest.mock import AsyncMock, patch

from starlette.requests import Request

from Web.routers import home

SCRIPT = home._WEB_DIR / "static" / "commander-colors.js"
CODES = ["W", "U", "B", "G", "WB", "UG", "WUB", "WUBG", "C"]

HARNESS = """
const CARDS = { doctor: ["U"], turlough: ["W", "B"], thrasios: ["G", "U"], karn: [] };
const TYMNA = ["W", "B"], THRASIOS = ["G", "U"];
const codes = %s;
const identities = codes.map((identityCode, i) => ({ identityId: i + 1, identityCode }));
function form(start, saved, lookup) {
    let onChange;
    const select = { value: start ? codes.indexOf(start) + 1 : "", addEventListener: (_, f) => { onChange = f; } };
    const note = { style: {}, textContent: "" };
    const colors = commanderColors({ identities, select, note, saved,
        lookup: lookup || (async id => { if (!(id in CARDS)) throw new Error("404"); return CARDS[id]; }) });
    return { colors, note, code: () => codes[select.value - 1] || "",
             byHand: code => { select.value = codes.indexOf(code) + 1; onChange(); } };
}
const PAIR = { 1: { scryfallId: "doctor" }, 2: { scryfallId: "turlough" } };
(async () => { const out = await (async () => { %s })(); console.log(JSON.stringify(out)); })();
"""


@unittest.skipUnless(shutil.which("node"), "needs Node")
class CommanderColors(unittest.TestCase):
    def run_js(self, body):
        code = SCRIPT.read_text() + HARNESS % (json.dumps(CODES), body)
        done = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_picking_both_on_a_new_deck_combines_them(self):
        self.assertEqual(self.run_js("""const f = form("");
            await f.colors.pick(1, TYMNA); const one = f.code();
            await f.colors.pick(2, THRASIOS); return [one, f.code()];"""), ["WB", "WUBG"])

    def test_changing_the_partner_keeps_the_saved_commanders_colors(self):
        self.assertEqual(self.run_js("""const f = form("WUB", PAIR);
            await f.colors.pick(2, TYMNA); return f.code();"""), "WUB")

    def test_changing_the_commander_keeps_the_saved_partners_colors(self):
        self.assertEqual(self.run_js("""const f = form("WUB", PAIR);
            await f.colors.pick(1, THRASIOS); return f.code();"""), "WUBG")

    def test_adding_a_partner_to_a_saved_deck(self):
        self.assertEqual(self.run_js("""const f = form("U", { 1: PAIR[1] });
            await f.colors.pick(2, TYMNA); return f.code();"""), "WUB")

    def test_removing_the_saved_partner_takes_its_colors_off(self):
        self.assertEqual(self.run_js("""const f = form("WUB", PAIR);
            const id = await f.colors.removeSavedPartner(); return [codes[id - 1], f.code()];"""), ["U", "U"])

    def test_removing_the_partner_saves_the_saved_commander_not_an_unsaved_pick(self):
        self.assertEqual(self.run_js("""const f = form("WUB", PAIR); await f.colors.pick(1, THRASIOS);
            const id = await f.colors.removeSavedPartner(); return [codes[id - 1], f.code()];"""), ["U", "UG"])

    def test_clearing_a_pick_goes_back_to_what_was_saved(self):
        self.assertEqual(self.run_js("""const f = form("WUB", PAIR); await f.colors.pick(1, THRASIOS);
            await f.colors.unpick(1); return f.code();"""), "WUB")

    def test_colorless_commander(self):
        self.assertEqual(self.run_js("""const f = form(""); await f.colors.pick(1, []); return f.code();"""), "C")

    def test_opening_the_page_or_clearing_an_empty_search_leaves_a_manual_choice(self):
        self.assertEqual(self.run_js("""const f = form("G", PAIR); await f.colors.settle(); const opened = f.code();
            f.byHand("W"); await f.colors.unpick(2); return [opened, f.code()];"""), ["G", "W"])

    def test_a_manual_choice_beats_a_lookup_still_running(self):
        self.assertEqual(self.run_js("""let done; const f = form("WUB", PAIR, () => new Promise(r => { done = r; }));
            const p = f.colors.pick(1, TYMNA); f.byHand("G"); done(["U"]); await p; return f.code();"""), "G")

    def test_settle_waits_for_the_lookup(self):
        self.assertEqual(self.run_js("""const f = form("U", { 1: PAIR[1] },
                () => new Promise(r => setTimeout(() => r(["U"]), 30)));
            f.colors.pick(2, TYMNA); return [await f.colors.settle(), f.code()];"""), [True, "WUB"])

    def test_an_unknown_commander_warns_and_changes_nothing(self):
        for saved in ("null", '"gone"'):
            with self.subTest(saved=saved):
                self.assertEqual(self.run_js("""const f = form("WUB", { 1: { scryfallId: %s } });
                    await f.colors.pick(2, THRASIOS);
                    return [f.code(), f.note.style.display, await f.colors.settle(), await f.colors.settle()];"""
                    % saved), ["WUB", "block", False, True])

    def test_a_manual_choice_after_a_failed_lookup_can_be_saved_at_once(self):
        self.assertEqual(self.run_js("""const f = form("WUB", { 1: { scryfallId: null } });
            await f.colors.pick(2, THRASIOS); f.byHand("WUBG");
            return [f.code(), f.note.style.display, await f.colors.settle()];"""), ["WUBG", "none", True])


class EditPage(unittest.IsolatedAsyncioTestCase):
    async def test_edit_page_knows_the_saved_commanders(self):
        deck = {"deckId": 7, "name": "The Second Doctor", "ownerId": 1, "active": True}
        full = {**deck, "commander2Name": "Vislor Turlough", "commander2ImageUrl": "https://x/y.jpg",
                "commanderImageScryfallId": "id-one", "commander2ImageScryfallId": "id-two"}
        request = Request({"type": "http", "method": "GET", "path": "/decks/7/edit", "headers": [], "query_string": b"",
                           "server": ("test", 80), "scheme": "http"})
        with patch.object(home, "get_decks", AsyncMock(return_value=[deck])), \
             patch.object(home, "get_deck", AsyncMock(return_value=full)), \
             patch.object(home, "get_players", AsyncMock(return_value=[])), \
             patch.object(home, "get_formats", AsyncMock(return_value=[])), \
             patch.object(home, "get_color_identities", AsyncMock(return_value=[])):
            page = (await home.deck_edit_page(request, 7)).body.decode()
        data = json.loads(re.search(r'<script type="application/json" id="deck-edit-data">(.*?)</script>', page, re.S).group(1))
        self.assertTrue(data["hasPartner"])
        self.assertEqual((data["scryfallId1"], data["scryfallId2"]), ("id-one", "id-two"))


if __name__ == "__main__":
    unittest.main()
