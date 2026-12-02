from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pyotp
from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.auth import AuthSettings, AuthStore, install_auth

PASSWORD = "personal-test-password-2026"


class MFATests(unittest.TestCase):
    def test_rfc_6238_sha1_vectors_and_replay_boundary(self):
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        # RFC 6238 Appendix B: 8-digit 94287082 / 07081804, truncated to six digits.
        self.assertEqual(AuthStore._totp_step(secret, "287082", 59, -1), 1)
        self.assertIsNone(AuthStore._totp_step(secret, "287082", 59, 1))
        self.assertEqual(AuthStore._totp_step(secret, "081804", 1111111109, -1), 37037036)

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1800000000
        self.settings = AuthSettings(enabled=True, secure_cookie=False, mfa_required=True, mfa_method="totp", database=Path(self.tmp.name) / "auth.sqlite3")
        self.app = FastAPI()
        self.app.get("/api/v1/profile/export")(lambda: {"download": True})
        self.app.get("/api/v1/future-data")(lambda: {"data": True})
        self.store = install_auth(self.app, self.settings)
        self.store.clock = lambda: self.now
        self.store.create_user("person", PASSWORD, temporary=False)
        self.client = TestClient(self.app, base_url="http://dashboard.test", client=("192.0.2.10", 1234))
        self.origin = {"Origin": "http://dashboard.test"}

    def challenge(self, client=None):
        client = client or self.client
        current = client.get("/api/v1/auth/session").json()
        headers = {**self.origin, **({"X-CSRF-Token": current["csrfToken"]} if current.get("csrfToken") else {})}
        response = client.post("/api/v1/auth/login", headers=headers, json={"username": "person", "password": PASSWORD})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["mfaRequired"])
        return response.json()

    def verify(self, challenge, code, client=None):
        return (client or self.client).post("/api/v1/auth/mfa/verify", headers={**self.origin, "X-CSRF-Token": challenge["csrfToken"]}, json={"code": code})

    def enroll(self):
        challenge = self.challenge()
        secret = challenge["enrollment"]["secret"]
        response = self.verify(challenge, pyotp.TOTP(secret).at(self.now))
        self.assertEqual(response.status_code, 200, response.text)
        return secret, response.json()

    def test_password_alone_does_not_open_data_or_create_full_session(self):
        c = self.challenge()
        self.assertTrue(c["enrollment"]["qrDataUrl"].startswith("data:image/svg+xml;base64,"))
        self.assertNotIn(self.settings.cookie_name, self.client.cookies)
        self.assertIsNone(self.client.get("/api/v1/auth/session").json()["user"])
        self.assertEqual(self.client.get("/api/v1/future-data").status_code, 401)
        self.assertEqual(self.verify(c, "not-a-code").status_code, 401)
        with closing(sqlite3.connect(self.settings.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 0)
            dump = "\n".join(db.iterdump())
        self.assertNotIn(c["enrollment"]["secret"], dump)
        self.assertNotIn(PASSWORD, dump)

    def test_enrollment_then_totp_and_one_time_recovery(self):
        secret, session = self.enroll()
        self.assertEqual(session["user"]["role"], "viewer")
        self.assertEqual(len(session["recoveryCodes"]), 10)
        self.assertIsNotNone(self.client.get("/api/v1/auth/session").json()["user"])
        challenge = self.challenge()
        self.assertIsNone(challenge["enrollment"])
        self.assertEqual(self.verify(challenge, pyotp.TOTP(secret).at(self.now)).status_code, 401, "accepted TOTP must not be replayed")
        self.now += 30
        self.assertEqual(self.verify(challenge, pyotp.TOTP(secret).at(self.now)).status_code, 200)
        challenge = self.challenge()
        self.assertEqual(self.verify(challenge, session["recoveryCodes"][0]).status_code, 200)
        challenge = self.challenge()
        self.assertEqual(self.verify(challenge, session["recoveryCodes"][0]).status_code, 401)
        with closing(sqlite3.connect(self.settings.database)) as db:
            dump = "\n".join(db.iterdump())
        for value in [secret, *session["recoveryCodes"]]:
            self.assertNotIn(value, dump)
        self.assertTrue(any(row["event"] == "recovery_code_used" for row in self.store.read_audit()))

    def test_mfa_is_bound_to_cookie_csrf_origin_expiry_and_five_attempts(self):
        c = self.challenge()
        code = pyotp.TOTP(c["enrollment"]["secret"]).at(self.now)
        other = TestClient(self.app, base_url="http://dashboard.test")
        self.assertEqual(self.verify(c, code, other).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/mfa/verify", headers=self.origin, json={"code": code}).status_code, 401)
        self.assertEqual(self.client.post("/api/v1/auth/mfa/verify", headers={"Origin": "https://evil.test", "X-CSRF-Token": c["csrfToken"]}, json={"code": code}).status_code, 403)
        for _ in range(5):
            self.assertEqual(self.verify(c, "invalid").status_code, 401)
        self.assertEqual(self.verify(c, code).status_code, 429)
        # A fresh password challenge, including from another IP, cannot reset the account-wide limit.
        fresh = self.challenge()
        self.assertEqual(self.verify(fresh, pyotp.TOTP(fresh["enrollment"]["secret"]).at(self.now)).status_code, 429)
        c = self.challenge()
        self.now += 601
        self.assertEqual(self.verify(c, pyotp.TOTP(c["enrollment"]["secret"]).at(self.now)).status_code, 401)
        self.now += 301
        fresh = self.challenge()
        self.assertEqual(self.verify(fresh, pyotp.TOTP(fresh["enrollment"]["secret"]).at(self.now)).status_code, 200)

    def test_role_changes_are_local_and_revoke_pending_and_active_logins(self):
        self.assertEqual(self.store.list_users()[0]["role"], "viewer")
        with self.assertRaises(ValueError):
            self.store.create_user("person", PASSWORD)
        c = self.challenge()
        self.store.set_role("person", "analyst")
        self.assertEqual(self.verify(c, pyotp.TOTP(c["enrollment"]["secret"]).at(self.now)).status_code, 401)
        _, session = self.enroll()
        self.assertEqual(session["user"]["role"], "analyst")
        self.assertEqual(self.client.get("/api/v1/profile/export").status_code, 200)
        self.assertEqual(self.client.post("/api/v1/users/person/role", headers={**self.origin, "X-CSRF-Token": session["csrfToken"]}, json={"role": "analyst"}).status_code, 404)
        self.store.set_role("person", "viewer")
        self.assertIsNone(self.client.get("/api/v1/auth/session").json()["user"])

    def test_password_change_does_not_reset_mfa_and_missing_key_never_disables_it(self):
        self.enroll()
        self.store.set_user("person", PASSWORD, "viewer")
        self.assertIsNone(self.challenge()["enrollment"])
        (self.settings.database.parent / "mfa.key").unlink()
        c = self.challenge()
        self.assertEqual(self.verify(c, "123456").status_code, 503)
        self.assertFalse((self.settings.database.parent / "mfa.key").exists())

    def test_old_password_only_sessions_fail_closed_when_mfa_becomes_required(self):
        legacy = AuthStore(replace(self.settings, mfa_required=False), clock=lambda: self.now)
        token, _ = legacy.login("person", PASSWORD, "local")
        self.assertIsNotNone(legacy.principal(token))
        self.assertIsNone(self.store.principal(token))

    def test_audit_has_separate_permission_no_secrets_and_records_denials_and_roles(self):
        self.store.set_role("person", "analyst")
        _, session = self.enroll()
        self.assertEqual(self.client.get("/api/v1/audit/events").status_code, 403)
        self.store.grant_audit("person")
        self.assertTrue(self.client.get("/api/v1/auth/session").json()["user"]["canAudit"])
        self.client.get("/api/v1/profile/export?password=do-not-log-this&token=secret")
        response = self.client.get("/api/v1/audit/events?limit=3")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["events"]), 3)
        self.assertIsNotNone(response.json()["nextBefore"])
        self.assertEqual(self.client.post("/api/v1/audit/navigation", headers={**self.origin, "X-CSRF-Token": session["csrfToken"]}, json={"path": "/home"}).status_code, 200)
        self.assertEqual(self.client.post("/api/v1/audit/navigation", headers={**self.origin, "X-CSRF-Token": session["csrfToken"]}, json={"path": {}}).status_code, 400)
        events = self.store.read_audit(limit=100)
        for event in ("page_view", "export", "role_changed", "access_denied", "audit_access_changed"):
            self.assertIn(event, [row["event"] for row in events])
        self.assertNotIn("do-not-log-this", str(events))
        self.assertNotIn(session["csrfToken"], str(events))
        self.store.grant_audit("person", False)
        self.assertEqual(self.client.get("/api/v1/audit/events").status_code, 403)

    def test_reset_requires_server_access_and_invalidates_sessions_and_old_codes(self):
        secret, session = self.enroll()
        self.store.reset_mfa("person")
        self.assertIsNone(self.client.get("/api/v1/auth/session").json()["user"])
        c = self.challenge()
        self.assertNotEqual(c["enrollment"]["secret"], secret)
        self.assertEqual(self.verify(c, session["recoveryCodes"][0]).status_code, 401)

    def test_concurrent_verification_cannot_replay_same_code(self):
        secret, _ = self.enroll()
        self.now += 30
        c = self.store.login("person", PASSWORD, "local")
        code = pyotp.TOTP(secret).at(self.now)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.store.verify_mfa(c.token, c.csrf, code, "local"), range(2)))
        self.assertEqual(sum(row is not None for row in results), 1)

    def test_viewer_may_record_navigation_but_cannot_read_other_users_audit(self):
        _, session = self.enroll()
        self.assertEqual(self.client.post("/api/v1/audit/navigation", headers={**self.origin, "X-CSRF-Token": session["csrfToken"]}, json={"path": "/home"}).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/audit/events").status_code, 403)
        self.assertEqual(self.client.get("/api/v1/profile/export").status_code, 403)
        self.assertEqual(self.client.post("/api/v1/audit/navigation", headers={**self.origin, "X-CSRF-Token": session["csrfToken"]}, json={"path": "/service/audit"}).status_code, 403)

    def test_unfinished_parallel_enrollment_cannot_replace_the_confirmed_authenticator(self):
        first = self.store.login("person", PASSWORD, "one")
        second = self.store.login("person", PASSWORD, "two")
        code = pyotp.TOTP(first.enrollment["secret"]).at(self.now)
        self.assertIsNotNone(self.store.verify_mfa(first.token, first.csrf, code, "one"))
        self.assertIsNone(self.store.verify_mfa(second.token, second.csrf, pyotp.TOTP(second.enrollment["secret"]).at(self.now), "two"))

    def test_audit_retention_and_cursor_validation(self):
        self.store.audit_event("old_event", "person")
        self.now += (self.settings.audit_days + 1) * 86400
        self.store.login("person", PASSWORD, "one")
        self.assertNotIn("old_event", [row["event"] for row in self.store.read_audit()])
        self.store.grant_audit("person")
        _, _ = self.enroll()
        self.assertEqual(self.client.get("/api/v1/audit/events?before=99999999999999999999999999").status_code, 422)


if __name__ == "__main__":
    unittest.main()
