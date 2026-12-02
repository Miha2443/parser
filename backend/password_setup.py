"""Restricted first-login password setup, without granting a dashboard session."""
from dataclasses import dataclass
import secrets


@dataclass(frozen=True)
class PasswordSetupChallenge:
    token: str
    csrf: str


def migrate_password_setup(db):
    # Existing accounts keep their current passwords; only explicit creation/reset
    # with a temporary password requires setup.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS account_passwords (
            username TEXT PRIMARY KEY, must_change INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS password_setup_challenges (
            token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, password_hash TEXT NOT NULL,
            csrf TEXT NOT NULL, expires REAL NOT NULL, login_attempt TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS password_setup_user ON password_setup_challenges(username);
    """)


def validate_personal_password(password):
    if not isinstance(password, str) or not 10 <= len(password) or len(password.encode("utf-8")) > 1024:
        raise ValueError("Password must contain at least 10 characters and at most 1024 UTF-8 bytes")
    if not any(c.isupper() for c in password) or not any(c.islower() for c in password) or not any(c.isdecimal() for c in password):
        raise ValueError("Password must include uppercase and lowercase letters and a number")
    if any(ord(c) < 32 or ord(c) == 127 for c in password):
        raise ValueError("Password must not contain control characters")


class PasswordSetupStore:
    @staticmethod
    def _must_change_password(db, username):
        return bool(db.execute("SELECT 1 FROM account_passwords WHERE username=? AND must_change=1", (username,)).fetchone())

    @staticmethod
    def _password_policy(db, username, temporary):
        db.execute("INSERT INTO account_passwords VALUES (?,?) ON CONFLICT(username) DO UPDATE SET must_change=excluded.must_change", (username, int(temporary)))
        db.execute("DELETE FROM password_setup_challenges WHERE username=?", (username,))

    def _password_setup_challenge(self, db, username, encoded, address, attempt):
        from backend.auth import digest
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        for table in ("sessions", "mfa_challenges", "email_challenges", "password_setup_challenges"):
            db.execute(f"DELETE FROM {table} WHERE username=?", (username,))
        db.execute("INSERT INTO password_setup_challenges VALUES (?,?,?,?,?,?)",
                   (digest(token), username, encoded, csrf, self.clock() + 600, attempt))
        self._audit(db, "password_setup_required", username, address=address)
        return PasswordSetupChallenge(token, csrf)

    def _password_setup_row(self, db, token, csrf):
        from backend.auth import digest, equal_secret
        row = db.execute("SELECT c.*,u.enabled,u.password_hash AS current_hash FROM password_setup_challenges c JOIN users u USING(username) WHERE token_hash=?", (digest(token),)).fetchone()
        if not row or not row["enabled"] or row["expires"] <= self.clock() or row["password_hash"] != row["current_hash"] or not equal_secret(csrf, row["csrf"]) or not self._must_change_password(db, row["username"]):
            return None
        return row

    def finish_password_setup(self, token, csrf, password, address):
        from backend.auth import PASSWORDS, HASH_SLOTS, digest
        from argon2.exceptions import VerificationError, InvalidHashError
        self._reserve_attempt("password-setup:" + digest(token), address)
        with self._connect() as db:
            row = self._password_setup_row(db, token, csrf)
        if not row:
            self.audit_event("password_setup_rejected", address=address)
            return None
        validate_personal_password(password)
        with HASH_SLOTS:
            try:
                same = PASSWORDS.verify(row["password_hash"], password)
            except (VerificationError, InvalidHashError):
                same = False
            if same:
                raise ValueError("New password must differ from the temporary password")
            encoded = PASSWORDS.hash(password)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._password_setup_row(db, token, csrf)
            if not current or current["password_hash"] != row["password_hash"]:
                return None
            db.execute("UPDATE users SET password_hash=? WHERE username=?", (encoded, row["username"]))
            self._password_policy(db, row["username"], False)
            for table in ("sessions", "mfa_challenges", "email_challenges"):
                db.execute(f"DELETE FROM {table} WHERE username=?", (row["username"],))
            self._audit(db, "password_changed", row["username"], address=address, detail={"actor": "account-owner", "first_login": True})
            if self.settings.mfa_required or db.execute("SELECT 1 FROM mfa_credentials WHERE username=?", (row["username"],)).fetchone():
                return self._challenge(db, row["username"], encoded, address, row["login_attempt"])
            # Legacy password-only mode still requires a new login after setup.
            return True
