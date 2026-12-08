"""Accounts: sign up, log in, and one admin.

Passwords are stored as a salted PBKDF2-SHA256 hash, never in plain text. The
admin account is created from ADMIN_EMAIL and ADMIN_PASSWORD in the settings.
"""

import hashlib
import hmac
import secrets
import sqlite3
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from . import config, store

ITERATIONS = 600_000
MIN_PASSWORD = 8

CREATE_USERS = """
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    is_admin      INTEGER NOT NULL DEFAULT 0
)
"""


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open the database and make sure both tables exist."""
    connection = store.connect(db_path)
    connection.execute(CREATE_USERS)
    connection.commit()
    return connection


def hash_password(password: str) -> str:
    """Hash a password with a fresh salt."""
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    """True when the password matches the stored hash."""
    try:
        _scheme, iterations, salt, digest = str(stored).split("$")
        candidate = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(), int(iterations)
        )
    except (ValueError, AttributeError):
        return False
    return hmac.compare_digest(candidate.hex(), digest)


def clean_email(email: str) -> str:
    """Lower-case and strip an address, so the unique index does the work."""
    return (email or "").strip().lower()


def validate(email: str, password: str) -> str:
    """The error message for a bad sign-up, or an empty string."""
    email = clean_email(email)
    if "@" not in email or "." not in email.split("@")[-1] or len(email) < 6:
        return "That does not look like an email address."
    if len(password or "") < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters."
    return ""


def _row_to_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "created_at": row["created_at"],
        "is_admin": bool(row["is_admin"]),
    }


def create_user(
    email: str,
    password: str,
    name: str = "",
    is_admin: bool = False,
    db_path: Path | None = None,
) -> tuple[dict | None, str]:
    """Create an account. Returns (user, error message)."""
    error = validate(email, password)
    if error:
        return None, error

    if not is_admin and clean_email(email) == clean_email(config.ADMIN_EMAIL):
        # The admin address is reserved: otherwise whoever signs up first would
        # be promoted to admin by ensure_admin and lock the owner out.
        return None, "That address is reserved."

    user_id = uuid.uuid4().hex[:12]
    try:
        with closing(connect(db_path)) as connection, connection:
            connection.execute(
                "INSERT INTO users (id, email, name, password_hash, created_at, is_admin) "
                "VALUES (?,?,?,?,?,?)",
                (
                    user_id,
                    clean_email(email),
                    (name or "").strip(),
                    hash_password(password),
                    datetime.now(UTC).isoformat(timespec="seconds"),
                    1 if is_admin else 0,
                ),
            )
    except sqlite3.IntegrityError:
        # Deliberately does not say "already exists": that answer tells an
        # anonymous visitor which addresses are registered.
        return None, "That account could not be created. If you already have one, log in."

    return get_user(user_id, db_path), ""


# Checked against when the email is unknown, so a missing account costs the
# same time as a wrong password and the login form cannot be used to discover
# which addresses are registered.
_DUMMY_HASH = hash_password("not-a-real-password")


def authenticate(email: str, password: str, db_path: Path | None = None) -> dict | None:
    """The user for these credentials, or None."""
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE email = ?", (clean_email(email),)
        ).fetchone()
    if row is None:
        check_password(password, _DUMMY_HASH)
        return None
    if not check_password(password, row["password_hash"]):
        return None
    return _row_to_user(row)


def get_user(user_id: str, db_path: Path | None = None) -> dict | None:
    with closing(connect(db_path)) as connection:
        row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _row_to_user(row) if row else None


def get_user_by_email(email: str, db_path: Path | None = None) -> dict | None:
    """The account for an address, or None."""
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE email = ?", (clean_email(email),)
        ).fetchone()
    return _row_to_user(row) if row else None


def list_users(db_path: Path | None = None) -> list[dict]:
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT * FROM users ORDER BY created_at DESC"
        ).fetchall()
    return [_row_to_user(row) for row in rows]


def ensure_admin(db_path: Path | None = None) -> str:
    """Create the admin account from the settings, or refresh it.

    Returns an empty string on success, or a message saying why no admin was
    made, so the app can show it instead of leaving the operator guessing.
    """
    email = clean_email(config.ADMIN_EMAIL)
    password = config.ADMIN_PASSWORD
    if not email or not password:
        return ""

    error = validate(email, password)
    if error:
        # A weak password must never become a working admin login.
        return f"ADMIN_PASSWORD is not usable: {error}"

    with closing(connect(db_path)) as connection:
        row = connection.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

    if row is None:
        user, error = create_user(
            email, password, name="Admin", is_admin=True, db_path=db_path
        )
        if user is None:
            return error
    elif not check_password(password, row["password_hash"]) or not row["is_admin"]:
        # Only when it differs: this runs on the first load of every session, and
        # a 600k-iteration hash each time is pure latency.
        with closing(connect(db_path)) as connection, connection:
            connection.execute(
                "UPDATE users SET password_hash = ?, is_admin = 1 WHERE id = ?",
                (hash_password(password), row["id"]),
            )

    # Only one admin. A stale admin row from an earlier ADMIN_EMAIL would
    # otherwise keep full access to every account's history for ever.
    with closing(connect(db_path)) as connection, connection:
        connection.execute(
            "UPDATE users SET is_admin = 0 WHERE is_admin = 1 AND email <> ?", (email,)
        )
    return ""
