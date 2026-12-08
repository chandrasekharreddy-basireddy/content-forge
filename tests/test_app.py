"""Tests for the Streamlit screens, run headlessly with AppTest.

These are the only tests that import app.py, so they are what catches a broken
login before it reaches the deployed link.
"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from pipeline import auth, config

APP = Path(__file__).resolve().parent.parent / "app.py"

# Widget order on the login screen: 0 login email, 1 login password,
# 2 sign-up name, 3 sign-up email, 4 sign-up password, 5 confirm password.
# Buttons: 0 Log in, 1 Create account.


@pytest.fixture
def app_db(temp_db, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", temp_db)
    monkeypatch.setattr(config, "ADMIN_EMAIL", "")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "")
    return temp_db


def boot() -> AppTest:
    return AppTest.from_file(str(APP), default_timeout=60).run()


def sign_up(at: AppTest, name="Asha", email="asha@example.com", password="secret123"):
    at.text_input[2].set_value(name)
    at.text_input[3].set_value(email)
    at.text_input[4].set_value(password)
    at.text_input[5].set_value(password)
    at.button[1].click()
    return at.run()


def log_in(at: AppTest, email: str, password: str):
    at.text_input[0].set_value(email)
    at.text_input[1].set_value(password)
    at.button[0].click()
    return at.run()


def test_the_app_starts_on_the_login_screen(app_db):
    at = boot()
    assert not at.exception
    assert [tab.label for tab in at.tabs] == ["Log in", "Create account"]


def test_signing_up_creates_the_account_and_opens_the_app(app_db):
    at = sign_up(boot())

    assert not at.exception
    assert [tab.label for tab in at.tabs] == ["Build", "History"]
    assert at.session_state["user"]["email"] == "asha@example.com"
    assert auth.authenticate("asha@example.com", "secret123", db_path=app_db) is not None


def test_a_bad_email_is_refused_on_the_sign_up_form(app_db):
    at = sign_up(boot(), email="asha-at-example")
    assert "email" in " ".join(error.value for error in at.error)
    assert [tab.label for tab in at.tabs] == ["Log in", "Create account"]


def test_a_wrong_password_shows_an_error_and_does_not_log_in(app_db):
    auth.create_user("asha@example.com", "secret123", db_path=app_db)
    at = log_in(boot(), "asha@example.com", "wrongpass")

    assert "Wrong email or password." in " ".join(error.value for error in at.error)
    assert at.session_state["user"] is None


def test_the_right_password_logs_in(app_db):
    auth.create_user("asha@example.com", "secret123", "Asha", db_path=app_db)
    at = log_in(boot(), "asha@example.com", "secret123")

    assert not at.exception
    assert [tab.label for tab in at.tabs] == ["Build", "History"]
    assert at.session_state["user"]["name"] == "Asha"


def test_a_normal_account_never_sees_the_admin_tab(app_db):
    auth.create_user("asha@example.com", "secret123", db_path=app_db)
    at = log_in(boot(), "asha@example.com", "secret123")
    assert "Admin" not in [tab.label for tab in at.tabs]


def test_the_admin_account_gets_the_admin_tab(app_db, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "adminpass123")

    at = log_in(boot(), "admin@example.com", "adminpass123")

    assert not at.exception
    assert [tab.label for tab in at.tabs] == ["Build", "History", "Admin"]


def test_the_admin_tab_survives_an_empty_database(app_db, monkeypatch):
    """No runs yet: the dashboard must say so, not raise."""
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "adminpass123")

    at = log_in(boot(), "admin@example.com", "adminpass123")
    assert not at.exception
    assert any("No runs yet" in info.value for info in at.info)


def test_a_weak_admin_password_is_logged_not_shown(app_db, monkeypatch, caplog):
    """A visitor has no business knowing how the admin account is configured."""
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "short")

    with caplog.at_level("WARNING"):
        at = boot()

    assert not at.exception
    assert not any("at least 8" in error.value for error in at.error)
    assert any("admin configuration" in record.message for record in caplog.records)


def test_logging_out_returns_to_the_login_screen_and_forgets_the_user(app_db):
    auth.create_user("asha@example.com", "secret123", db_path=app_db)
    at = log_in(boot(), "asha@example.com", "secret123")

    logout = [button for button in at.sidebar.button if "Log out" in button.label]
    assert logout, "no log out button in the sidebar"
    at = logout[0].click().run()

    assert [tab.label for tab in at.tabs] == ["Log in", "Create account"]
    assert at.session_state["user"] is None


def test_the_admin_tab_renders_with_runs_in_it(app_db, monkeypatch):
    """The CSV button used to call the export without the admin flag and crash."""
    from fakes import FakeModel

    from pipeline import runner, store

    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    monkeypatch.setattr(config, "ADMIN_PASSWORD", "adminpass123")

    at = log_in(boot(), "admin@example.com", "adminpass123")
    admin = at.session_state["user"]

    text = "The Kaveri river flows through Karnataka and Tamil Nadu. " * 25
    record = runner.run("kaveri.pdf", text, outputs=["summary"], call=FakeModel(scores=[5] * 10))
    store.save_run(record, user_id=admin["id"])

    at = at.run()
    assert not at.exception
    assert any("Download every run as CSV" in b.label for b in at.get("download_button"))
