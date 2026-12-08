"""Where runs go: SQLite first, Supabase if you configured it.

The local database is the truth and Supabase is a copy, so a Supabase hiccup
never loses a run. The same table shape is in sql/schema.sql.
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import requests

from . import config, exports

COLUMNS = (
    "id, doc_name, created_at, status, words, chunks, outputs_count, "
    "avg_score, cost_inr, tokens_in, tokens_out, duration_ms, depth, payload, "
    "user_id, outputs"
)

CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS runs (
    id            TEXT PRIMARY KEY,
    doc_name      TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    status        TEXT NOT NULL,
    words         INTEGER NOT NULL DEFAULT 0,
    chunks        INTEGER NOT NULL DEFAULT 0,
    outputs_count INTEGER NOT NULL DEFAULT 0,
    avg_score     REAL,
    cost_inr      REAL NOT NULL DEFAULT 0,
    tokens_in     INTEGER NOT NULL DEFAULT 0,
    tokens_out    INTEGER NOT NULL DEFAULT 0,
    duration_ms   INTEGER NOT NULL DEFAULT 0,
    depth         TEXT,
    payload       TEXT NOT NULL,
    user_id       TEXT,
    outputs       TEXT NOT NULL DEFAULT ''
)
"""


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    """Open the database, creating the file and table if they are missing."""
    path = Path(db_path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute(CREATE_TABLE)
    _migrate(connection)
    connection.commit()
    return connection


def _migrate(connection: sqlite3.Connection) -> None:
    """Add the columns that were introduced after the first version."""
    existing = {row["name"] for row in connection.execute("PRAGMA table_info(runs)")}
    if "user_id" not in existing:
        connection.execute("ALTER TABLE runs ADD COLUMN user_id TEXT")
    if "outputs" not in existing:
        connection.execute("ALTER TABLE runs ADD COLUMN outputs TEXT NOT NULL DEFAULT ''")


def save_run(
    record: dict,
    db_path: Path | None = None,
    supabase: bool = True,
    keep_payload: bool = True,
    user_id: str | None = None,
) -> bool:
    """Save one run locally, then try Supabase. Returns True if the local save worked."""
    row = to_row(record, user_id=user_id)
    if not keep_payload:
        row["payload"] = json.dumps({"id": row["id"], "status": row["status"]})

    names = [name.strip() for name in COLUMNS.split(",")]
    placeholders = ",".join("?" for _ in names)
    try:
        with closing(connect(db_path)) as connection, connection:
            connection.execute(
                f"INSERT OR REPLACE INTO runs ({COLUMNS}) VALUES ({placeholders})",
                tuple(row[name] for name in names),
            )
    except sqlite3.Error:
        # A broken local database is a real problem, so report it to the caller.
        return False

    if supabase and config.SUPABASE_URL and config.SUPABASE_KEY:
        push_to_supabase(record)

    return True


def push_to_supabase(record: dict) -> bool:
    """Copy a run into Supabase. Returns False on any failure, never raises."""
    row = to_row(record)
    body = {key: row[key] for key in row if key != "payload"}
    body["payload"] = json.loads(row["payload"])

    try:
        response = requests.post(
            f"{config.SUPABASE_URL}/rest/v1/runs",
            headers={
                "apikey": config.SUPABASE_KEY,
                "Authorization": f"Bearer {config.SUPABASE_KEY}",
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates",
            },
            json=body,
            timeout=10,
        )
        return response.status_code in (200, 201, 204)
    except requests.RequestException:
        return False


def to_row(record: dict, user_id: str | None = None) -> dict:
    """Flatten a run record into the columns of the runs table."""
    scores = [
        item["score"]
        for item in record.get("outputs", {}).values()
        if isinstance(item.get("score"), int)
    ]
    return {
        "id": record.get("id", ""),
        "doc_name": record.get("doc_name", ""),
        "created_at": record.get("created_at", ""),
        "status": record.get("status", "unknown"),
        "words": int(record.get("words", 0)),
        "chunks": int(record.get("chunks", 0)),
        "outputs_count": len(record.get("outputs", {})),
        "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
        "cost_inr": float(record.get("usage", {}).get("cost_inr", 0.0)),
        "tokens_in": int(record.get("usage", {}).get("prompt_tokens", 0)),
        "tokens_out": int(record.get("usage", {}).get("completion_tokens", 0)),
        "duration_ms": int(record.get("duration_ms", 0)),
        "depth": record.get("plan", {}).get("depth", ""),
        "payload": json.dumps(record, ensure_ascii=False),
        "user_id": user_id,
        "outputs": json.dumps(sorted(record.get("outputs", {})), ensure_ascii=False),
    }


def list_runs(
    limit: int = 50, db_path: Path | None = None, user_id: str | None = None
) -> list[dict]:
    """The most recent runs, newest first, without the payload."""
    where, params = ("WHERE user_id = ?", [user_id]) if user_id else ("", [])
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT id, doc_name, created_at, status, words, outputs_count, avg_score, "
            f"cost_inr, duration_ms, depth, user_id FROM runs {where} "
            "ORDER BY created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_run(run_id: str, db_path: Path | None = None) -> dict | None:
    """One full run, payload included, or None."""
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT payload FROM runs WHERE id = ?", (run_id,)
        ).fetchone()
    if row is None:
        return None
    return json.loads(row["payload"])


def runs_as_csv(db_path: Path | None = None, user_id: str | None = None) -> str:
    """Every run as CSV text. Pass user_id to export one account's runs."""
    where, params = ("WHERE user_id = ?", (user_id,)) if user_id else ("", ())
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT id, doc_name, created_at, status, words, chunks, outputs_count, "
            f"avg_score, cost_inr, tokens_in, tokens_out, duration_ms, depth FROM runs {where} "
            "ORDER BY created_at",
            params,
        ).fetchall()

    headers = [
        "id",
        "doc_name",
        "created_at",
        "status",
        "words",
        "chunks",
        "outputs_count",
        "avg_score",
        "cost_inr",
        "tokens_in",
        "tokens_out",
        "duration_ms",
        "depth",
    ]
    lines = [",".join(headers)]
    for row in rows:
        values = []
        for key in headers:
            value = row[key]
            text = exports.csv_safe(value)
            if "," in text or '"' in text or "\n" in text:
                text = '"' + text.replace('"', '""') + '"'
            values.append(text)
        lines.append(",".join(values))
    return "\n".join(lines) + "\n"


def stats(db_path: Path | None = None, user_id: str | None = None) -> dict:
    """The four numbers the app header and the history tab show."""
    where, params = ("WHERE user_id = ?", (user_id,)) if user_id else ("", ())
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS runs, COALESCE(SUM(outputs_count),0) AS outputs, "
            "COALESCE(AVG(avg_score),0) AS score, COALESCE(SUM(cost_inr),0) AS cost "
            f"FROM runs {where}",
            params,
        ).fetchone()
    return {
        "runs": row["runs"],
        "outputs": row["outputs"],
        "avg_score": round(row["score"], 2),
        "cost_inr": round(row["cost"], 4),
    }


def _table_exists(connection: sqlite3.Connection, name: str) -> bool:
    row = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
    ).fetchone()
    return row is not None


def usage_by_output(db_path: Path | None = None) -> list[dict]:
    """How many runs asked for each output type, most used first."""
    counts: dict[str, int] = {}
    with closing(connect(db_path)) as connection:
        rows = connection.execute("SELECT outputs FROM runs").fetchall()
    for row in rows:
        try:
            names = json.loads(row["outputs"] or "[]")
        except ValueError:
            continue
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    return [
        {"output": name, "runs": count}
        for name, count in sorted(counts.items(), key=lambda item: -item[1])
    ]


def cost_by_day(db_path: Path | None = None) -> list[dict]:
    """Runs and cost per day, oldest first."""
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS runs, "
            "SUM(cost_inr) AS cost FROM runs GROUP BY day ORDER BY day"
        ).fetchall()
    return [
        {"day": row["day"], "runs": row["runs"], "cost": round(row["cost"] or 0, 4)}
        for row in rows
    ]


def status_counts(db_path: Path | None = None) -> list[dict]:
    """How many runs ended ok, partial or failed."""
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT status, COUNT(*) AS runs FROM runs GROUP BY status ORDER BY runs DESC"
        ).fetchall()
    return [{"status": row["status"], "runs": row["runs"]} for row in rows]


def top_documents(limit: int = 10, db_path: Path | None = None) -> list[dict]:
    """The documents that were run most often."""
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT doc_name, COUNT(*) AS runs, SUM(cost_inr) AS cost FROM runs "
            "GROUP BY doc_name ORDER BY runs DESC, doc_name LIMIT ?",
            (limit,),
        ).fetchall()
    return [
        {"document": row["doc_name"], "runs": row["runs"], "cost": round(row["cost"] or 0, 4)}
        for row in rows
    ]


def per_user(db_path: Path | None = None) -> list[dict]:
    """Every account with its run count and spend."""
    with closing(connect(db_path)) as connection:
        if not _table_exists(connection, "users"):
            return []
        rows = connection.execute(
            "SELECT u.name AS name, u.email AS email, u.is_admin AS is_admin, "
            "COUNT(r.id) AS runs, COALESCE(SUM(r.cost_inr), 0) AS cost, "
            "MAX(r.created_at) AS last_run "
            "FROM users u LEFT JOIN runs r ON r.user_id = u.id "
            "GROUP BY u.id ORDER BY runs DESC, u.email"
        ).fetchall()
    return [
        {
            "name": row["name"] or "-",
            "email": row["email"],
            "admin": bool(row["is_admin"]),
            "runs": row["runs"],
            "cost": round(row["cost"] or 0, 4),
            "last_run": (row["last_run"] or "")[:16].replace("T", " "),
        }
        for row in rows
    ]


def count_users(db_path: Path | None = None) -> int:
    with closing(connect(db_path)) as connection:
        if not _table_exists(connection, "users"):
            return 0
        return connection.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


def admin_overview(db_path: Path | None = None) -> dict:
    """Everything the admin tab shows, in one call."""
    totals = stats(db_path=db_path)
    return {
        "totals": totals,
        "users": count_users(db_path=db_path),
        "by_output": usage_by_output(db_path=db_path),
        "by_day": cost_by_day(db_path=db_path),
        "by_status": status_counts(db_path=db_path),
        "top_documents": top_documents(db_path=db_path),
        "per_user": per_user(db_path=db_path),
        "recent": list_runs(limit=25, db_path=db_path),
    }
