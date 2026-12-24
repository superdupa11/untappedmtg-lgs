"""Unit tests for the startup secret check (API/handlers/secret_check.py, Tududi 476): the server
won't start, and Admin → Server Settings won't save, with a missing, placeholder or short secret_key.
No database.

Run from app/: ../.venv/bin/python -m unittest discover -s tests
"""
import secrets
import unittest

import API.handlers.secret_check as sc

GOOD_KEY = secrets.token_urlsafe(32)  # what generate_secrets.py makes: 43 characters
ENV_EXAMPLE_KEY = "CHANGE_ME_generate_with_generate_secrets_py"
ENV_EXAMPLE_SQL_PASSWORD = "CHANGE_ME_use_a_long_random_password"


class SecretKeyProblem(unittest.TestCase):
    def test_generated_key_is_fine(self):
        self.assertIsNone(sc.secret_key_problem(GOOD_KEY))

    def test_missing_key(self):
        self.assertIn("not set", sc.secret_key_problem(None))
        self.assertIn("not set", sc.secret_key_problem(""))

    def test_env_example_placeholder(self):
        # Long enough to pass the length check, so the placeholder check has to catch it.
        self.assertGreaterEqual(len(ENV_EXAMPLE_KEY), sc.MIN_SECRET_KEY_LENGTH)
        self.assertIn("placeholder", sc.secret_key_problem(ENV_EXAMPLE_KEY))
        self.assertIn("placeholder", sc.secret_key_problem("  change_me  "))

    def test_short_key(self):
        problem = sc.secret_key_problem("x" * (sc.MIN_SECRET_KEY_LENGTH - 1))
        self.assertIn(f"at least {sc.MIN_SECRET_KEY_LENGTH}", problem)
        self.assertIsNone(sc.secret_key_problem("x" * sc.MIN_SECRET_KEY_LENGTH))

    def test_non_text_key(self):
        # config.py json-decodes values, so an all-digit key arrives as an int.
        self.assertIn("text", sc.secret_key_problem(12345678901234567890123456789012345))


class StartupProblems(unittest.TestCase):
    def test_good_settings_start(self):
        self.assertEqual(sc.startup_problems({"secret_key": GOOD_KEY}, {"password": "a real one"}), [])

    def test_no_sql_password_is_left_to_the_database(self):
        # A missing password fails at the first connection with a clearer error; only the
        # public placeholder is refused here.
        self.assertEqual(sc.startup_problems({"secret_key": GOOD_KEY}, {}), [])

    def test_every_problem_is_reported(self):
        problems = sc.startup_problems({"secret_key": ENV_EXAMPLE_KEY}, {"password": ENV_EXAMPLE_SQL_PASSWORD})
        self.assertEqual(len(problems), 2)
        self.assertTrue(problems[0].startswith("[Server-Info]"))
        self.assertIn("generate_secrets.py", problems[0])
        self.assertTrue(problems[1].startswith("[SQL-Info]"))


if __name__ == "__main__":
    unittest.main()
