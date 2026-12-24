"""Static checks that keep the CSP's script-src free of 'unsafe-inline' (Tududi 434): no template
has an inline script or an on*="..." handler attribute, no script of ours builds one, and every
handler that markup names through static/actions.js or common.js is a function that script can reach on window.
No server: it reads the files. The pages themselves were checked in Chrome under the policy.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import re
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "Web"
TEMPLATES = sorted((WEB / "templates").rglob("*.html"))
# Vendored bundles, which aren't ours to edit and add no handler attributes.
VENDORED = {"swagger-ui-bundle.js", "chart.umd.min.js", "jspdf.umd.min.js"}
SCRIPTS = sorted(p for p in (WEB / "static").rglob("*.js") if p.name not in VENDORED)

HANDLER_ATTR = re.compile(r"\son[a-z]+\s*=\s*[\"'`]", re.I)
SCRIPT_TAG = re.compile(r"<script\b([^>]*)>", re.I)
ACTION_ATTR = re.compile(r'data-on-(?:click|change|input|submit|keydown|enter|error|load)="([^"]+)"')


def strip_comments(js: str) -> str:
    return re.sub(r"/\*.*?\*/", "", js, flags=re.S)


class CspTest(unittest.TestCase):
    def test_policy_has_no_inline_scripts(self):
        import API.routers.api as api
        script_src = re.search(r"script-src([^;]*);", api._CSP).group(1)
        self.assertNotIn("'unsafe-inline'", script_src)
        self.assertNotIn("'unsafe-eval'", script_src)

    def test_templates_have_no_inline_script(self):
        found = []
        for path in TEMPLATES:
            for m in SCRIPT_TAG.finditer(path.read_text()):
                attrs = m.group(1)
                if "src=" not in attrs and 'type="application/json"' not in attrs:
                    found.append(f"{path.relative_to(WEB)}: <script{attrs}>")
        self.assertEqual(found, [])

    def test_no_handler_attributes(self):
        found = []
        for path in TEMPLATES + SCRIPTS:
            text = path.read_text()
            if path.suffix == ".js":
                text = strip_comments(text)
            found += [f"{path.relative_to(WEB)}: {m.group(0).strip()}" for m in HANDLER_ATTR.finditer(text)]
        self.assertEqual(found, [])

    def test_static_scripts_hold_no_jinja(self):
        found = [str(p.relative_to(WEB)) for p in SCRIPTS if re.search(r"\{\{|\{%", strip_comments(p.read_text()))]
        self.assertEqual(found, [])

    def test_every_named_handler_is_reachable_on_window(self):
        # actions.js looks names up on window: a function declaration or var at the top level of a
        # script, or a window.name assignment. A top-level const/let isn't on window.
        sources = "\n".join(strip_comments(p.read_text()) for p in SCRIPTS)
        names = set()
        for path in TEMPLATES + SCRIPTS:
            text = path.read_text() if path.suffix == ".html" else strip_comments(path.read_text())
            names |= {m.group(1) for m in ACTION_ATTR.finditer(text) if not m.group(1).startswith("$")}
        self.assertTrue(names)
        missing = []
        for name in sorted(names):
            top = re.escape(name.split(".")[0])
            pattern = rf"(^|\n)((async\s+)?function\s+{top}\s*\(|var\s+{top}\b)|window\.{top}\s*="
            if not re.search(pattern, sources):
                missing.append(name)
        self.assertEqual(missing, [])

    def test_data_args_in_templates_are_json_or_tojson(self):
        bad = []
        for path in TEMPLATES:
            for m in re.finditer(r"data-args='([^']*)'", path.read_text()):
                value = m.group(1)
                if not (value.startswith("[") or value.startswith("{{")):
                    bad.append(f"{path.relative_to(WEB)}: {value}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
