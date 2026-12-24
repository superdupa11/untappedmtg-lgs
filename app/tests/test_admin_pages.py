"""The admin pages' sections, and Server Settings (Tududi 492), which took over the Central page."""
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from API.classes.c_auth import ROLE_ADMIN, UserDB
from Web.routers import home

ADMIN = UserDB(username="admin", role_id=ROLE_ADMIN)
WEB = Path(home.__file__).resolve().parent.parent


class AdminPageTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_old_central_page_opens_connections(self):
        response = await home.admin_section_page(None, "central", ADMIN)
        self.assertEqual(response.headers["location"], "/admin/settings#connections")

    async def test_every_section_has_its_template(self):
        for section in home.ADMIN_SECTIONS:
            with self.subTest(section=section), patch.object(home.templates, "TemplateResponse") as render:
                await home.admin_section_page(None, section, ADMIN)
                self.assertTrue((WEB / "templates" / render.call_args.args[1]).exists())

    async def test_an_unknown_section_is_a_404(self):
        with self.assertRaises(HTTPException) as caught:
            await home.admin_section_page(None, "nope", ADMIN)
        self.assertEqual(caught.exception.status_code, 404)

    def test_server_settings_has_every_field_its_scripts_use(self):
        page = (WEB / "templates" / "admin_settings.html").read_text()
        ids = set(re.findall(r'id="([\w-]+)"', page)) | set(re.findall(r'adm\.(?:toggle|secret)\("([\w-]+)"', page))
        for script in ("admin_settings.js", "admin_central.js"):
            code = (WEB / "static" / script).read_text()
            used = set(re.findall(r'(?:getElementById|setToggle|setNote|setStatus|value)\("([\w-]+)"', code))
            self.assertEqual(used - ids, set(), script)

    def test_every_setting_has_help_and_no_help_is_left_over(self):
        help_texts = home.templates.env.get_template("macros/admin_help.html").module.HELP
        used, unexplained = set(), []
        for page in (WEB / "templates").glob("admin_*.html"):
            html = page.read_text()
            used |= set(re.findall(r'adm\.(?:label|info_btn)\("([\w-]+)"', html))
            unexplained += re.findall(r'<label class="form-label".*', html)
        self.assertEqual(unexplained, [])
        self.assertEqual(used, set(help_texts))


if __name__ == "__main__":
    unittest.main()
