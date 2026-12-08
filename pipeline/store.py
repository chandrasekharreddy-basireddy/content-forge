"""Where runs go: SQLite first, Supabase if you configured it.

The local database is the truth and Supabase is a copy, so a Supabase hiccup
never loses a run. The same table shape is in sql/schema.sql.
"""

import json
import logging
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

import requests

from . import config, exports

log = logging.getLogger("content_forge.store")

COLUMNS = (
    "id, doc_name, created_at, status, words, chunks, outputs_count, "
    "avg_score, cost_inr, tokens_in, tokens_out, duration_ms, depth, payload, "
    "user_id, outputs"
)

INDEXES = (
    "CREATE INDEX IF NOT EXISTS runs_user_created ON runs (user_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS runs_created ON runs (created_at DESC)",
)

CREATE_CACHE = """
CREATE TABLE IF NOT EXISTS extract_cache (
    key        TEXT PRIMARY KEY,
    facts      TEXT NOT NULL,
    numbers    TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""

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
    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row
    # Several Streamlit sessions share one process and one file.
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=30000")
    connection.execute(CREATE_TABLE)
    connection.execute(CREATE_CACHE)
    _migrate(connection)
    for statement in INDEXES:
        connection.execute(statement)
    connection.commit()
    return connection


def _migrate(connection: sqlite3.Connection) -> None:
    """Add the columns that were introduced after the first version."""
    existing = {row["name"] for row in connection.execute("PRAGMA table_info(runs)")}
    for name, ddl in (
        ("user_id", "ALTER TABLE runs ADD COLUMN user_id TEXT"),
        ("outputs", "ALTER TABLE runs ADD COLUMN outputs TEXT NOT NULL DEFAULT ''"),
    ):
        if name in existing:
            continue
        try:
            connection.execute(ddl)
        except sqlite3.OperationalError:
            # Another connection added it between the check and the ALTER.
            pass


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
            # INSERT OR REPLACE deletes the old row, so a record that carries
            # only a few fields would zero the rest. Keep what it omits.
            existing = connection.execute(
                "SELECT * FROM runs WHERE id = ?", (row["id"],)
            ).fetchone()
            if existing is not None:
                if "usage" not in record:
                    for key in ("cost_inr", "tokens_in", "tokens_out"):
                        row[key] = existing[key]
                if "outputs" not in record:
                    for key in ("outputs_count", "avg_score", "outputs", "payload"):
                        row[key] = existing[key]
                if "plan" not in record:
                    row["depth"] = existing["depth"]
                if user_id is None:
                    row["user_id"] = existing["user_id"]

            connection.execute(
                f"INSERT OR REPLACE INTO runs ({COLUMNS}) VALUES ({placeholders})",
                tuple(row[name] for name in names),
            )
    except sqlite3.Error as exc:
        # A broken local database is a real problem, so report it to the caller.
        log.warning("could not save run %s: %s", row.get("id"), exc)
        return False

    if supabase and config.SUPABASE_URL and config.SUPABASE_KEY:
        push_to_supabase(row)

    return True


def push_to_supabase(row: dict) -> bool:
    """Copy one row into Supabase. Returns False on any failure, never raises."""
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
    outputs = record.get("outputs") or {}
    plan = record.get("plan") or {}
    usage = record.get("usage") or {}
    scores = [
        item["score"]
        for item in outputs.values()
        if isinstance(item, dict) and isinstance(item.get("score"), int)
    ]
    return {
        "id": record.get("id", ""),
        "doc_name": record.get("doc_name", ""),
        "created_at": record.get("created_at", ""),
        "status": record.get("status", "unknown"),
        "words": int(record.get("words", 0)),
        "chunks": int(record.get("chunks", 0)),
        "outputs_count": len(outputs),
        "avg_score": round(sum(scores) / len(scores), 2) if scores else None,
        "cost_inr": float(usage.get("cost_inr", 0.0)),
        "tokens_in": int(usage.get("prompt_tokens", 0)),
        "tokens_out": int(usage.get("completion_tokens", 0)),
        "duration_ms": int(record.get("duration_ms", 0)),
        "depth": plan.get("depth", ""),
        "payload": json.dumps(record, ensure_ascii=False),
        "user_id": user_id,
        "outputs": json.dumps(sorted(outputs), ensure_ascii=False),
    }


def _scope(user_id: str | None, all_users: bool) -> tuple[str, list]:
    """The WHERE clause for a query, refusing to return every user by accident."""
    if user_id:
        return "WHERE user_id = ?", [user_id]
    if all_users:
        return "", []
    raise ValueError("pass a user_id, or all_users=True for the admin view")


def list_runs(
    limit: int = 50,
    db_path: Path | None = None,
    user_id: str | None = None,
    all_users: bool = False,
) -> list[dict]:
    """The most recent runs, newest first, without the payload."""
    where, params = _scope(user_id, all_users)
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT id, doc_name, created_at, status, words, outputs_count, avg_score, "
            f"cost_inr, duration_ms, depth, user_id FROM runs {where} "
            "ORDER BY created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_run(run_id: str, user_id: str, db_path: Path | None = None) -> dict | None:
    """One full run, payload included, or None.

    The owner is required: a caller that forgot it used to get anybody's run.
    """
    sql = "SELECT payload FROM runs WHERE id = ? AND user_id = ?"
    params: tuple = (run_id, user_id)
    with closing(connect(db_path)) as connection:
        row = connection.execute(sql, params).fetchone()
    if row is None:
        return None
    return json.loads(row["payload"])


def runs_as_csv(
    db_path: Path | None = None, user_id: str | None = None, all_users: bool = False
) -> str:
    """Runs as CSV text. Pass user_id for one account, all_users for the admin export."""
    where, params = _scope(user_id, all_users)
    params = tuple(params)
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


def stats(
    db_path: Path | None = None, user_id: str | None = None, all_users: bool = False
) -> dict:
    """The four numbers the app header and the history tab show."""
    where, params = _scope(user_id, all_users)
    params = tuple(params)
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS runs, COALESCE(SUM(outputs_count),0) AS outputs, "
            "COALESCE(AVG(avg_score),0) AS score, COALESCE(SUM(cost_inr),0) AS cost, "
            "COUNT(avg_score) AS scored "
            f"FROM runs {where}",
            params,
        ).fetchone()
    return {
        "runs": row["runs"],
        "outputs": row["outputs"],
        "avg_score": round(row["score"], 2),
        "cost_inr": round(row["cost"], 4),
        "scored": row["scored"],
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
        if not isinstance(names, list):
            continue
        for name in names:
            if isinstance(name, str):
                counts[name] = counts.get(name, 0) + 1
    return [
        {"output": name, "runs": count}
        for name, count in sorted(counts.items(), key=lambda item: -item[1])
    ]


def cost_by_day(db_path: Path | None = None) -> list[dict]:
    """Runs and cost per day, oldest first, grouped in local time.

    Timestamps are stored in UTC, so the offset moves an 01:00 IST run into the
    right day instead of the one before.
    """
    offset = f"{config.TZ_OFFSET_MINUTES:+d} minutes"
    with closing(connect(db_path)) as connection:
        rows = connection.execute(
            "SELECT date(created_at, ?) AS day, COUNT(*) AS runs, "
            "SUM(cost_inr) AS cost FROM runs "
            "WHERE created_at <> '' GROUP BY day ORDER BY day",
            (offset,),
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
    people = [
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

    # Runs saved before accounts existed have no owner. They count in the
    # header, so they need a row here or the two numbers do not add up.
    with closing(connect(db_path)) as connection:
        orphans = connection.execute(
            "SELECT COUNT(*) AS runs, COALESCE(SUM(cost_inr), 0) AS cost FROM runs "
            "WHERE user_id IS NULL OR user_id NOT IN (SELECT id FROM users)"
        ).fetchone()
    if orphans["runs"]:
        people.append(
            {
                "name": "Unassigned",
                "email": "(saved before accounts)",
                "admin": False,
                "runs": orphans["runs"],
                "cost": round(orphans["cost"] or 0, 4),
                "last_run": "",
            }
        )
    return people


def runs_today(user_id: str, db_path: Path | None = None) -> int:
    """Runs this account made today that produced something.

    A failed run is not charged to the allowance: being locked out after twenty
    failures, with nothing to show for them, is the worst outcome available.
    """
    offset = f"{config.TZ_OFFSET_MINUTES:+d} minutes"
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS n FROM runs WHERE user_id = ? "
            "AND status <> 'failed' AND outputs_count > 0 "
            "AND date(created_at, ?) = date('now', ?)",
            (user_id, offset, offset),
        ).fetchone()
    return row["n"]


def global_today(db_path: Path | None = None) -> dict:
    """Runs and rupees spent today across every account."""
    offset = f"{config.TZ_OFFSET_MINUTES:+d} minutes"
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS runs, COALESCE(SUM(cost_inr), 0) AS cost FROM runs "
            "WHERE status <> 'failed' AND date(created_at, ?) = date('now', ?)",
            (offset, offset),
        ).fetchone()
    return {"runs": row["runs"], "cost": round(row["cost"], 4)}


def count_users(db_path: Path | None = None) -> int:
    """How many accounts exist, for the admin totals."""
    with closing(connect(db_path)) as connection:
        if not _table_exists(connection, "users"):
            return 0
        return connection.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


def admin_overview(db_path: Path | None = None) -> dict:
    """Everything the admin tab shows, in one call.

    Each section is guarded on its own: one odd row must not blank the page.
    """

    def safe(function, default):
        try:
            return function(db_path=db_path)
        except Exception:  # noqa: BLE001 - a chart must not take the tab down
            log.exception("admin section failed")
            return default

    return {
        "totals": safe(
            lambda db_path: stats(db_path=db_path, all_users=True),
            {"runs": 0, "outputs": 0, "avg_score": 0, "cost_inr": 0, "scored": 0},
        ),
        "users": safe(count_users, 0),
        "by_output": safe(usage_by_output, []),
        "by_day": safe(cost_by_day, []),
        "by_status": safe(status_counts, []),
        "top_documents": safe(top_documents, []),
        "per_user": safe(per_user, []),
        "recent": safe(lambda db_path: list_runs(limit=25, db_path=db_path, all_users=True), []),
    }


def cache_get(key: str, db_path: Path | None = None) -> dict | None:
    """Facts extracted earlier for the same text and settings, or None."""
    with closing(connect(db_path)) as connection:
        row = connection.execute(
            "SELECT facts, numbers FROM extract_cache WHERE key = ?", (key,)
        ).fetchone()
    if row is None:
        return None
    try:
        return {"facts": json.loads(row["facts"]), "numbers": json.loads(row["numbers"])}
    except ValueError:
        return None


def cache_put(key: str, facts: list[str], numbers: list[str], db_path: Path | None = None) -> None:
    """Remember one group's facts, so a second run does not pay for it again."""
    try:
        with closing(connect(db_path)) as connection, connection:
            connection.execute(
                "INSERT OR REPLACE INTO extract_cache (key, facts, numbers, created_at) "
                "VALUES (?,?,?,?)",
                (
                    key,
                    json.dumps(facts, ensure_ascii=False),
                    json.dumps(numbers, ensure_ascii=False),
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
    except sqlite3.Error as exc:
        log.warning("could not cache facts: %s", exc)


def purge_old_payloads(days: int, db_path: Path | None = None) -> int:
    """Forget the content of runs older than "days", keeping their counters."""
    if days <= 0:
        return 0
    offset = f"{days} days"
    with closing(connect(db_path)) as connection, connection:
        cursor = connection.execute(
            "UPDATE runs SET payload = '{}' "
            "WHERE payload <> '{}' AND created_at < datetime('now', ?)",
            (f"-{offset}",),
        )
    return cursor.rowcount
