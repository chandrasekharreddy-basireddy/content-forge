"""Tests for accounts: sign up, log in, and the admin bootstrap."""

import sqlite3

from pipeline import auth, config


def _stored_hash(db_path) -> str:
    connection = sqlite3.connect(db_path)
    try:
        return connection.execute("SELECT password_hash FROM users").fetchone()[0]
    finally:
        connection.close()


def test_a_password_is_salted_so_the_same_password_hashes_differently():
    first = auth.hash_password("secret123")
    second = auth.hash_password("secret123")
    assert first != second
    assert auth.check_password("secret123", first)
    assert auth.check_password("secret123", second)


def test_the_plain_password_is_never_stored(temp_db):
    auth.create_user("asha@example.com", "secret123", "Asha", db_path=temp_db)
    stored = _stored_hash(temp_db)
    assert "secret123" not in stored
    assert stored.startswith("pbkdf2_sha256$")


def test_a_wrong_password_does_not_log_in(temp_db):
    auth.create_user("asha@example.com", "secret123", db_path=temp_db)
    assert auth.authenticate("asha@example.com", "wrongpass", db_path=temp_db) is None


def test_sign_up_then_log_in(temp_db):
    user, error = auth.create_user("asha@example.com", "secret123", "Asha", db_path=temp_db)
    assert error == ""
    assert user["name"] == "Asha"

    again = auth.authenticate("asha@example.com", "secret123", db_path=temp_db)
    assert again["id"] == user["id"]
    assert again["is_admin"] is False


def test_the_same_email_cannot_sign_up_twice(temp_db):
    auth.create_user("asha@example.com", "secret123", db_path=temp_db)
    user, error = auth.create_user("asha@example.com", "otherpass", db_path=temp_db)
    assert user is None
    # Deliberately does not confirm that the address exists.
    assert "could not be created" in error


def test_email_is_case_and_space_insensitive(temp_db):
    auth.create_user("Asha@Example.com ", "secret123", db_path=temp_db)
    assert auth.authenticate("asha@example.com", "secret123", db_path=temp_db) is not None


def test_a_short_password_is_refused(temp_db):
    user, error = auth.create_user("asha@example.com", "short", db_path=temp_db)
    assert user is None
    assert "at least 8" in error


def test_a_bad_email_is_refused(temp_db):
    user, error = auth.create_user("asha-at-example", "secret123", db_path=temp_db)
    assert user is None
    assert "email" in error


def test_a_corrupt_hash_fails_closed():
    assert auth.check_password("secret123", "not-a-hash") is False
    assert auth.check_password("secret123", "") is False


def test_no_admin_exists_without_settings(temp_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_EMAIL", "")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
    assert auth.ensure_admin(db_path=temp_db) == ""
    assert auth.list_users(db_path=temp_db) == []


def test_ensure_admin_creates_the_account(temp_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "adminpass123")
    assert auth.ensure_admin(db_path=temp_db) == ""

    admin = auth.authenticate("admin@example.com", "adminpass123", db_path=temp_db)
    assert admin is not None
    assert admin["is_admin"] is True


def test_ensure_admin_follows_a_changed_password(temp_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "adminpass123")
    auth.ensure_admin(db_path=temp_db)

    monkeypatch.setattr(config, "ADMIN_PASSWORD", "newpassword1")
    auth.ensure_admin(db_path=temp_db)

    assert auth.authenticate("admin@example.com", "adminpass123", db_path=temp_db) is None
    assert auth.authenticate("admin@example.com", "newpassword1", db_path=temp_db) is not None


def test_a_weak_admin_password_is_refused(temp_db, monkeypatch):
    """A one-character ADMIN_PASSWORD must not become a working admin login."""
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "x")
    message = auth.ensure_admin(db_path=temp_db)
    assert "at least 8" in message
    assert auth.authenticate("admin@example.com", "x", db_path=temp_db) is None


def test_a_changed_admin_email_demotes_the_old_one(temp_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_EMAIL", "first@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "adminpass123")
    auth.ensure_admin(db_path=temp_db)

    monkeypatch.setattr(config, "ADMIN_EMAIL", "second@example.com")
    auth.ensure_admin(db_path=temp_db)

    first = auth.authenticate("first@example.com", "adminpass123", db_path=temp_db)
    second = auth.authenticate("second@example.com", "adminpass123", db_path=temp_db)
    assert first["is_admin"] is False
    assert second["is_admin"] is True


def test_nobody_can_sign_up_with_the_admin_address(temp_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    user, error = auth.create_user("admin@example.com", "userpass123", db_path=temp_db)
    assert user is None
    assert "reserved" in error


def test_ensure_admin_does_not_make_a_second_account(temp_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "adminpass123")
    auth.ensure_admin(db_path=temp_db)
    auth.ensure_admin(db_path=temp_db)
    assert len(auth.list_users(db_path=temp_db)) == 1
