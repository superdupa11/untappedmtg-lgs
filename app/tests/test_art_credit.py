"""Artist credits on card art, the Fan Content notice, and Scryfall's rules for its pictures
(Tududi 456, 522).

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import re
import unittest
from pathlib import Path

from API.classes.c_auth import optional_web_user
from API.handlers import scryfall_bulk
from API.routers import scryfall
from Web.routers import home

ENV = home.templates.env
CREDIT = ENV.get_template("macros/components.html").module.art_credit
WEB = Path(__file__).resolve().parents[1] / "Web"
NOTICE = ("UntappedMTG is unofficial Fan Content permitted under the Fan Content Policy. Not approved/endorsed by "
          "Wizards. Portions of the materials used are property of Wizards of the Coast. ©Wizards of the Coast LLC.")


def text(html):
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class ArtCredit(unittest.TestCase):
    def test_shows_the_artist_and_set(self):
        self.assertEqual(text(CREDIT("Rebecca Guay", "mir")), "Rebecca Guay · MIR")

    def test_no_artist_draws_nothing(self):
        self.assertEqual(str(CREDIT(None, "mir")).strip(), "")

    def test_a_partner_gets_its_own_credit(self):
        html = str(CREDIT("Ann", has_partner=True, partner_artist="Bo"))
        self.assertRegex(html, r'cmdr-caption-primary"><svg.*</svg>Ann<')
        self.assertRegex(html, r'cmdr-caption-partner"><svg.*</svg>Bo<')

    def test_an_uncredited_partner_never_borrows_the_first_artist(self):
        html = str(CREDIT("Ann", has_partner=True))
        self.assertRegex(html, r'cmdr-caption-partner"><')

    def test_artist_names_are_escaped(self):
        self.assertNotIn("<b>", str(CREDIT("<b>x</b>")))

    def test_scripts_draw_the_same_brush(self):
        macros, script = ((WEB / f).read_text() for f in ("templates/macros/components.html", "static/common.js"))
        brush = re.compile(r'<svg class="brush-icon".*?</svg>')
        self.assertEqual(brush.search(macros).group(), brush.search(script).group())


class SmallArt(unittest.TestCase):
    """Pictures too small for a caption name the artist in a tooltip."""

    def test_tooltip(self):
        title = ENV.get_template("macros/components.html").module.art_title
        self.assertEqual(str(title("Rebecca Guay")), ' title="Art by Rebecca Guay"')
        self.assertEqual(str(title(None)), "")
        self.assertNotIn('"x"', str(title('Kev "x"')))

    def test_a_game_row_names_the_winners_artist(self):
        row = ENV.get_template("macros/game_row.html").module.render
        game = {"gameId": 1, "players": [], "winningDeckId": None, "winnerCommanderArtist": "Rebecca Guay",
                "winnerCommanderArtUrl": "/x.jpg"}
        self.assertIn('title="Art by Rebecca Guay"', str(row(game)))


class FanContentNotice(unittest.TestCase):
    def test_every_page_has_it(self):
        for path in sorted((WEB / "templates").glob("*.html")):
            source = path.read_text()
            if "<html" not in source or path.name == "layout.html":
                continue
            # Its own document, so it doesn't get layout.html's footer.
            self.assertIn("{{ fan_content_notice() }}", source, path.name)
        for page in ("sign_in_required.html", "credits.html"):
            shown = text(ENV.get_template(page).render())
            self.assertEqual(shown.count(NOTICE), 1, page)
            self.assertEqual(shown.count("Card images from Scryfall."), 1, page)

    def test_the_footer_links_to_the_credits_page(self):
        self.assertIn('<a href="/credits">Learn more</a>', ENV.get_template("sign_in_required.html").render())

    def test_the_credits_page_needs_no_sign_in(self):
        """Upkeep opens it in a browser that isn't signed in."""
        route = next(r for r in home.public_router.routes if r.path == "/credits")
        self.assertEqual([d.call for d in route.dependant.dependencies], [optional_web_user])


class ScryfallRules(unittest.TestCase):
    def test_requests_name_this_app(self):
        self.assertEqual(scryfall_bulk.HEADERS["User-Agent"], "UntappedMTG-LGS/1.0")
        self.assertIs(scryfall.HEADERS, scryfall_bulk.HEADERS)

    def test_no_card_art_changes_color(self):
        """No desaturating, recoloring or blurring. Buttons may still brighten, and bars may blur what is behind them."""
        recolor = re.compile(r"[^-]filter:[^;}]*(?:saturate|grayscale|sepia|hue-rotate|invert|contrast|blur)")
        for path in [*(WEB / "static").glob("*.css"), *(WEB / "templates").rglob("*.html")]:
            if path.name.startswith("swagger"):
                continue
            for found in recolor.findall(path.read_text()):
                self.fail(f"{path.name}: {found}")


if __name__ == "__main__":
    unittest.main()
