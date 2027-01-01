"""The commander card search on New Deck and Edit Deck (Tududi 525): an <img> that starts with an
empty src fails at once, and retrying that put the page's own address over the card's picture.
No server: it reads the files.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "Web"
RETRY = re.compile(r"^function retryImgLoad\(img\) \{.*?^\}", re.S | re.M)


class DeckArtSearchTest(unittest.TestCase):
    def test_no_retried_image_starts_with_an_empty_src(self):
        found = [f"{path.relative_to(WEB)}: {m.group(0)[:80]}"
                 for path in sorted((WEB / "templates").rglob("*.html"))
                 for m in re.finditer(r"<img\b[^>]*>", path.read_text())
                 if "data-on-error=" in m.group(0) and re.search(r"\ssrc=(?:\"\"|'')", m.group(0))]
        self.assertEqual(found, [])

    def test_both_pages_retry_the_same_way(self):
        create, edit = (RETRY.search((WEB / "static/pages" / name).read_text()).group(0)
                        for name in ("decks_create.js", "deck_edit.js"))
        self.assertEqual(create, edit)
        self.assertIn('if (!img.hasAttribute("src")) img.src = src;', create)


if __name__ == "__main__":
    unittest.main()
