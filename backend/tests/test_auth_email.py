from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.auth import AuthSettings, AuthStore, install_auth
from backend.mail_otp import MailDeliveryError, normalize_email, send_login_email

PASSWORD = "personal-mail-test-password-2026"


class EmailLoginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1800000000
        self.settings = AuthSettings(enabled=True, secure_cookie=False, mfa_method="email", database=Path(self.tmp.name) / "accounts.sqlite3")
        self.app = FastAPI()
        self.app.get("/api/v1/profile/export")(lambda: {"download": True})
        self.store = install_auth(self.app, self.settings)
        self.store.clock = lambda: self.now
        self.store.create_user("petrov", PASSWORD, email="petrov@example.org", temporary=False)
        self.sender = patch("backend.mail_otp.send_login_email").start()
        self.addCleanup(patch.stopall)
        self.client = TestClient(self.app, base_url="http://dashboard.test", client=("192.0.2.10", 1234))
        self.origin = {"Origin": "http://dashboard.test"}

    def login(self, email="petrov@example.org", password=PASSWORD):
        return self.client.post("/api/v1/auth/login", headers=self.origin, json={"username": email, "password": password})

    def start(self):
        response = self.login()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["method"], "email")
        return response.json(), self.sender.call_args.args[1]

    def verify(self, challenge, code, client=None):
        return (client or self.client).post("/api/v1/auth/mfa/verify", headers={**self.origin, "X-CSRF-Token": challenge["csrfToken"]}, json={"code": code})

    def resend(self, challenge):
        return self.client.post("/api/v1/auth/mfa/resend", headers={**self.origin, "X-CSRF-Token": challenge["csrfToken"]})

    def test_correct_email_password_sends_six_digits_but_no_session_until_code(self):
        self.assertTrue(self.client.get("/api/v1/auth/session").json()["emailLogin"])
        challenge, code = self.start()
        self.assertRegex(code, r"^[0-9]{6}$")
        self.assertEqual(self.sender.call_args.args[0], "petrov@example.org")
        self.assertNotIn(code, str(challenge))
        self.assertNotIn("enrollment", challenge)
        self.assertNotIn(self.settings.cookie_name, self.client.cookies)
        self.assertEqual(self.client.get("/api/v1/profile/export").status_code, 401)
        response = self.verify(challenge, code)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["user"]["email"], "petrov@example.org")
        self.assertEqual(response.json()["user"]["role"], "viewer")
        self.assertNotIn("recoveryCodes", response.json())
        self.assertIsNotNone(self.client.get("/api/v1/auth/session").json()["user"])
        with closing(sqlite3.connect(self.settings.database)) as db:
            self.assertEqual(db.execute("SELECT mfa_method FROM sessions").fetchone()[0], "email")

    def test_unknown_user_wrong_password_and_old_login_name_never_send_or_register(self):
        for email, password in [("stranger@example.org", PASSWORD), ("petrov@example.org", "wrong-password"), ("petrov", PASSWORD)]:
            self.assertEqual(self.login(email, password).status_code, 401)
        self.sender.assert_not_called()
        self.assertEqual(len(self.store.list_users()), 1)

    def test_code_expiry_replay_cookie_and_csrf_binding(self):
        challenge, code = self.start()
        other = TestClient(self.app, base_url="http://dashboard.test")
        self.assertEqual(self.verify(challenge, code, other).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/mfa/verify", headers=self.origin, json={"code": code}).status_code, 401)
        self.now += 301
        self.assertEqual(self.verify(challenge, code).status_code, 401)
        challenge, code = self.start()
        token = self.client.cookies.get(self.settings.challenge_cookie)
        self.assertEqual(self.verify(challenge, code).status_code, 200)
        # A consumed challenge cannot mint another session, even with its former cookie.
        self.assertIsNone(self.store.verify_email(token, challenge["csrfToken"], code, "another"))

    def test_resend_rotates_cookie_and_code_and_cannot_change_recipient(self):
        challenge, old_code = self.start()
        self.assertEqual(self.resend(challenge).status_code, 429)
        self.now += 60
        with patch("backend.mail_otp.secrets.randbelow", return_value=(int(old_code) + 1) % 1000000):
            response = self.resend(challenge)
        self.assertEqual(response.status_code, 200)
        new_challenge, new_code = response.json(), self.sender.call_args.args[1]
        self.assertNotEqual(challenge["csrfToken"], new_challenge["csrfToken"])
        self.assertEqual(self.sender.call_args.args[0], "petrov@example.org")
        self.assertEqual(self.verify(new_challenge, old_code).status_code, 401)
        self.assertEqual(self.verify(new_challenge, new_code).status_code, 200)

    def test_smtp_failure_is_closed_and_removes_unsent_challenge(self):
        self.sender.side_effect = MailDeliveryError("SMTP unavailable")
        self.assertEqual(self.login().status_code, 503)
        with closing(sqlite3.connect(self.settings.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM email_challenges").fetchone()[0], 0)
        self.assertIn("email_delivery_failed", [event["event"] for event in self.store.read_audit()])

    def test_attempt_limit_is_account_wide_and_resend_does_not_reset_it(self):
        challenge, code = self.start()
        for _ in range(5):
            self.assertEqual(self.verify(challenge, "not-a-code").status_code, 401)
        self.assertEqual(self.verify(challenge, code).status_code, 429)
        self.now += 61
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(self.resend(challenge).status_code, 429)
        self.assertEqual(self.sender.call_count, 1)
        self.now += 900
        challenge, code = self.start()
        self.assertEqual(self.verify(challenge, code).status_code, 200)

    def test_mail_budget_limits_new_logins_as_well_as_resends(self):
        challenge, _ = self.start()
        for _ in range(4):
            self.now += 60
            response = self.resend(challenge)
            self.assertEqual(response.status_code, 200)
            challenge = response.json()
        self.now += 60
        self.assertEqual(self.resend(challenge).status_code, 429)
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(self.sender.call_count, 5)

    def test_role_password_email_change_and_block_cancel_pending_login(self):
        challenge, code = self.start()
        self.store.set_role("petrov@example.org", "analyst")
        self.assertEqual(self.verify(challenge, code).status_code, 401)
        self.now += 60
        challenge, code = self.start()
        self.store.set_user("petrov@example.org", PASSWORD, "analyst")
        self.assertEqual(self.verify(challenge, code).status_code, 401)
        self.now += 60
        challenge, code = self.start()
        self.store.set_email("petrov", "new@example.org")
        self.assertEqual(self.verify(challenge, code).status_code, 401)
        self.assertEqual(self.login().status_code, 401)
        self.now += 60
        response = self.login("new@example.org")
        self.assertEqual(response.status_code, 200)
        self.store.disable_user("new@example.org")
        self.assertEqual(self.verify(response.json(), self.sender.call_args.args[1]).status_code, 401)

    def test_secrets_and_smtp_message_content_are_not_persisted_in_database_or_audit(self):
        with patch("backend.mail_otp.secrets.randbelow", return_value=7):
            challenge, code = self.start()
        self.assertEqual(code, "000007", "leading zeros are part of the six-digit code")
        with closing(sqlite3.connect(self.settings.database)) as db:
            dump = "\n".join(db.iterdump())
        self.assertNotIn(code, dump)
        self.assertNotIn(PASSWORD, dump)
        self.assertNotIn(code, str(self.store.read_audit()))
        self.assertNotIn(challenge["csrfToken"], str(self.store.read_audit()))

    def test_unique_email_and_old_totp_sessions_do_not_bypass_email_login(self):
        with self.assertRaises(ValueError):
            self.store.create_user("another", PASSWORD, email="PETROV@example.org")
        with self.assertRaises(ValueError):
            self.store.set_email("petrov", "bad\r\nBcc: other@example.org")
        legacy = AuthStore(replace(self.settings, mfa_required=False), clock=lambda: self.now)
        token, _ = legacy.login("petrov", PASSWORD, "legacy")
        with legacy._connect() as db:
            db.execute("UPDATE sessions SET mfa=1,mfa_method='totp'")
        self.assertIsNone(self.store.principal(token))

    def test_resend_rejects_missing_csrf_and_foreign_origin_and_cannot_register(self):
        challenge, _ = self.start()
        self.now += 60
        self.assertEqual(self.client.post("/api/v1/auth/mfa/resend", headers=self.origin).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/mfa/resend", headers={"Origin": "https://evil.test", "X-CSRF-Token": challenge["csrfToken"]}).status_code, 403)
        self.assertEqual(self.sender.call_count, 1)

    def test_concurrent_verification_can_issue_only_one_session(self):
        challenge, code = self.start()
        token = self.client.cookies.get(self.settings.challenge_cookie)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.store.verify_email(token, challenge["csrfToken"], code, "same"), range(2)))
        self.assertEqual(sum(bool(result) for result in results), 1)

    def test_smtp_does_not_hold_a_database_writer_lock(self):
        self.sender.side_effect = lambda *_: self.store.audit_event("transport_test", "petrov")
        self.assertEqual(self.login().status_code, 200)

    def test_audit_can_be_filtered_by_login_email_and_remains_separately_protected(self):
        self.store.grant_audit("petrov@example.org")
        challenge, code = self.start()
        self.assertEqual(self.verify(challenge, code).status_code, 200)
        response = self.client.get("/api/v1/audit/events", params={"username": "petrov@example.org"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["events"])
        self.assertTrue(all(row["username"] == "petrov" for row in response.json()["events"]))
        self.assertEqual(self.client.get("/api/v1/audit/events", params={"username": "@invalid"}).json()["events"], [])


class SMTPTests(unittest.TestCase):
    def settings(self):
        return patch.dict("os.environ", {"PARSER_SMTP_HOST": "smtp.example.org", "PARSER_SMTP_PORT": "465", "PARSER_SMTP_FROM": "dashboard@example.org", "PARSER_SMTP_USERNAME": "sender", "PARSER_SMTP_PASSWORD": "private-test-password", "PARSER_SMTP_SECURITY": "ssl", "PARSER_SMTP_PASSWORD_FILE": ""})

    def test_tls_transport_sends_only_to_bound_address_with_code_in_body(self):
        with self.settings(), patch("backend.mail_otp.smtplib.SMTP_SSL") as factory:
            client = factory.return_value.__enter__.return_value
            client.send_message.return_value = {}
            send_login_email("person@example.org", "000007")
            message = client.send_message.call_args.args[0]
            self.assertEqual(client.send_message.call_args.kwargs["to_addrs"], ["person@example.org"])
            self.assertIn("000007", message.get_content())
            self.assertNotIn("000007", message["Subject"])
            self.assertTrue(factory.call_args.kwargs["context"].check_hostname)
            client.login.assert_called_once_with("sender", "private-test-password")

    def test_starttls_happens_before_authentication_and_errors_are_sanitized(self):
        with self.settings(), patch.dict("os.environ", {"PARSER_SMTP_SECURITY": "starttls"}), patch("backend.mail_otp.smtplib.SMTP") as factory:
            client = factory.return_value.__enter__.return_value
            client.send_message.return_value = {}
            send_login_email("person@example.org", "123456")
            names = [entry[0] for entry in client.method_calls]
            self.assertLess(names.index("starttls"), names.index("login"))
        with self.settings(), patch("backend.mail_otp.smtplib.SMTP_SSL", side_effect=OSError("secret-server-response")):
            with self.assertRaises(MailDeliveryError) as caught:
                send_login_email("person@example.org", "123456")
            self.assertNotIn("secret-server-response", str(caught.exception))

    def test_no_plaintext_transport_or_header_injection(self):
        self.assertEqual(normalize_email(" Person@Example.org "), "person@example.org")
        for invalid in ["no-at-sign", "a@example.org\nBcc: x@y.org", "A <a@example.org>", "a,b@example.org", "a@evil/path"]:
            with self.assertRaises(ValueError):
                normalize_email(invalid)
        with self.settings(), patch.dict("os.environ", {"PARSER_SMTP_SECURITY": "none"}), patch("backend.mail_otp.smtplib.SMTP") as factory:
            with self.assertRaises(MailDeliveryError):
                send_login_email("person@example.org", "123456")
            factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
