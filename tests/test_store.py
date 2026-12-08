"""Tests for the run store: local SQLite, per-user history and the CSV export."""

import sqlite3

from pipeline import store


def sample_record(run_id="abc123"):
    return {
        "id": run_id,
        "doc_name": "pilot.pdf",
        "created_at": "2026-11-19T09:00:00+00:00",
        "status": "ok",
        "words": 1200,
        "chunks": 3,
        "plan": {"outputs": ["summary", "quiz"], "depth": "standard", "reason": "r"},
        "outputs": {
            "summary": {"object": {"summary": "s"}, "score": 5, "status": "ok"},
            "quiz": {"object": {"questions": []}, "score": 3, "status": "flagged"},
        },
        "translation": None,
        "trace": [],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "cost_inr": 0.0125, "calls": 4},
        "duration_ms": 4200,
    }


def test_a_run_is_saved_and_read_back(temp_db):
    record = sample_record()
    assert store.save_run(record, db_path=temp_db, user_id="user-a") is True

    fetched = store.get_run("abc123", "user-a", db_path=temp_db)
    assert fetched["doc_name"] == "pilot.pdf"
    assert fetched["outputs"]["summary"]["score"] == 5


def test_scalar_columns_are_derived_from_the_record(temp_db):
    """The scalar columns are computed here, not in the admin view."""
    store.save_run(sample_record(), db_path=temp_db, user_id="user-a")
    row = store.list_runs(db_path=temp_db, all_users=True)[0]
    assert row["outputs_count"] == 2
    assert row["avg_score"] == 4.0  # (5 + 3) / 2
    assert row["cost_inr"] == 0.0125
    assert row["depth"] == "standard"


def test_saving_twice_updates_rather_than_duplicates(temp_db):
    store.save_run(sample_record(), db_path=temp_db, user_id="user-a")
    changed = sample_record()
    changed["status"] = "partial"
    store.save_run(changed, db_path=temp_db)
    runs = store.list_runs(db_path=temp_db, all_users=True)
    assert len(runs) == 1
    assert runs[0]["status"] == "partial"


def test_the_csv_has_a_header_and_a_row_per_run(temp_db):
    store.save_run(sample_record("one"), db_path=temp_db)
    store.save_run(sample_record("two"), db_path=temp_db)
    csv_text = store.runs_as_csv(db_path=temp_db, all_users=True)
    lines = [line for line in csv_text.strip().splitlines() if line]
    assert lines[0].startswith("id,doc_name,created_at,status")
    assert len(lines) == 3


def test_a_document_name_with_a_comma_is_quoted(temp_db):
    """A comma inside a value must be quoted, or the CSV splits the row."""
    record = sample_record()
    record["doc_name"] = "annual report, 2025.pdf"
    store.save_run(record, db_path=temp_db, user_id="user-a")
    csv_text = store.runs_as_csv(db_path=temp_db, all_users=True)
    assert '"annual report, 2025.pdf"' in csv_text


def test_stats_add_up(temp_db):
    store.save_run(sample_record("one"), db_path=temp_db)
    store.save_run(sample_record("two"), db_path=temp_db)
    summary = store.stats(db_path=temp_db, all_users=True)
    assert summary["runs"] == 2
    assert summary["outputs"] == 4
    assert summary["avg_score"] == 4.0


def test_supabase_is_skipped_when_not_configured(temp_db, monkeypatch):
    """With no Supabase settings, saving must not attempt a network call.

    Asserting the absence of the call, not the return value: save_run returns
    True either way, so a return-value assertion cannot see a missing guard.
    """
    monkeypatch.setattr(store.config, "SUPABASE_URL", "")
    monkeypatch.setattr(store.config, "SUPABASE_KEY", "")
    calls = []
    monkeypatch.setattr(store.requests, "post", lambda *a, **k: calls.append(a))

    assert store.save_run(sample_record(), db_path=temp_db, user_id="user-a") is True
    assert calls == []


def test_a_configured_supabase_is_attempted(temp_db, monkeypatch):
    monkeypatch.setattr(store.config, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(store.config, "SUPABASE_KEY", "key")
    calls = []

    class Response:
        status_code = 201

    monkeypatch.setattr(store.requests, "post", lambda *a, **k: calls.append(a) or Response())
    assert store.save_run(sample_record(), db_path=temp_db, user_id="user-a") is True
    assert len(calls) == 1


def test_keep_payload_false_stores_scalars_only(temp_db):
    """The history table needs counts, not the document text."""
    record = sample_record()
    record["doc_name"] = "pilot.txt"
    store.save_run(record, db_path=temp_db, supabase=False, keep_payload=False,
                   user_id="user-a")
    fetched = store.get_run("abc123", "user-a", db_path=temp_db)
    assert "outputs" not in fetched
    assert fetched["status"] == record["status"]


def test_a_csv_cell_starting_with_an_equals_sign_is_neutralised(temp_db):
    """Otherwise a filename becomes a formula when the CSV is opened."""
    record = sample_record()
    record["doc_name"] = "=cmd|' /C calc'!A0.pdf"
    store.save_run(record, db_path=temp_db, user_id="user-a")
    csv_text = store.runs_as_csv(db_path=temp_db, all_users=True)
    assert "'=cmd" in csv_text
    assert ",=cmd" not in csv_text


def test_a_dead_supabase_does_not_lose_the_run(temp_db, monkeypatch):
    """The local save is the truth; a network failure must not change that."""
    monkeypatch.setattr(store.config, "SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setattr(store.config, "SUPABASE_KEY", "key")

    import requests

    def explode(*args, **kwargs):
        raise requests.RequestException("no route to host")

    monkeypatch.setattr(store.requests, "post", explode)
    assert store.save_run(sample_record(), db_path=temp_db, user_id="user-a") is True
    assert store.get_run("abc123", "user-a", db_path=temp_db) is not None


def test_configured_paths_are_always_absolute(monkeypatch):
    """A relative OUTPUT_DIR in .env must not break a run from another folder."""
    from pipeline import config

    monkeypatch.setenv("OUTPUT_DIR", "outputs")
    monkeypatch.setenv("DB_PATH", "data/runs.db")
    assert config._path("OUTPUT_DIR", "unused").is_absolute()
    assert config._path("DB_PATH", "unused").is_absolute()
    assert config._path("OUTPUT_DIR", "unused") == config.ROOT / "outputs"


def test_the_cli_paths_can_be_printed_relative_to_the_project():
    """The crash a Windows run hit: relative_to() on a relative path."""
    from pipeline import config

    assert config.OUTPUT_DIR.is_relative_to(config.ROOT)
    assert config.DB_PATH.is_relative_to(config.ROOT)


def test_a_query_without_a_user_is_refused(temp_db):
    """Fail closed: a forgotten user_id must raise, not return everyone."""
    import pytest

    store.save_run(sample_record(), db_path=temp_db, user_id="user-a")
    with pytest.raises(ValueError):
        store.list_runs(db_path=temp_db)
    with pytest.raises(ValueError):
        store.stats(db_path=temp_db)
    with pytest.raises(ValueError):
        store.runs_as_csv(db_path=temp_db)


def test_a_partial_save_keeps_the_fields_it_does_not_carry(temp_db):
    """INSERT OR REPLACE deletes the row, so a partial record must merge."""
    store.save_run(sample_record("x1"), db_path=temp_db, user_id="user-a")
    store.save_run({"id": "x1", "status": "partial"}, db_path=temp_db, user_id="user-a")

    row = store.list_runs(db_path=temp_db, user_id="user-a")[0]
    assert row["status"] == "partial"
    assert row["cost_inr"] == 0.0125
    assert row["outputs_count"] == 2
    assert row["user_id"] == "user-a"


def test_a_record_with_an_explicit_null_does_not_raise(temp_db):
    assert store.save_run({"id": "n1", "plan": None, "outputs": None}, db_path=temp_db)


def test_runs_are_kept_per_user(temp_db):
    store.save_run(sample_record("run-a"), db_path=temp_db, user_id="user-a")
    store.save_run(sample_record("run-b"), db_path=temp_db, user_id="user-b")

    mine = store.list_runs(db_path=temp_db, user_id="user-a")
    assert [row["id"] for row in mine] == ["run-a"]
    assert len(store.list_runs(db_path=temp_db, all_users=True)) == 2


def test_stats_and_the_csv_export_can_be_limited_to_one_user(temp_db):
    store.save_run(sample_record("run-a"), db_path=temp_db, user_id="user-a")
    store.save_run(sample_record("run-b"), db_path=temp_db, user_id="user-b")

    assert store.stats(db_path=temp_db, user_id="user-a")["runs"] == 1
    csv_text = store.runs_as_csv(db_path=temp_db, user_id="user-a")
    assert "run-a" in csv_text
    assert "run-b" not in csv_text


def test_an_older_database_gains_the_new_columns(tmp_path):
    """A database made before accounts existed must still open."""
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE runs (id TEXT PRIMARY KEY, doc_name TEXT NOT NULL, "
        "created_at TEXT NOT NULL, status TEXT NOT NULL, words INTEGER NOT NULL DEFAULT 0, "
        "chunks INTEGER NOT NULL DEFAULT 0, outputs_count INTEGER NOT NULL DEFAULT 0, "
        "avg_score REAL, cost_inr REAL NOT NULL DEFAULT 0, "
        "tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0, "
        "duration_ms INTEGER NOT NULL DEFAULT 0, depth TEXT, payload TEXT NOT NULL)"
    )
    connection.commit()
    connection.close()

    assert store.save_run(sample_record(), db_path=path, user_id="user-a") is True
    rows = store.list_runs(db_path=path, user_id="user-a")
    assert len(rows) == 1


def test_usage_by_output_counts_each_type(temp_db):
    store.save_run(sample_record("run-a"), db_path=temp_db, user_id="user-a")
    store.save_run(sample_record("run-b"), db_path=temp_db, user_id="user-b")

    usage = {row["output"]: row["runs"] for row in store.usage_by_output(db_path=temp_db)}
    assert usage == {"quiz": 2, "summary": 2}


def test_the_admin_overview_has_every_section(temp_db):
    store.save_run(sample_record(), db_path=temp_db, user_id="user-a")
    overview = store.admin_overview(db_path=temp_db)

    assert overview["totals"]["runs"] == 1
    assert overview["by_output"]
    assert overview["by_day"][0]["day"] == "2026-11-19"
    assert overview["by_status"] == [{"status": "ok", "runs": 1}]
    assert overview["top_documents"][0]["document"] == "pilot.pdf"
    assert overview["recent"]


def test_the_admin_overview_works_before_any_account_exists(temp_db):
    """The users table may not exist yet; the dashboard must not raise."""
    store.save_run(sample_record(), db_path=temp_db, user_id="user-a")
    overview = store.admin_overview(db_path=temp_db)
    assert overview["users"] == 0
    assert overview["per_user"] == []


def test_a_run_can_only_be_opened_by_its_owner(temp_db):
    """The History tab reopens a past run, so get_run must check the owner."""
    store.save_run(sample_record("run-a"), db_path=temp_db, user_id="user-a")

    assert store.get_run("run-a", db_path=temp_db, user_id="user-a") is not None
    assert store.get_run("run-a", db_path=temp_db, user_id="user-b") is None
    assert store.get_run("missing", db_path=temp_db, user_id="user-a") is None


def test_runs_today_counts_only_this_account(temp_db):
    from datetime import UTC, datetime

    today = datetime.now(UTC).isoformat(timespec="seconds")
    for run_id, owner in (("run-a", "user-a"), ("run-b", "user-b")):
        record = sample_record(run_id)
        record["created_at"] = today
        store.save_run(record, db_path=temp_db, user_id=owner)

    old = sample_record("run-old")
    old["created_at"] = "2020-01-01T09:00:00+00:00"
    store.save_run(old, db_path=temp_db, user_id="user-a")

    assert store.runs_today("user-a", db_path=temp_db) == 1
    assert store.runs_today("user-b", db_path=temp_db) == 1
    assert store.runs_today("user-c", db_path=temp_db) == 0


def test_a_failed_run_is_not_charged_to_the_daily_allowance(temp_db):
    from datetime import UTC, datetime

    today = datetime.now(UTC).isoformat(timespec="seconds")
    failed = sample_record("run-f")
    failed["created_at"] = today
    failed["status"] = "failed"
    failed["outputs"] = {}
    store.save_run(failed, db_path=temp_db, user_id="user-a")

    ok = sample_record("run-ok")
    ok["created_at"] = today
    store.save_run(ok, db_path=temp_db, user_id="user-a")

    assert store.runs_today("user-a", db_path=temp_db) == 1
