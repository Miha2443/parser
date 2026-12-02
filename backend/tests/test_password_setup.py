from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.auth import AuthSettings, AuthStore, PASSWORDS, install_auth
from backend.auth_cli import main
from backend.mail_otp import MailDeliveryError
from backend.password_setup import PasswordSetupChallenge


PERSONAL = "MyNewPassword2026"


class PasswordSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1800000000
        self.settings = AuthSettings(enabled=True, secure_cookie=False, mfa_method="email", database=Path(self.tmp.name) / "accounts.sqlite3")
        self.app = FastAPI()
        self.app.get("/api/v1/profile/export")(lambda: {"download": True})
        self.store = install_auth(self.app, self.settings)
        self.store.clock = lambda: self.now
        self.store.create_user("petrov", "1", email="petrov@example.org")
        self.sender_patch = patch("backend.mail_otp.send_login_email")
        self.sender = self.sender_patch.start()
        self.addCleanup(self.sender_patch.stop)
        self.client = TestClient(self.app, base_url="http://dashboard.test", client=("192.0.2.10", 1234))
        self.origin = {"Origin": "http://dashboard.test"}

    def login(self, password="1", client=None):
        return (client or self.client).post("/api/v1/auth/login", headers=self.origin, json={"username": "petrov@example.org", "password": password})

    def start(self):
        result = self.login()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(result.json()["passwordChangeRequired"])
        return result.json()

    def save(self, challenge, password=PERSONAL, confirmation=None, client=None):
        return (client or self.client).post("/api/v1/auth/password/setup", headers={**self.origin, "X-CSRF-Token": challenge["csrfToken"]},
                                           json={"password": password, "confirmation": password if confirmation is None else confirmation})

    def test_first_login_changes_password_before_first_email_and_still_requires_code(self):
        setup = self.start()
        self.sender.assert_not_called()
        self.assertIsNone(self.client.get("/api/v1/auth/session").json()["user"])
        self.assertEqual(self.client.get("/api/v1/profile/export").status_code, 401)
        response = self.save(setup)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["method"], "email")
        self.sender.assert_called_once()
        self.assertIsNone(self.client.get("/api/v1/auth/session").json()["user"])
        self.assertEqual(self.client.get("/api/v1/profile/export").status_code, 401)
        verify = self.client.post("/api/v1/auth/mfa/verify", headers={**self.origin, "X-CSRF-Token": response.json()["csrfToken"]}, json={"code": self.sender.call_args.args[1]})
        self.assertEqual(verify.status_code, 200, verify.text)
        self.assertEqual(verify.json()["user"]["role"], "viewer")
        self.assertFalse(self.store.list_security_users()[0]["must_change_password"])
        self.client.cookies.clear()
        self.assertEqual(self.login().status_code, 401)
        self.now += 60
        subsequent = self.login(PERSONAL)
        self.assertEqual(subsequent.json()["method"], "email")
        self.assertNotIn("passwordChangeRequired", subsequent.json())
        with closing(sqlite3.connect(self.settings.database)) as db:
            encoded = db.execute("SELECT password_hash FROM users").fetchone()[0]
        self.assertTrue(encoded.startswith("$argon2id$"))
        self.assertTrue(PASSWORDS.verify(encoded, PERSONAL))
        for event in self.store.read_audit():
            self.assertNotIn(PERSONAL, str(event))
        self.assertIn("password_changed", [event["event"] for event in self.store.read_audit()])

    def test_weak_mismatched_and_reused_temporary_passwords_do_not_change_or_send(self):
        strong_temporary = "TemporaryPass2026"
        self.store.set_user("petrov", strong_temporary, "viewer", temporary=True)
        setup = self.login(strong_temporary).json()
        for password in ("short1A", "1234567890", "lowercase123", "UPPERCASE123", "NoNumbersHere", strong_temporary, "Bad\nPassword123"):
            self.assertEqual(self.save(setup, password).status_code, 422, password)
        self.assertEqual(self.save(setup, confirmation="Different123").status_code, 422)
        self.assertTrue(self.store.list_security_users()[0]["must_change_password"])
        self.sender.assert_not_called()

    def test_exact_ten_characters_and_cyrillic_are_accepted(self):
        setup = self.start()
        self.assertEqual(self.save(setup, "Пароль1234").status_code, 200)
        self.sender.assert_called_once()

    def test_no_cookie_or_wrong_csrf_or_foreign_origin_cannot_change(self):
        setup = self.start()
        other = TestClient(self.app, base_url="http://dashboard.test")
        self.assertEqual(self.save(setup, client=other).status_code, 401)
        self.assertEqual(self.save({"csrfToken": "wrong"}).status_code, 401)
        foreign = self.client.post("/api/v1/auth/password/setup", headers={"Origin": "http://evil.test", "X-CSRF-Token": setup["csrfToken"]}, json={"password": PERSONAL, "confirmation": PERSONAL})
        self.assertEqual(foreign.status_code, 403)
        self.assertTrue(self.store.list_security_users()[0]["must_change_password"])
        self.sender.assert_not_called()

    def test_setup_cookie_is_restricted_and_does_not_authorize_mfa_or_data(self):
        response = self.login()
        setup = response.json()
        token = self.client.cookies.get(self.settings.password_cookie)
        self.assertNotIn(token, response.text)
        cookies = response.headers.get_list("set-cookie")
        cookie = next(value for value in cookies if value.startswith(self.settings.password_cookie + "="))
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertIn("Max-Age=600", cookie)
        self.assertIsNone(self.store.principal(token))
        verify = self.client.post("/api/v1/auth/mfa/verify", headers={**self.origin, "X-CSRF-Token": setup["csrfToken"]}, json={"code": "000000"})
        self.assertEqual(verify.status_code, 401)
        invalid_unicode = self.client.post("/api/v1/auth/password/setup", headers={**self.origin, "Content-Type": "application/json", "X-CSRF-Token": setup["csrfToken"]}, content=r'{"password":"\ud800","confirmation":"\ud800"}')
        self.assertEqual(invalid_unicode.status_code, 422)
        self.sender.assert_not_called()

    def test_expired_rotated_and_consumed_setup_cannot_be_replayed(self):
        first = self.start()
        old_token = self.client.cookies.get(self.settings.password_cookie)
        current = self.start()
        self.assertIsNone(self.store.finish_password_setup(old_token, first["csrfToken"], PERSONAL, "other"))
        self.now += 601
        self.assertEqual(self.save(current).status_code, 401)
        setup = self.start()
        token = self.client.cookies.get(self.settings.password_cookie)
        self.assertEqual(self.save(setup).status_code, 200)
        self.assertIsNone(self.store.finish_password_setup(token, setup["csrfToken"], "AnotherPass2026", "other"))
        self.sender.assert_called_once()

    def test_administrator_changes_cancel_pending_setup(self):
        for mutate in (
            lambda: self.store.set_role("petrov", "analyst"),
            lambda: self.store.set_email("petrov", "new@example.org"),
            lambda: self.store.revoke_all("petrov"),
            lambda: self.store.reset_mfa("petrov"),
            lambda: self.store.disable_user("petrov"),
            lambda: self.store.set_user("petrov", "new-temp", "viewer", temporary=True),
        ):
            self.store.set_user("petrov", "1", "viewer", temporary=True)
            self.store.set_email("petrov", "petrov@example.org")
            setup = self.start()
            mutate()
            self.assertEqual(self.save(setup).status_code, 401)
        self.sender.assert_not_called()

    def test_smtp_failure_keeps_new_password_but_never_opens_dashboard(self):
        setup = self.start()
        self.sender.side_effect = MailDeliveryError("private SMTP response")
        failed = self.save(setup)
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("private SMTP", failed.text)
        self.assertFalse(self.store.list_security_users()[0]["must_change_password"])
        self.assertIsNone(self.client.get("/api/v1/auth/session").json()["user"])
        self.assertEqual(self.login().status_code, 401)
        self.sender.side_effect = None
        self.now += 60
        self.assertEqual(self.login(PERSONAL).json()["method"], "email")

    def test_racing_submissions_change_password_and_create_factor_only_once(self):
        setup = self.start()
        token = self.client.cookies.get(self.settings.password_cookie)
        def finish(_):
            return self.store.finish_password_setup(token, setup["csrfToken"], PERSONAL, "same-address")
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(finish, range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        with closing(sqlite3.connect(self.settings.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM email_challenges").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
        self.sender.assert_not_called()

    def test_rate_limit_prevents_unlimited_password_hashing(self):
        setup = self.start()
        for _ in range(10):
            self.assertEqual(self.save(setup, "weak").status_code, 422)
        self.assertEqual(self.save(setup).status_code, 429)
        self.sender.assert_not_called()

    def test_password_reset_revokes_existing_sessions_and_requires_setup_again(self):
        self.store.set_user("petrov", "PermanentPassword2026", "viewer")
        challenge = self.login("PermanentPassword2026").json()
        code = self.sender.call_args.args[1]
        self.client.post("/api/v1/auth/mfa/verify", headers={**self.origin, "X-CSRF-Token": challenge["csrfToken"]}, json={"code": code})
        self.assertIsNotNone(self.client.get("/api/v1/auth/session").json()["user"])
        self.store.set_user("petrov", "x", "viewer", temporary=True)
        self.assertIsNone(self.client.get("/api/v1/auth/session").json()["user"])
        self.assertTrue(self.login("x").json()["passwordChangeRequired"])
        self.assertEqual(self.sender.call_count, 1)

    def test_legacy_account_is_not_forced_to_reset_and_totp_still_follows_setup(self):
        self.store.set_user("petrov", "LegacyPassword2026", "viewer")
        self.assertEqual(self.login("LegacyPassword2026").json()["method"], "email")
        store = AuthStore(replace(self.settings, mfa_method="totp"), clock=lambda: self.now)
        store.set_user("petrov", "x", "viewer", temporary=True)
        challenge = store.login("petrov", "x", "other")
        self.assertIsInstance(challenge, PasswordSetupChallenge)
        result = store.finish_password_setup(challenge.token, challenge.csrf, PERSONAL, "other")
        self.assertIn("secret", result.enrollment)

    def test_cli_creates_and_resets_any_nonempty_temporary_password(self):
        with patch.dict("os.environ", {"PARSER_AUTH_MFA_METHOD": "email"}), patch("backend.auth_cli.getpass", side_effect=["2", "2"]):
            self.assertEqual(main(["--db", str(self.settings.database), "create-user", "sidorov", "--email", "sidorov@example.org"]), 0)
        challenge = self.store.login("sidorov@example.org", "2", "other")
        self.assertIsInstance(challenge, PasswordSetupChallenge)
        with patch("backend.auth_cli.getpass", side_effect=["z", "z"]):
            self.assertEqual(main(["--db", str(self.settings.database), "set-user", "petrov", "--role", "analyst"]), 0)
        self.assertIsInstance(self.store.login("petrov@example.org", "z", "other"), PasswordSetupChallenge)
        self.assertEqual(self.store.list_users()[0]["role"], "analyst")
        with self.assertRaises(ValueError):
            self.store.create_user("empty", "", email="empty@example.org")


if __name__ == "__main__":
    unittest.main()
