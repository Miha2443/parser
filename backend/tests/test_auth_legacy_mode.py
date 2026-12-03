"""An existing password-only deployment can defer both MFA and extended audit."""
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.auth import AuthSettings, AuthStore, PASSWORDS, digest, install_auth


class ExistingPasswordModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.database = Path(self.tmp.name) / "accounts.sqlite3"
        self.password = "fixture-old-dashboard-password"
        self.encoded = PASSWORDS.hash(self.password)
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executescript("""
                CREATE TABLE users (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL,
                                    role TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1);
                CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, username TEXT NOT NULL,
                    csrf TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, seen REAL NOT NULL);
            """)
            db.executemany("INSERT INTO users VALUES (?,?,?,1)", [(role, self.encoded, role) for role in ("analyst", "viewer")])
            now = time.time()
            db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?)", (digest("existing-session-token"), "analyst", "old-csrf", now, now + 3600, now))
        self.settings = AuthSettings(enabled=True, secure_cookie=False, mfa_required=False, audit_enabled=False, database=self.database)
        self.app = FastAPI()
        self.app.get("/api/v1/profile/export")(lambda: {"download": True})
        self.app.post("/api/v1/tdm/send")(lambda: {"sent": True})
        self.store = install_auth(self.app, self.settings)
        self.origin = {"Origin": "http://dashboard.test"}

    def test_existing_passwords_roles_and_sessions_survive_without_email_totp_or_setup(self):
        self.assertEqual(self.store.principal("existing-session-token").role, "analyst")
        with patch("backend.mail_otp.send_login_email") as mail:
            for role in ("analyst", "viewer"):
                with TestClient(self.app, base_url="http://dashboard.test") as client:
                    response = client.post("/api/v1/auth/login", headers=self.origin, json={"username": role, "password": self.password})
                    self.assertEqual(response.status_code, 200)
                    session = response.json()
                    self.assertEqual(session["user"], {"username": role, "role": role})
                    self.assertFalse(session["auditEnabled"])
                    for field in ("mfaRequired", "passwordChangeRequired", "emailLogin"):
                        self.assertNotIn(field, session)
                    self.assertEqual(client.get("/api/v1/profile/export").status_code, 200 if role == "analyst" else 403)
                    request = client.post("/api/v1/tdm/send", headers={**self.origin, "X-CSRF-Token": session["csrfToken"]})
                    self.assertEqual(request.status_code, 200 if role == "analyst" else 403)
            mail.assert_not_called()
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT username,password_hash,role FROM users ORDER BY username").fetchall(), [(role, self.encoded, role) for role in ("analyst", "viewer")])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM account_passwords").fetchone()[0], 0)
            for table in ("mfa_challenges", "email_challenges", "password_setup_challenges"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)

    def test_disabled_audit_is_hidden_in_session_and_endpoints_and_does_not_record_navigation(self):
        self.store.grant_audit("analyst")
        with TestClient(self.app, base_url="http://dashboard.test") as client:
            response = client.post("/api/v1/auth/login", headers=self.origin, json={"username": "analyst", "password": self.password})
            session = response.json()
            self.assertNotIn("canAudit", session["user"])
            self.assertEqual(client.get("/api/v1/audit/events").status_code, 404)
            response = client.post("/api/v1/audit/navigation", headers={**self.origin, "X-CSRF-Token": session["csrfToken"]}, json={"path": "/home"})
            self.assertEqual(response.status_code, 404)
        self.assertEqual(self.store.read_audit(), [])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0], 0)
        # Local permission persists, but only takes effect if audit is enabled later.
        self.assertTrue(AuthStore(replace(self.settings, audit_enabled=True)).login("analyst", self.password, "address")[1].can_audit)

    def test_environment_can_keep_auth_enabled_while_disabling_only_new_features(self):
        with patch.dict("os.environ", {"PARSER_AUTH_ENABLED": "1", "PARSER_AUTH_MFA_REQUIRED": "0", "PARSER_AUTH_AUDIT_ENABLED": "0"}):
            settings = AuthSettings.from_environment()
        self.assertTrue(settings.enabled)
        self.assertFalse(settings.mfa_required)
        self.assertFalse(settings.audit_enabled)
        with patch.dict("os.environ", {"PARSER_AUTH_AUDIT_ENABLED": "invalid"}):
            with self.assertRaises(ValueError):
                AuthSettings.from_environment()

    def test_existing_viewer_password_opens_new_moscow_snapshots_without_extended_audit(self):
        from backend.app import create_app
        from pipeline.data_access import DataContext
        context = DataContext(Path(__file__).resolve().parents[2])
        app = create_app(service=type("Profile", (), {"context": context})(), auth_settings=self.settings)
        with TestClient(app, base_url="http://dashboard.test") as client:
            login = client.post("/api/v1/auth/login", headers=self.origin, json={"username": "viewer", "password": self.password})
            self.assertEqual(login.status_code, 200)
            totals = []
            for stamp in ("2026-11-05", "2026-12-01"):
                result = client.get("/api/v1/moscow-property", params={"source_date": stamp})
                self.assertEqual(result.status_code, 200)
                report = result.json()
                self.assertEqual(report["sourceDate"], stamp)
                self.assertEqual(len(report["snapshots"]), 2)
                self.assertNotIn("source", report)
                totals.append(report["city"]["totalM2"])
            self.assertGreater(totals[1], totals[0])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
