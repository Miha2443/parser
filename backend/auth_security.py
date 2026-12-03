"""MFA credentials, expiring password challenges and private security audit."""
from dataclasses import dataclass
from datetime import datetime, timezone
import base64
import hashlib
import hmac
from io import BytesIO
import json
import os
import re
import secrets
from backend.mail_otp import EmailSecurityStore, migrate_email, normalize_email
from backend.password_setup import PasswordSetupStore, migrate_password_setup


@dataclass(frozen=True)
class MFAChallenge:
    token: str
    csrf: str
    enrollment: dict | None


def migrate_security(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS mfa_credentials (
            username TEXT PRIMARY KEY, secret TEXT NOT NULL, last_step INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS mfa_challenges (
            token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, password_hash TEXT NOT NULL,
            csrf TEXT NOT NULL, secret TEXT, expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            login_attempt TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS mfa_challenges_user ON mfa_challenges(username);
        CREATE TABLE IF NOT EXISTS recovery_codes (username TEXT NOT NULL, code_hash TEXT NOT NULL,
            PRIMARY KEY(username, code_hash));
        CREATE TABLE IF NOT EXISTS audit_readers (username TEXT PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS audit_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, event TEXT NOT NULL,
            username TEXT NOT NULL, address TEXT NOT NULL, method TEXT NOT NULL,
            path TEXT NOT NULL, status INTEGER, detail TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS audit_events_at ON audit_events(at);
        CREATE INDEX IF NOT EXISTS audit_events_user ON audit_events(username, id);
    """)
    if "mfa" not in {row[1] for row in db.execute("PRAGMA table_info(sessions)")}:
        db.execute("ALTER TABLE sessions ADD COLUMN mfa INTEGER NOT NULL DEFAULT 0")
    migrate_email(db)
    migrate_password_setup(db)
    if "login_attempt" not in {row[1] for row in db.execute("PRAGMA table_info(mfa_challenges)")}:
        db.execute("ALTER TABLE mfa_challenges ADD COLUMN login_attempt TEXT NOT NULL DEFAULT ''")
    if not db.execute("SELECT 1 FROM auth_meta WHERE key='audit_v2'").fetchone():
        db.execute("INSERT INTO audit_events (at,event,username,address,method,path,detail) SELECT at,event,username,'','','','{}' FROM audit")
        db.execute("INSERT INTO auth_meta VALUES ('audit_v2','1')")


class SecurityStore(PasswordSetupStore, EmailSecurityStore):
    def list_security_users(self):
        with self._connect() as db:
            return [dict(row) for row in db.execute("SELECT u.username,u.role,u.enabled,e.email,EXISTS(SELECT 1 FROM account_passwords p WHERE p.username=u.username AND p.must_change=1) AS must_change_password,EXISTS(SELECT 1 FROM mfa_credentials m WHERE m.username=u.username) AS mfa,EXISTS(SELECT 1 FROM audit_readers a WHERE a.username=u.username) AS audit FROM users u LEFT JOIN account_emails e USING(username) ORDER BY u.username")]

    def create_user(self, username, password, email=None, *, temporary=True):
        email = normalize_email(email) if email is not None else None
        username, encoded, role = self._encoded_user(username, password, "viewer", temporary=temporary)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                raise ValueError("Account already exists")
            if email and db.execute("SELECT 1 FROM account_emails WHERE email=?", (email,)).fetchone():
                raise ValueError("Email is already assigned to another account")
            db.execute("INSERT INTO users VALUES (?,?,?,1)", (username, encoded, role))
            self._password_policy(db, username, temporary)
            if email:
                db.execute("INSERT INTO account_emails VALUES (?,?)", (username, email))
            self._audit(db, "account_created", username, detail={"actor": "local-admin", "role": role})

    def set_role(self, username, role):
        from backend.auth import ROLES
        if role not in ROLES:
            raise ValueError("Invalid role")
        username = self._account_name(username)
        with self._connect() as db:
            if not db.execute("UPDATE users SET role=? WHERE username=?", (role, username)).rowcount:
                raise ValueError("Account not found")
            db.execute("DELETE FROM sessions WHERE username=?", (username,))
            db.execute("DELETE FROM mfa_challenges WHERE username=?", (username,))
            db.execute("DELETE FROM email_challenges WHERE username=?", (username,))
            db.execute("DELETE FROM password_setup_challenges WHERE username=?", (username,))
            self._audit(db, "role_changed", username, detail={"actor": "local-admin", "role": role})

    def _audit(self, db, event, username="", *, address="", method="", path="", status=None, detail=None):
        if not self.settings.audit_enabled:
            return
        # Callers supply event metadata, never request bodies, cookies or full URLs.
        db.execute("INSERT INTO audit_events (at,event,username,address,method,path,status,detail) VALUES (?,?,?,?,?,?,?,?)",
                   (self.clock(), event[:80], username[:254], address[:64], method[:12], path[:512], status,
                    json.dumps(detail or {}, ensure_ascii=False)))

    def audit_event(self, event, username="", **kwargs):
        with self._connect() as db:
            self._audit(db, event, username, **kwargs)

    def can_read_audit(self, db, username):
        return self.settings.audit_enabled and bool(db.execute("SELECT 1 FROM audit_readers WHERE username=?", (username,)).fetchone())

    def grant_audit(self, username, enabled=True):
        username = self._account_name(username)
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM users WHERE username=? AND enabled=1", (username,)).fetchone():
                raise ValueError("Enabled account not found")
            if enabled:
                db.execute("INSERT OR IGNORE INTO audit_readers VALUES (?)", (username,))
            else:
                db.execute("DELETE FROM audit_readers WHERE username=?", (username,))
            self._audit(db, "audit_access_changed", username, detail={"granted": enabled, "actor": "local-admin"})

    def read_audit(self, *, before=None, username=None, limit=100):
        if not self.settings.audit_enabled:
            return []
        where, values = ["id < ?"], [before or 2**63 - 1]
        if username:
            where.append("username=?")
            try:
                values.append(self._account_name(username))
            except ValueError:
                return []
        with self._connect() as db:
            rows = db.execute("SELECT * FROM audit_events WHERE " + " AND ".join(where) + " ORDER BY id DESC LIMIT ?",
                              (*values, min(500, max(1, limit)))).fetchall()
        return [{**dict(row), "at": datetime.fromtimestamp(row["at"], timezone.utc).isoformat(), "detail": json.loads(row["detail"])} for row in rows]

    def prune_security(self, db, now):
        db.execute("DELETE FROM mfa_challenges WHERE expires<=?", (now,))
        db.execute("DELETE FROM email_challenges WHERE expires<=?", (now,))
        db.execute("DELETE FROM password_setup_challenges WHERE expires<=?", (now,))
        if self.settings.audit_enabled:
            db.execute("DELETE FROM audit_events WHERE at<?", (now - self.settings.audit_days * 86400,))
            db.execute("DELETE FROM audit WHERE at<?", (now - self.settings.audit_days * 86400,))

    def _cipher(self, db):
        from cryptography.fernet import Fernet
        path = self.settings.database.parent / "mfa.key"
        if path.is_symlink():
            raise OSError("MFA key must not be a symbolic link")
        if not path.exists():
            if db.execute("SELECT 1 FROM mfa_credentials LIMIT 1").fetchone() or db.execute("SELECT 1 FROM mfa_challenges WHERE secret IS NOT NULL LIMIT 1").fetchone():
                raise OSError("MFA encryption key is missing; restore its backup")
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(Fernet.generate_key())
                    handle.flush()
                    os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(path, 0o600)
        try:
            return Fernet(path.read_bytes().strip())
        except ValueError as exc:
            raise OSError("MFA encryption key is invalid") from exc

    def _secret(self, db, encrypted):
        from cryptography.fernet import InvalidToken
        try:
            return self._cipher(db).decrypt(encrypted.encode()).decode("ascii")
        except (InvalidToken, UnicodeError) as exc:
            raise OSError("Cannot decrypt MFA credential; restore the correct key") from exc

    def _challenge(self, db, username, encoded, address, attempt):
        if self.settings.mfa_method == "email":
            return self._email_challenge(db, username, encoded, address, attempt)
        import pyotp
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        enrollment, encrypted = None, None
        if not db.execute("SELECT 1 FROM mfa_credentials WHERE username=?", (username,)).fetchone():
            secret = pyotp.random_base32()
            encrypted = self._cipher(db).encrypt(secret.encode()).decode()
            uri = pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name="Moscow Dashboard")
            import qrcode
            from qrcode.image.svg import SvgPathImage
            image = qrcode.make(uri, image_factory=SvgPathImage)
            content = BytesIO()
            image.save(content)
            enrollment = {"secret": secret, "qrDataUrl": "data:image/svg+xml;base64," + base64.b64encode(content.getvalue()).decode()}
        # Parallel logins are allowed, but a completed enrollment invalidates the others.
        db.execute("DELETE FROM mfa_challenges WHERE expires<=?", (self.clock(),))
        # Bound unfinished login state even after many successful password checks.
        db.execute("DELETE FROM mfa_challenges WHERE username=? AND token_hash NOT IN (SELECT token_hash FROM mfa_challenges WHERE username=? ORDER BY expires DESC LIMIT 4)", (username, username))
        db.execute("INSERT INTO mfa_challenges (token_hash,username,password_hash,csrf,secret,expires,login_attempt) VALUES (?,?,?,?,?,?,?)",
                   (hashlib.sha256(token.encode()).hexdigest(), username, encoded, csrf, encrypted, self.clock() + 600, attempt))
        self._audit(db, "mfa_challenge", username, address=address, detail={"enrollment": encrypted is not None})
        return MFAChallenge(token, csrf, enrollment)

    @staticmethod
    def _totp_step(secret, code, now, last_step):
        import pyotp
        if not re.fullmatch(r"[0-9]{6}", code):
            return None
        totp, step = pyotp.TOTP(secret), int(now // 30)
        matches = [candidate for candidate in range(max(0, step - 1), step + 2)
                   if hmac.compare_digest(totp.at(candidate * 30), code)]
        return max(matches) if matches and max(matches) > last_step else None

    def verify_mfa(self, token, csrf, code, address, old_token=None):
        if self.settings.mfa_method == "email":
            return self.verify_email(token, csrf, code, address, old_token)
        from backend.auth import Principal, digest, equal_secret
        now = self.clock()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT c.*,u.enabled,u.role,u.password_hash AS current_hash FROM mfa_challenges c JOIN users u USING(username) WHERE token_hash=?", (digest(token),)).fetchone()
            if not row or row["expires"] <= now or not row["enabled"] or row["password_hash"] != row["current_hash"] or not equal_secret(csrf, row["csrf"]):
                self._audit(db, "mfa_rejected", address=address, detail={"reason": "invalid_challenge"})
                return None
            username = row["username"]
            rate_key = "mfa:" + digest(username)
            failures = db.execute("SELECT COUNT(*) FROM attempts WHERE key=? AND at>=?", (rate_key, now - 900)).fetchone()[0]
            if row["attempts"] >= 5 or failures >= 5:
                self._audit(db, "mfa_limited", username, address=address)
                return False
            credential = db.execute("SELECT * FROM mfa_credentials WHERE username=?", (username,)).fetchone()
            step, recovery = None, False
            if row["secret"] and not credential:
                step = self._totp_step(self._secret(db, row["secret"]), code, now, -1)
            elif not row["secret"] and credential:
                step = self._totp_step(self._secret(db, credential["secret"]), code, now, credential["last_step"])
                normalized = re.sub(r"[-\s]", "", code).lower()
                if step is None and re.fullmatch("[0-9a-f]{32}", normalized):
                    recovery = bool(db.execute("DELETE FROM recovery_codes WHERE username=? AND code_hash=?", (username, digest(normalized))).rowcount)
            if step is None and not recovery:
                db.execute("INSERT INTO attempts (id,key,at) VALUES (?,?,?)", (secrets.token_hex(16), rate_key, now))
                db.execute("UPDATE mfa_challenges SET attempts=attempts+1 WHERE token_hash=?", (digest(token),))
                self._audit(db, "mfa_rejected", username, address=address, detail={"reason": "invalid_or_reused_code"})
                return None
            codes = []
            if row["secret"]:
                db.execute("INSERT INTO mfa_credentials VALUES (?,?,?)", (username, row["secret"], step))
                codes = [secrets.token_hex(16) for _ in range(10)]
                db.executemany("INSERT INTO recovery_codes VALUES (?,?)", [(username, digest(value)) for value in codes])
                self._audit(db, "mfa_enrolled", username, address=address)
                # Password-only sessions cannot survive enrollment, even in optional mode.
                db.execute("DELETE FROM sessions WHERE username=?", (username,))
            elif step is not None:
                db.execute("UPDATE mfa_credentials SET last_step=? WHERE username=?", (step, username))
            db.execute("DELETE FROM mfa_challenges WHERE username=?", (username,))
            db.execute("DELETE FROM attempts WHERE key=?", (rate_key,))
            db.execute("DELETE FROM attempts WHERE id=?", (row["login_attempt"],))
            session, session_csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            if old_token:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(old_token),))
            db.execute("INSERT INTO sessions (token_hash,username,csrf,created,expires,seen,mfa,mfa_method) VALUES (?,?,?,?,?,?,1,'totp')",
                       (digest(session), username, session_csrf, now, now + self.settings.session_seconds, now))
            self._audit(db, "login", username, address=address, detail={"factor": "recovery" if recovery else "totp"})
            if recovery:
                self._audit(db, "recovery_code_used", username, address=address)
            principal = Principal(username, row["role"], session_csrf, digest(session), self.can_read_audit(db, username))
        return session, principal, ["-".join(value[i:i+8] for i in range(0, 32, 8)) for value in codes]

    def reset_mfa(self, username):
        username = self._account_name(username)
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                raise ValueError("Account not found")
            for table in ("mfa_credentials", "mfa_challenges", "email_challenges", "password_setup_challenges", "recovery_codes", "sessions"):
                db.execute(f"DELETE FROM {table} WHERE username=?", (username,))
            self._audit(db, "mfa_reset", username, detail={"actor": "local-admin"})
