import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from email.message import EmailMessage
import smtplib

DEFAULT_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "smart_speech_users.db")
PBKDF2_ITERATIONS = 200_000
SESSION_TTL_SECONDS = 7 * 24 * 60 * 60  # 7 days
RESET_TOKEN_TTL_SECONDS = 30 * 60  # 30 minutes


def get_db_path():
    return os.environ.get("SMART_SPEECH_DB_PATH", DEFAULT_DB_PATH)


@contextmanager
def _connect():
    conn = sqlite3.connect(get_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT,
                role TEXT NOT NULL DEFAULT 'Orator / Competitor',
                auth_provider TEXT NOT NULL DEFAULT 'local',
                google_sub TEXT UNIQUE,
                created_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at INTEGER NOT NULL,
                expires_at INTEGER NOT NULL,
                used INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )
        conn.commit()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash:
        return False
    try:
        algo, iter_str, salt_hex, hash_hex = stored_hash.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(candidate, expected)
    except (ValueError, TypeError):
        return False


def _safe_user(row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "role": row["role"],
        "authProvider": row["auth_provider"],
        "createdAt": row["created_at"],
    }


def _create_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (_hash_token(token), user_id, now, now + SESSION_TTL_SECONDS),
    )
    return token


def register_user(name: str, email: str, password: str, role: str = "Orator / Competitor"):
    name = (name or "").strip()
    email = (email or "").strip().lower()
    password = password or ""
    role = (role or "Orator / Competitor").strip()

    if not name:
        raise ValueError("Full name is required.")
    if not email or "@" not in email:
        raise ValueError("A valid email address is required.")
    if len(password) < 6:
        raise ValueError("Password must be at least 6 characters.")

    init_db()
    now = int(time.time())
    pw_hash = hash_password(password)

    with _connect() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            raise ValueError("An account with this email already exists. Please log in.")

        cursor = conn.execute(
            """
            INSERT INTO users (name, email, password_hash, role, auth_provider, created_at)
            VALUES (?, ?, ?, ?, 'local', ?)
            """,
            (name, email, pw_hash, role, now),
        )
        user_id = cursor.lastrowid
        token = _create_session(conn, user_id)
        conn.commit()

        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _safe_user(row), token


def login_user(identifier: str, password: str):
    identifier = (identifier or "").strip().lower()
    password = password or ""

    if not identifier or not password:
        raise ValueError("Email/username and password are required.")

    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE LOWER(email) = ?", (identifier,)).fetchone()
        if not row:
            name_matches = conn.execute("SELECT * FROM users WHERE LOWER(name) = ?", (identifier,)).fetchall()
            if len(name_matches) == 1:
                row = name_matches[0]

        if not row or not verify_password(password, row["password_hash"]):
            raise ValueError("Invalid email/username or password.")

        token = _create_session(conn, row["id"])
        conn.commit()
        return _safe_user(row), token


def get_user_by_session(session_token: str):
    if not session_token:
        return None
    init_db()
    now = int(time.time())
    with _connect() as conn:
        row = conn.execute(
            """
            SELECT u.* FROM sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
            """,
            (_hash_token(session_token), now),
        ).fetchone()
        if not row:
            return None
        return _safe_user(row)


def logout_session(session_token: str):
    if not session_token:
        return
    init_db()
    with _connect() as conn:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(session_token),))
        conn.commit()


def _try_send_reset_email(to_email: str, token: str) -> bool:
    smtp_host = os.environ.get("SMTP_HOST")
    if not smtp_host:
        return False

    smtp_port = int(os.environ.get("SMTP_PORT", "587"))
    smtp_user = os.environ.get("SMTP_USER", "")
    smtp_password = os.environ.get("SMTP_PASSWORD", "")
    smtp_from = os.environ.get("SMTP_FROM", smtp_user or "noreply@localhost")

    msg = EmailMessage()
    msg["Subject"] = "Smart Speech Agent - Password Reset Code"
    msg["From"] = smtp_from
    msg["To"] = to_email
    msg.set_content(
        f"Use this password reset code within 30 minutes to reset your Smart Speech Agent password:\n\n"
        f"{token}\n\n"
        f"If you did not request this reset, you can safely ignore this email."
    )

    try:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=10) as server:
            server.starttls()
            if smtp_user and smtp_password:
                server.login(smtp_user, smtp_password)
            server.send_message(msg)
        return True
    except Exception:
        return False


def create_password_reset_token(email: str):
    email = (email or "").strip().lower()
    if not email or "@" not in email:
        raise ValueError("Please enter a valid email address.")

    init_db()
    now = int(time.time())
    with _connect() as conn:
        row = conn.execute("SELECT id, email FROM users WHERE LOWER(email) = ?", (email,)).fetchone()
        if not row:
            return {"found": False, "emailSent": False, "resetToken": None}

        token = secrets.token_urlsafe(12)
        conn.execute(
            "DELETE FROM password_reset_tokens WHERE user_id = ? AND used = 0",
            (row["id"],),
        )
        conn.execute(
            """
            INSERT INTO password_reset_tokens (token_hash, user_id, created_at, expires_at, used)
            VALUES (?, ?, ?, ?, 0)
            """,
            (_hash_token(token), row["id"], now, now + RESET_TOKEN_TTL_SECONDS),
        )
        conn.commit()

    email_sent = _try_send_reset_email(row["email"], token)
    return {
        "found": True,
        "emailSent": email_sent,
        "resetToken": None if email_sent else token,
    }


def reset_password_with_token(token: str, new_password: str):
    token = (token or "").strip()
    new_password = new_password or ""

    if not token:
        raise ValueError("Reset code is required.")
    if len(new_password) < 6:
        raise ValueError("New password must be at least 6 characters.")

    init_db()
    now = int(time.time())
    token_hash = _hash_token(token)

    with _connect() as conn:
        row = conn.execute(
            """
            SELECT prt.user_id, prt.expires_at, prt.used
            FROM password_reset_tokens prt
            WHERE prt.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if not row or row["used"] or row["expires_at"] <= now:
            raise ValueError("Invalid or expired reset code.")

        new_hash = hash_password(new_password)
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (new_hash, row["user_id"]),
        )
        conn.execute(
            "UPDATE password_reset_tokens SET used = 1 WHERE token_hash = ?",
            (token_hash,),
        )
        conn.execute(
            "DELETE FROM sessions WHERE user_id = ?",
            (row["user_id"],),
        )
        session_token = _create_session(conn, row["user_id"])
        conn.commit()

        user_row = conn.execute("SELECT * FROM users WHERE id = ?", (row["user_id"],)).fetchone()
        return _safe_user(user_row), session_token


def verify_google_id_token(id_token: str) -> dict:
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    if not client_id:
        raise RuntimeError(
            "Google Sign-In is not configured yet. Set GOOGLE_CLIENT_ID in your .env file and restart server.py."
        )
    if not id_token:
        raise ValueError("Missing Google ID token.")

    url = "https://oauth2.googleapis.com/tokeninfo?" + urllib.parse.urlencode({"id_token": id_token})
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise ValueError(f"Could not verify Google token: {exc}")

    if info.get("aud") != client_id:
        raise ValueError("Google token audience does not match GOOGLE_CLIENT_ID.")
    if str(info.get("email_verified", "")).lower() != "true":
        raise ValueError("Google account email is not verified.")

    return {
        "sub": info["sub"],
        "email": info["email"].lower(),
        "name": info.get("name") or info["email"].split("@")[0],
    }


def login_or_register_google(id_token: str):
    profile = verify_google_id_token(id_token)
    init_db()
    now = int(time.time())

    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE google_sub = ? OR LOWER(email) = ?",
            (profile["sub"], profile["email"]),
        ).fetchone()

        if row:
            provider = row["auth_provider"] or "local"
            if "google" not in provider:
                provider = f"{provider},google"
            conn.execute(
                "UPDATE users SET google_sub = ?, auth_provider = ? WHERE id = ?",
                (profile["sub"], provider, row["id"]),
            )
            user_id = row["id"]
        else:
            cursor = conn.execute(
                """
                INSERT INTO users (name, email, password_hash, role, auth_provider, google_sub, created_at)
                VALUES (?, ?, NULL, 'Orator / Competitor', 'google', ?, ?)
                """,
                (profile["name"], profile["email"], profile["sub"], now),
            )
            user_id = cursor.lastrowid

        token = _create_session(conn, user_id)
        conn.commit()
        user_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return _safe_user(user_row), token
