import re
import unittest

from Web.routers import home

CREDIT = home.templates.env.get_template("macros/components.html").module.art_credit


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


if __name__ == "__main__":
    unittest.main()
