"""Email-bound, short-lived login codes and a TLS-only SMTP transport."""
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
import hashlib
import hmac
import os
import re
import secrets
import smtplib
import ssl


class MailDeliveryError(Exception):
    pass


class MailLimited(Exception):
    def __init__(self, retry_after=60):
        self.retry_after = retry_after


def normalize_email(value):
    if not isinstance(value, str) or len(value) > 254 or any(c in value for c in "\r\n\x00"):
        raise ValueError("Invalid email address")
    value = value.strip()
    local, separator, domain = value.rpartition("@")
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ValueError("Invalid email address") from None
    if not separator or not 1 <= len(local) <= 64 or not re.fullmatch(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]+", local) or local.startswith(".") or local.endswith(".") or ".." in local:
        raise ValueError("Invalid email address")
    if not domain or len(domain) > 253 or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in domain.split(".")):
        raise ValueError("Invalid email domain")
    normalized = local.lower() + "@" + domain
    if len(normalized) > 254:
        raise ValueError("Invalid email address")
    return normalized


def mask_email(value):
    local, domain = value.split("@", 1)
    return local[0] + "***@" + domain


def _send_email(recipient, subject, body, *, password=None):
    """Never print SMTP responses: they can contain credentials or message data."""
    try:
        host = os.environ.get("PARSER_SMTP_HOST", "").strip()
        sender = normalize_email(os.environ.get("PARSER_SMTP_FROM", ""))
        recipient = normalize_email(recipient)
        security = os.environ.get("PARSER_SMTP_SECURITY", "ssl")
        port = int(os.environ.get("PARSER_SMTP_PORT", "465" if security == "ssl" else "587"))
        username = os.environ.get("PARSER_SMTP_USERNAME", "")
        if password is None:
            password = os.environ.get("PARSER_SMTP_PASSWORD", "")
            password_file = os.environ.get("PARSER_SMTP_PASSWORD_FILE")
            if password_file:
                from pathlib import Path
                password = Path(password_file).read_text(encoding="utf-8").rstrip("\r\n")
        if not host or security not in {"ssl", "starttls"} or not 1 <= port <= 65535 or bool(username) != bool(password):
            raise ValueError("Incomplete SMTP configuration")
        message = EmailMessage()
        message["From"], message["To"] = sender, recipient
        message["Subject"] = subject
        message["Date"] = formatdate(localtime=False, usegmt=True)
        message["Message-ID"] = make_msgid(domain=sender.split("@", 1)[1])
        message.set_content(body, cte="quoted-printable")
        context = ssl.create_default_context()
        connection = smtplib.SMTP_SSL(host, port, timeout=5, context=context) if security == "ssl" else smtplib.SMTP(host, port, timeout=5)
        with connection as smtp:
            if security == "starttls":
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
            if username:
                smtp.login(username, password)
            if smtp.send_message(message, from_addr=sender, to_addrs=[recipient]):
                raise MailDeliveryError()
    except (OSError, ValueError, MailDeliveryError):
        raise MailDeliveryError("Login email could not be sent") from None


def send_login_email(recipient, code):
    _send_email(recipient, "Код входа — Аналитика Москвы",
                f"Ваш код входа в дашборд «Аналитика Москвы»: {code}\n\n"
                "Код действует 5 минут и может быть использован один раз.\n"
                "Не сообщайте его другим людям. Если вы не входили на сайт, проигнорируйте письмо.\n")


def send_test_email(recipient, *, password=None):
    _send_email(recipient, "Проверка почты — Аналитика Москвы",
                "Это тестовое письмо дашборда «Аналитика Москвы».\n\n"
                "Отправка писем настроена. Это письмо не содержит кода входа "
                "и не открывает доступ к сайту.\n", password=password)


@dataclass(frozen=True)
class EmailChallenge:
    token: str
    csrf: str
    recipient: str
    code: str
    username: str


def migrate_email(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS account_emails (username TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE);
        CREATE TABLE IF NOT EXISTS email_challenges (
            token_hash TEXT PRIMARY KEY, username TEXT NOT NULL, email TEXT NOT NULL,
            password_hash TEXT NOT NULL, csrf TEXT NOT NULL, code_hash TEXT NOT NULL,
            created REAL NOT NULL, expires REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
            delivered INTEGER NOT NULL DEFAULT 0, login_attempt TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS email_challenges_user ON email_challenges(username);
    """)
    if "mfa_method" not in {row[1] for row in db.execute("PRAGMA table_info(sessions)")}:
        db.execute("ALTER TABLE sessions ADD COLUMN mfa_method TEXT NOT NULL DEFAULT 'password'")
        # Existing MFA sessions were created by the previous TOTP implementation.
        db.execute("UPDATE sessions SET mfa_method='totp' WHERE mfa=1")


class EmailSecurityStore:
    def _account_name(self, value):
        value = value.strip().lower()
        if "@" in value:
            value = normalize_email(value)
            with self._connect() as db:
                row = db.execute("SELECT username FROM account_emails WHERE email=?", (value,)).fetchone()
            if row:
                return row[0]
        return value

    def set_email(self, username, email):
        username, email = self._account_name(username), normalize_email(email)
        with self._connect() as db:
            if not db.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
                raise ValueError("Account not found")
            if db.execute("SELECT 1 FROM account_emails WHERE email=? AND username<>?", (email, username)).fetchone():
                raise ValueError("Email is already assigned to another account")
            db.execute("INSERT INTO account_emails VALUES (?,?) ON CONFLICT(username) DO UPDATE SET email=excluded.email", (username, email))
            for table in ("sessions", "mfa_challenges", "email_challenges", "password_setup_challenges"):
                db.execute(f"DELETE FROM {table} WHERE username=?", (username,))
            self._audit(db, "email_changed", username, detail={"actor": "local-admin", "email": mask_email(email)})

    @staticmethod
    def _account_email(db, username):
        row = db.execute("SELECT email FROM account_emails WHERE username=?", (username,)).fetchone()
        return row[0] if row else None

    def _email_key(self, db):
        path = self.settings.database.parent / "email-otp.key"
        if path.is_symlink():
            raise OSError("Email code key must not be a symbolic link")
        if not path.exists():
            if db.execute("SELECT 1 FROM email_challenges WHERE expires>? LIMIT 1", (self.clock(),)).fetchone():
                raise OSError("Email code key is missing")
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(secrets.token_bytes(32))
                    handle.flush()
                    os.fsync(handle.fileno())
        key = path.read_bytes()
        if len(key) != 32:
            raise OSError("Invalid email code key")
        if os.name != "nt":
            os.chmod(path, 0o600)
        return key

    def _email_challenge(self, db, username, encoded, address, attempt):
        from backend.auth import digest
        now = self.clock()
        email = self._account_email(db, username)
        if not email:
            raise MailDeliveryError("Account email is not configured")
        rate_keys = (("mail-user:" + digest(username), 5), ("mail-ip:" + digest(address), 60))
        last = db.execute("SELECT MAX(at) FROM attempts WHERE key=?", (rate_keys[0][0],)).fetchone()[0]
        if last is not None and now - last < 60:
            raise MailLimited(max(1, int(60 - (now - last))))
        for key, maximum in rate_keys:
            if db.execute("SELECT COUNT(*) FROM attempts WHERE key=? AND at>=?", (key, now - 900)).fetchone()[0] >= maximum:
                raise MailLimited(900)
        if db.execute("SELECT COUNT(*) FROM attempts WHERE key=? AND at>=?", ("mfa:" + digest(username), now - 900)).fetchone()[0] >= 5:
            raise MailLimited(900)
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        code = f"{secrets.randbelow(1000000):06d}"
        token_hash = digest(token)
        code_hash = hmac.new(self._email_key(db), (token_hash + "\0" + email + "\0" + code).encode(), hashlib.sha256).hexdigest()
        # Only the newest code for this account remains usable, including after resend.
        db.execute("DELETE FROM email_challenges WHERE username=?", (username,))
        db.execute("INSERT INTO email_challenges (token_hash,username,email,password_hash,csrf,code_hash,created,expires,login_attempt) VALUES (?,?,?,?,?,?,?,?,?)",
                   (token_hash, username, email, encoded, csrf, code_hash, now, now + 300, attempt))
        for key, _ in rate_keys:
            db.execute("INSERT INTO attempts (id,key,at) VALUES (?,?,?)", (secrets.token_hex(16), key, now))
        return EmailChallenge(token, csrf, email, code, username)

    def deliver_email(self, challenge, address):
        from backend.auth import digest
        try:
            # SMTP runs outside the SQLite write transaction.
            send_login_email(challenge.recipient, challenge.code)
        except MailDeliveryError:
            with self._connect() as db:
                db.execute("DELETE FROM email_challenges WHERE token_hash=?", (digest(challenge.token),))
                self._audit(db, "email_delivery_failed", challenge.username, address=address)
            raise
        with self._connect() as db:
            if not db.execute("UPDATE email_challenges SET delivered=1 WHERE token_hash=?", (digest(challenge.token),)).rowcount:
                raise MailDeliveryError("Login was cancelled")
            self._audit(db, "email_code_sent", challenge.username, address=address)

    def resend_email(self, token, csrf, address):
        from backend.auth import digest, equal_secret
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT c.*,u.enabled,u.password_hash AS current_hash,e.email AS current_email FROM email_challenges c JOIN users u USING(username) JOIN account_emails e USING(username) WHERE token_hash=?", (digest(token),)).fetchone()
            if not row or row["expires"] <= self.clock() or not row["delivered"] or not row["enabled"] or row["password_hash"] != row["current_hash"] or row["email"] != row["current_email"] or not equal_secret(csrf, row["csrf"]):
                return None
            return self._email_challenge(db, row["username"], row["password_hash"], address, row["login_attempt"])

    def verify_email(self, token, csrf, code, address, old_token=None):
        from backend.auth import Principal, digest, equal_secret
        now = self.clock()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT c.*,u.enabled,u.role,u.password_hash AS current_hash,e.email AS current_email FROM email_challenges c JOIN users u USING(username) JOIN account_emails e USING(username) WHERE token_hash=?", (digest(token),)).fetchone()
            if not row or not row["delivered"] or row["expires"] <= now or not row["enabled"] or row["password_hash"] != row["current_hash"] or row["email"] != row["current_email"] or not equal_secret(csrf, row["csrf"]):
                self._audit(db, "mfa_rejected", address=address, detail={"reason": "invalid_challenge"})
                return None
            key = "mfa:" + digest(row["username"])
            if row["attempts"] >= 5 or db.execute("SELECT COUNT(*) FROM attempts WHERE key=? AND at>=?", (key, now - 900)).fetchone()[0] >= 5:
                self._audit(db, "mfa_limited", row["username"], address=address)
                return False
            expected = hmac.new(self._email_key(db), (digest(token) + "\0" + row["email"] + "\0" + code).encode(), hashlib.sha256).hexdigest()
            if not re.fullmatch(r"[0-9]{6}", code) or not hmac.compare_digest(expected, row["code_hash"]):
                db.execute("UPDATE email_challenges SET attempts=attempts+1 WHERE token_hash=?", (digest(token),))
                db.execute("INSERT INTO attempts (id,key,at) VALUES (?,?,?)", (secrets.token_hex(16), key, now))
                self._audit(db, "mfa_rejected", row["username"], address=address, detail={"reason": "invalid_email_code"})
                return None
            db.execute("DELETE FROM email_challenges WHERE username=?", (row["username"],))
            db.execute("DELETE FROM attempts WHERE key=? OR id=?", (key, row["login_attempt"]))
            session, session_csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            if old_token:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (digest(old_token),))
            db.execute("INSERT INTO sessions (token_hash,username,csrf,created,expires,seen,mfa,mfa_method) VALUES (?,?,?,?,?,?,1,'email')",
                       (digest(session), row["username"], session_csrf, now, now + self.settings.session_seconds, now))
            self._audit(db, "login", row["username"], address=address, detail={"factor": "email"})
            principal = Principal(row["username"], row["role"], session_csrf, digest(session), self.can_read_audit(db, row["username"]), row["email"])
        return session, principal, []
