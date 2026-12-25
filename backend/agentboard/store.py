"""SQLite adapter. SQL is kept here so parsers and the HTTP contract can survive a storage migration."""

import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from .capture_store import CAPTURE_SCHEMA
from .domain import RawLine, RawTraceEnd, Session
from .input_origin import session_input_origin
from .lineage import expanded, leaves, resolve, same_value, spec
from .producer import classification_exclusion, otlp_producer
from .timestamps import format_timestamp, timestamp_ns

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, agent TEXT NOT NULL, title TEXT NOT NULL,
 started_at TEXT NOT NULL, metadata TEXT NOT NULL, classification TEXT,
 identity_kind TEXT NOT NULL DEFAULT 'session',
 producer TEXT CHECK(producer IS NULL OR producer='agentboard')
);
CREATE INDEX IF NOT EXISTS sessions_started ON sessions(started_at DESC, id);
CREATE TABLE IF NOT EXISTS events (
 row_id INTEGER PRIMARY KEY, id TEXT NOT NULL, session_id TEXT NOT NULL REFERENCES sessions(id),
 sequence INTEGER NOT NULL, kind TEXT NOT NULL, name TEXT NOT NULL,
 start_time TEXT NOT NULL, end_time TEXT, timing TEXT NOT NULL, source TEXT NOT NULL,
 turn_id TEXT, trace_id TEXT, span_id TEXT, parent_span_id TEXT,
 status TEXT NOT NULL, text TEXT NOT NULL, attributes TEXT NOT NULL,
 UNIQUE(session_id, id)
);
CREATE INDEX IF NOT EXISTS events_session ON events(session_id, sequence, row_id);
CREATE INDEX IF NOT EXISTS events_kind ON events(session_id, kind, sequence, row_id);
CREATE INDEX IF NOT EXISTS events_time ON events(session_id, start_time);
CREATE INDEX IF NOT EXISTS events_otel_identity ON events(source, trace_id, span_id);
CREATE INDEX IF NOT EXISTS events_external_id ON events(id);
CREATE TABLE IF NOT EXISTS otlp_session_evidence (
 event_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL, direct_session_id TEXT, evidence TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS otlp_evidence_trace ON otlp_session_evidence(trace_id);
CREATE INDEX IF NOT EXISTS otlp_evidence_session ON otlp_session_evidence(direct_session_id);
CREATE TABLE IF NOT EXISTS raw_imports (
 id INTEGER PRIMARY KEY, session_id TEXT REFERENCES sessions(id),
 sha256 TEXT, mapping_version TEXT, byte_count INTEGER, line_count INTEGER,
 imported_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
 UNIQUE(session_id, sha256, mapping_version)
);
CREATE TABLE IF NOT EXISTS raw_lines (
 import_id INTEGER NOT NULL REFERENCES raw_imports(id) ON DELETE CASCADE,
 sequence INTEGER NOT NULL, content BLOB NOT NULL,
 PRIMARY KEY(import_id, sequence)
);
CREATE TABLE IF NOT EXISTS event_raw_sources (
 event_row_id INTEGER PRIMARY KEY REFERENCES events(row_id) ON DELETE CASCADE,
 import_id INTEGER NOT NULL REFERENCES raw_imports(id) ON DELETE CASCADE,
 line_numbers TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS event_field_sources (
 event_row_id INTEGER NOT NULL REFERENCES events(row_id) ON DELETE CASCADE,
 field TEXT NOT NULL, import_id INTEGER NOT NULL REFERENCES raw_imports(id) ON DELETE CASCADE,
 description TEXT NOT NULL, PRIMARY KEY(event_row_id, field)
);
CREATE TABLE IF NOT EXISTS session_field_sources (
 session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 field TEXT NOT NULL, import_id INTEGER NOT NULL REFERENCES raw_imports(id) ON DELETE CASCADE,
 description TEXT NOT NULL, PRIMARY KEY(session_id, field)
);
CREATE TABLE IF NOT EXISTS rollout_line_fingerprints (
 session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 sequence INTEGER NOT NULL, sha256 BLOB NOT NULL,
 PRIMARY KEY(session_id, sequence, sha256)
);
CREATE INDEX IF NOT EXISTS sessions_identity ON sessions(identity_kind,started_at DESC,id);
""" + CAPTURE_SCHEMA + """
CREATE TABLE IF NOT EXISTS session_tags (
 session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 tag TEXT NOT NULL, PRIMARY KEY(session_id, tag)
);
PRAGMA user_version = 11;
"""


def rollout_line_fingerprint(content):
    """Compare snapshot content without retaining source text; ignore line-ending differences."""
    return hashlib.sha256(content.rstrip(b"\r\n")).digest()


class Store:
    def __init__(self, path: str, *, retain_lineage: bool = True):
        self.retain_lineage = retain_lineage
        if path == ":memory:":
            raise ValueError("Use a file-backed SQLite database; connections are scoped per operation")
        self.path = path
        Path(path).resolve().parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            # Changing journal mode may return BUSY immediately despite busy_timeout
            # when several processes first open a legacy database concurrently.
            deadline = time.monotonic() + 5
            while True:
                try:
                    db.execute("PRAGMA journal_mode=WAL")
                    break
                except sqlite3.OperationalError as exc:
                    if (getattr(exc, "sqlite_errorcode", 0) & 255) not in (
                        sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED
                    ) or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.025)
            # The version check and migration share a write lock, including on concurrent startup.
            # Do not use executescript: it commits before running, breaking atomic migration.
            db.execute("BEGIN IMMEDIATE")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in range(12):
                raise ValueError("Unsupported database schema version")
            if version == 1:
                self._migrate_timestamps(db)
            if version in (2, 3, 4):
                columns = {r["name"] for r in db.execute("PRAGMA table_info(sessions)")}
                if "identity_kind" not in columns:
                    db.execute("ALTER TABLE sessions ADD COLUMN identity_kind TEXT NOT NULL DEFAULT 'session'")
            if 0 < version < 10:
                columns = {r["name"] for r in db.execute("PRAGMA table_info(sessions)")}
                if "producer" not in columns:
                    db.execute("ALTER TABLE sessions ADD COLUMN producer TEXT "
                               "CHECK(producer IS NULL OR producer='agentboard')")
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if version < 10:
                db.execute("""UPDATE sessions SET producer='agentboard' WHERE producer IS NULL AND (
                    agent='replay' OR json_extract(metadata,'$.originator') IN ('agentboard','agentboard_classifier')
                    OR json_extract(metadata,'$.\"service.name\"') IN ('agentboard','agentboard_classifier'))""")
            if version < 8:
                archived = db.execute(
                    """SELECT r.session_id,l.sequence,l.content FROM raw_imports r
                    JOIN raw_lines l ON l.import_id=r.id
                    WHERE r.mapping_version LIKE 'codex-jsonl-%'""",
                )
                db.executemany(
                    "INSERT OR IGNORE INTO rollout_line_fingerprints VALUES(?,?,?)",
                    ((row["session_id"], row["sequence"], rollout_line_fingerprint(row["content"]))
                     for row in archived),
                )
            if version < 5:
                # Distinguish legacy trace buckets using recorded relationships, not ID shape.
                db.execute("""UPDATE sessions SET identity_kind='unattributed_trace'
                    WHERE id IN (SELECT session_id FROM events GROUP BY session_id HAVING
                        count(*)=sum(source='otlp_trace' AND session_id=trace_id))
                    AND NOT EXISTS (SELECT 1 FROM otlp_session_evidence WHERE direct_session_id=sessions.id)
                    AND NOT EXISTS (SELECT 1 FROM raw_imports WHERE session_id=sessions.id)""")

    @staticmethod
    def _migrate_timestamps(db):
        """Replace v1 integer columns atomically, preserving row IDs and related data."""
        db.create_function("rfc3339", 1, lambda value: format_timestamp(value) if value is not None else None)
        for statement in SCHEMA.split(";"):
            if statement.strip().startswith(
                ("CREATE TABLE IF NOT EXISTS sessions", "CREATE TABLE IF NOT EXISTS events")
            ):
                db.execute(statement.replace("sessions", "sessions_v2").replace("events", "events_v2"))
        db.execute("""INSERT INTO sessions_v2(id,agent,title,started_at,metadata,classification)
            SELECT id,agent,title,rfc3339(started_ns),metadata,classification FROM sessions""")
        db.execute("""INSERT INTO events_v2
            SELECT row_id,id,session_id,sequence,kind,name,rfc3339(start_ns),rfc3339(end_ns),
            timing,source,turn_id,trace_id,span_id,parent_span_id,status,text,attributes FROM events""")
        db.execute("DROP TABLE events")
        db.execute("DROP TABLE sessions")
        db.execute("ALTER TABLE sessions_v2 RENAME TO sessions")
        db.execute("ALTER TABLE events_v2 RENAME TO events")

    @contextmanager
    def connect(self, *, stream=False):
        # HTTP advances a sync response iterator sequentially across worker threads.
        # Only read-only streaming connections opt out of SQLite thread affinity.
        db = sqlite3.connect(self.path, timeout=5, check_same_thread=not stream)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=NORMAL")
        if stream:
            db.execute("PRAGMA query_only=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def ingest(self, items):
        """One transaction per import/batch; iteration keeps raw JSONL out of memory."""
        sessions = set()
        otlp_traces = set()
        inserted = 0
        raw_id = None
        raw_open = False
        raw_import_ids = []
        digest = hashlib.sha256()
        byte_count = line_count = 0
        inferred_events = []
        input_ids = []
        excluded_titles = set()
        with self.connect() as db:
            for item in items:
                if isinstance(item, RawLine):
                    if not raw_open:
                        db.execute("""CREATE TEMP TABLE IF NOT EXISTS incoming_line_fingerprints (
                            sequence INTEGER PRIMARY KEY, sha256 BLOB NOT NULL)""")
                    raw_open = True
                    content = item.text.encode("utf-8")
                    line_count += 1
                    db.execute("INSERT INTO incoming_line_fingerprints VALUES(?,?)",
                               (item.sequence, rollout_line_fingerprint(content)))
                    if raw_id is None:
                        raw_id = db.execute("INSERT INTO raw_imports DEFAULT VALUES").lastrowid
                    digest.update(content)
                    byte_count += len(content)
                    db.execute("INSERT INTO raw_lines VALUES(?,?,?)", (raw_id, item.sequence, content))
                elif isinstance(item, RawTraceEnd):
                    raw_open = False
                    if item.mapping_version.startswith("codex-jsonl-"):
                        self._refresh_codex_inputs(
                            db, item.session_id, raw_id, line_count, inferred_events, input_ids, excluded_titles,
                            retain_lineage=self.retain_lineage,
                        )
                    previous = db.execute(
                        "SELECT id FROM raw_imports WHERE session_id=? AND sha256=? AND mapping_version=?",
                        (item.session_id, digest.hexdigest(), item.mapping_version),
                    ).fetchone()
                    if previous:
                        db.execute("UPDATE event_raw_sources SET import_id=? WHERE import_id=?",
                                   (previous["id"], raw_id))
                        for table in ("event_field_sources", "session_field_sources"):
                            db.execute(f"UPDATE {table} SET import_id=? WHERE import_id=?", (previous["id"], raw_id))
                        db.execute("DELETE FROM raw_imports WHERE id=?", (raw_id,))
                        raw_import_ids.append(previous["id"])
                    else:
                        db.execute(
                            """UPDATE raw_imports SET session_id=?, sha256=?, mapping_version=?,
                            byte_count=?, line_count=? WHERE id=?""",
                            (
                                item.session_id,
                                digest.hexdigest(),
                                item.mapping_version,
                                byte_count,
                                line_count,
                                raw_id,
                            ),
                        )
                        raw_import_ids.append(raw_id)
                    db.execute("DELETE FROM incoming_line_fingerprints")
                    raw_id = None
                    digest = hashlib.sha256()
                    byte_count = line_count = 0
                    inferred_events = []
                    input_ids = []
                    excluded_titles = set()
                elif isinstance(item, Session):
                    sessions.add(item.id)
                    db.execute(
                        """INSERT INTO sessions(id,agent,title,started_at,metadata,identity_kind,producer)
                        VALUES(?,?,?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET
                        title=CASE WHEN excluded.title='Untitled session' THEN sessions.title ELSE excluded.title END,
                        agent=CASE WHEN excluded.agent='codex' THEN 'codex' ELSE sessions.agent END,
                        started_at=min(sessions.started_at,excluded.started_at),
                        identity_kind=CASE WHEN excluded.identity_kind='session' THEN 'session'
                            ELSE sessions.identity_kind END,
                        producer=coalesce(excluded.producer,sessions.producer),
                        metadata=json_patch(sessions.metadata,excluded.metadata)""",
                        (item.id, item.agent, item.title, item.started_at, json.dumps(item.metadata),
                         item.identity_kind, item.producer),
                    )
                    stored = self.session_row(db.execute("SELECT * FROM sessions WHERE id=?", (item.id,)).fetchone())
                    self._save_field_sources(
                        db, "session", item.id, stored, item, raw_id, retain=self.retain_lineage,
                    )
                else:
                    d = item.model_dump()
                    attribution = item.attributes.get("input_attribution")
                    if raw_open and item.source == "codex_jsonl":
                        if attribution:
                            input_ids.append(item.id)
                        if item.kind == "llm" or (
                            item.kind == "user_wait" and item.attributes.get("wait_type") == "between_turns"
                        ):
                            inferred_events.append(item)
                        if attribution and attribution["origin"] != "human":
                            excluded_titles.add(item.text.strip().split("\n")[0][:100])
                    if item.source == "otlp_trace" and "otel" in item.attributes:
                        # OTLP span identity survives correction of its session association.
                        prior = db.execute(
                            "SELECT session_id,attributes FROM events WHERE source=? AND trace_id=? AND span_id=?",
                            (item.source, item.trace_id, item.span_id),
                        ).fetchone()
                        if prior:
                            d["session_id"] = prior["session_id"]
                        self._index_otlp_identity(db, {
                            **d, "attributes": json.loads(prior["attributes"]) if prior else d["attributes"]
                        })
                        otlp_traces.add(item.trace_id)
                    d["attributes"] = json.dumps(d["attributes"])
                    keys = ",".join(d)
                    placeholders = ",".join("?" for _ in d)
                    cursor = db.execute(
                        f"INSERT OR IGNORE INTO events({keys}) VALUES({placeholders})", tuple(d.values())
                    )
                    inserted += cursor.rowcount
                    updated = False
                    if cursor.rowcount == 0 and attribution and item.source == "codex_jsonl":
                        # Change interpretation only when the recorded input still matches.
                        # Conflicting same-line snapshots must not replace retained text.
                        updated = db.execute(
                            """UPDATE events SET kind=?,name=?,attributes=?
                            WHERE session_id=? AND id=? AND source='codex_jsonl'
                            AND text=? AND start_time=? AND (kind<>?
                                OR json_extract(attributes,'$.input_attribution') IS NOT json(?))""",
                            (item.kind, item.name, d["attributes"], item.session_id, item.id,
                             item.text, item.start_time, item.kind, json.dumps(attribution)),
                        ).rowcount > 0
                    # Reimporting older records moves recognized input requests out of tool time.
                    if cursor.rowcount == 0 and item.kind == "user_wait":
                        updated = db.execute(
                            """UPDATE events SET kind=?, attributes=json_patch(attributes,?)
                            WHERE session_id=? AND id=? AND kind='tool'""",
                            (item.kind, d["attributes"], item.session_id, item.id),
                        ).rowcount > 0
                    if cursor.rowcount == 0 and item.attributes.get("input_scope") and item.source in (
                        "codex_jsonl", "codex_item"
                    ):
                        changed = db.execute(
                            """UPDATE events SET kind=?,attributes=json_patch(attributes,?)
                            WHERE session_id=? AND id=? AND source=? AND name=? AND text=?
                            AND start_time=? AND (kind IN ('tool','user_wait')
                                OR json_extract(attributes,'$.wait_type')='input_request')
                            AND (kind<>? OR json_extract(attributes,'$.input_scope') IS NOT ?)""",
                            (item.kind, d["attributes"], item.session_id, item.id, item.source, item.name,
                             item.text, item.start_time, item.kind, item.attributes["input_scope"]),
                        ).rowcount > 0
                        updated = updated or changed
                    # Growing rollouts can complete a previously unfinished tool call.
                    if cursor.rowcount == 0 and item.end_time is not None:
                        completed = db.execute(
                            """UPDATE events SET end_time=?, timing=?, status=?, attributes=?
                            WHERE session_id=? AND id=? AND end_time IS NULL""",
                            (
                                item.end_time,
                                item.timing,
                                item.status,
                                d["attributes"],
                                item.session_id,
                                item.id,
                            ),
                        ).rowcount > 0
                        updated = updated or completed
                    stored = self.event_row(db.execute(
                        "SELECT * FROM events WHERE session_id=? AND id=?",
                        (d["session_id"], item.id),
                    ).fetchone())
                    self._save_field_sources(
                        db, "event", stored["row_id"], stored, item, raw_id, retain=self.retain_lineage,
                    )
                    row_id = stored.pop("row_id")
                    if updated:
                        # Invalidate stale evidence even while its feature is disabled.
                        db.execute("DELETE FROM event_raw_sources WHERE event_row_id=?", (row_id,))
                    if raw_id is not None:
                        if item.raw_line_numbers and stored == item.model_dump():
                            db.execute(
                                """INSERT INTO event_raw_sources VALUES(?,?,?)
                                ON CONFLICT(event_row_id) DO NOTHING""",
                                (row_id, raw_id, json.dumps(sorted(set(item.raw_line_numbers)))),
                            )
            if raw_open:
                raise ValueError("Incomplete raw trace import")
            if otlp_traces:
                self._reconcile_otlp(db, otlp_traces)
                self._remove_empty_otel_sessions(db, sessions)
                sessions = {r[0] for trace in otlp_traces for r in db.execute(
                    "SELECT DISTINCT session_id FROM events WHERE source='otlp_trace' AND trace_id=?",
                    (trace,),
                )} | {sid for sid in sessions if db.execute(
                    "SELECT 1 FROM sessions WHERE id=?", (sid,)
                ).fetchone()}
        return {
            "session_ids": sorted(sessions),
            "inserted_events": inserted,
            "raw_import_ids": raw_import_ids,
        }

    @staticmethod
    def _save_field_sources(db, owner, owner_id, stored, incoming, import_id, *, retain=True):
        """Keep matching old fields; bind changed/backfilled values independently to this snapshot."""
        table = f"{owner}_field_sources"
        column = "event_row_id" if owner == "event" else "session_id"
        old = {row["field"]: json.loads(row["description"]) for row in db.execute(
            f"SELECT field,description FROM {table} WHERE {column}=?", (owner_id,)
        )}
        if not old and (not retain or import_id is None):
            return
        current = leaves(stored)
        descriptions = {}
        if retain and import_id is not None:
            incoming_value = incoming.model_dump()
            if owner == "session":
                incoming_value["input_origin"] = session_input_origin(incoming.metadata)
            descriptions = expanded(incoming_value, incoming.field_lineage)
        for field, description in old.items():
            if field not in current or not same_value(current[field], description["value"]):
                db.execute(f"DELETE FROM {table} WHERE {column}=? AND field=?", (owner_id, field))
            else:
                descriptions.pop(field, None)
        for field, description in descriptions.items():
            if field in current and same_value(current[field], description["value"]):
                db.execute(f"INSERT INTO {table} VALUES(?,?,?,?)",
                           (owner_id, field, import_id, json.dumps(description)))

    def field_lineage(self, sid, event_id=None):
        """Return every stored leaf, with verified evidence or an explicit unknown origin."""
        with self.connect() as db:
            db.execute("BEGIN")
            if event_id is None:
                value = self.session_row(db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())
                table, column, owner_id = "session_field_sources", "session_id", sid
            else:
                row = db.execute("SELECT * FROM events WHERE session_id=? AND id=?", (sid, event_id)).fetchone()
                if row is None:
                    raise KeyError("Event not found")
                value = self.event_row(row)
                table, column, owner_id = "event_field_sources", "event_row_id", row["row_id"]
            saved = {row["field"]: (row["import_id"], json.loads(row["description"])) for row in db.execute(
                f"SELECT * FROM {table} WHERE {column}=?", (owner_id,)
            )}
            archives, records, parsed_records, fields = {}, {}, {}, {}
            for field, child in leaves(value).items():
                archive_id, description = saved.get(field, (None, None))
                if description is None or not same_value(description["value"], child):
                    description = {**spec("unknown", "No verified field mapping for this stored value. Reimport original Codex JSONL to backfill matching fields; other sources may have no archived evidence."), "value": child}
                    archive_id = None
                else:
                    if archive_id not in archives:
                        archives[archive_id] = dict(db.execute("SELECT * FROM raw_imports WHERE id=?", (archive_id,)).fetchone())
                    for source in description["sources"]:
                        key = (archive_id, source["line_number"])
                        if key not in records:
                            raw = db.execute("SELECT content FROM raw_lines WHERE import_id=? AND sequence=?", key).fetchone()
                            if raw is None:
                                raise ValueError("Field lineage references a missing archived line")
                            text = raw["content"].decode("utf-8")
                            records[key] = {"import_id": archive_id, "line_number": key[1], "text": text}
                            parsed_records[key] = json.loads(text)
                        source["import_id"] = archive_id
                        present, raw_value = resolve(parsed_records[key], source["pointer"])
                        source.update(present=present, value=raw_value)
                fields[field] = {**description, "available": archive_id is not None, "import_id": archive_id}
            if event_id is not None:
                fields["/row_id"] = {**spec("calculated", "SQLite row ID assigned on insertion; pagination bookkeeping."),
                                     "value": value["row_id"], "available": True, "import_id": None}
                if value["end_time"] is not None:
                    start, end = fields["/start_time"], fields["/end_time"]
                    fields["/duration_ms"] = {
                        **spec("calculated", "(end_time - start_time) in nanoseconds divided by 1,000,000; timing quality is unchanged.",
                               *start["sources"], *end["sources"]),
                        "value": (timestamp_ns(value["end_time"]) - timestamp_ns(value["start_time"])) / 1e6,
                        "available": start["available"] and end["available"], "import_id": None,
                        "inputs": ["/start_time", "/end_time"],
                    }
            return {"version": "field-lineage-v1", "session_id": sid, "event_id": event_id,
                    "fields": fields, "archives": list(archives.values()), "records": list(records.values())}

    @staticmethod
    def _refresh_codex_inputs(
        db, sid, raw_id, line_count, inferred_events, input_ids, excluded_titles, *, retain_lineage=True,
    ):
        # Recompute derived gaps for the imported prefix, retaining later events
        # in a growing rollout. Contradictory snapshots cannot safely replace them.
        conflict = db.execute(
            """SELECT 1 FROM rollout_line_fingerprints old JOIN incoming_line_fingerprints new
            ON new.sequence=old.sequence WHERE old.session_id=? AND old.sha256<>new.sha256 LIMIT 1""",
            (sid,),
        ).fetchone()
        db.execute("""INSERT OR IGNORE INTO rollout_line_fingerprints
            SELECT ?,sequence,sha256 FROM incoming_line_fingerprints""", (sid,))
        if not conflict:
            db.execute(
                """DELETE FROM events WHERE session_id=? AND source='codex_jsonl' AND sequence<=?
                AND (kind='user' OR json_extract(attributes,'$.input_attribution') IS NOT NULL)
                AND id NOT IN (SELECT value FROM json_each(?))""",
                (sid, line_count, json.dumps(input_ids)),
            )
            db.execute(
                """DELETE FROM events WHERE session_id=? AND source='codex_jsonl' AND sequence<=?
                AND (kind='llm' OR (kind='user_wait' AND json_extract(attributes,'$.wait_type')='between_turns'))
                AND id NOT IN (SELECT value FROM json_each(?))""",
                (sid, line_count, json.dumps([event.id for event in inferred_events])),
            )
            for event in inferred_events:
                db.execute(
                    """UPDATE events SET start_time=?,end_time=?,attributes=?
                    WHERE session_id=? AND id=? AND source='codex_jsonl'""",
                    (event.start_time, event.end_time, json.dumps(event.attributes), sid, event.id),
                )
                stored = Store.event_row(db.execute(
                    "SELECT * FROM events WHERE session_id=? AND id=?", (sid, event.id),
                ).fetchone())
                Store._save_field_sources(
                    db, "event", stored["row_id"], stored, event, raw_id, retain=retain_lineage,
                )
        # Only replace an automatically derived title that came from excluded text.
        title = db.execute("SELECT title FROM sessions WHERE id=?", (sid,)).fetchone()[0]
        if title in excluded_titles:
            first = db.execute(
                """SELECT text FROM events WHERE session_id=? AND source='codex_jsonl' AND kind='user'
                ORDER BY sequence,row_id LIMIT 1""", (sid,),
            ).fetchone()
            replacement = first[0].strip().split("\n")[0][:100] if first else ""
            db.execute("UPDATE sessions SET title=? WHERE id=?", (replacement or "Untitled session", sid))

    @staticmethod
    def _index_otlp_identity(db, event):
        from .otlp import session_identity

        raw = event["attributes"]["otel"]
        direct, evidence = session_identity(raw.get("resource", {}), raw.get("scope", {}), raw["record"])
        db.execute("""INSERT OR REPLACE INTO otlp_session_evidence VALUES(?,?,?,?)""",
                   (event["id"], event["trace_id"], direct, json.dumps(evidence)))

    @staticmethod
    def _remove_empty_otel_sessions(db, ids):
        # Only discard generated, empty shells; retain user metadata, labels and raw archives.
        for sid in ids:
            row = db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            if (row and row["title"] == "Untitled session" and not row["classification"] and not row["producer"]
                    and set(json.loads(row["metadata"])) <= {"service.name"}):
                db.execute("""DELETE FROM sessions WHERE id=?
                    AND NOT EXISTS(SELECT 1 FROM events WHERE session_id=?)
                    AND NOT EXISTS(SELECT 1 FROM raw_imports WHERE session_id=?)
                    AND NOT EXISTS(SELECT 1 FROM session_tags WHERE session_id=?)""", (sid, sid, sid, sid))

    @classmethod
    def _reconcile_otlp(cls, db, traces):
        changed = 0
        old_sessions = set()
        for trace in traces:
            rows = db.execute("""SELECT e.row_id,e.id,e.session_id,e.start_time,e.attributes,s.agent,
                    e.span_id,e.parent_span_id,i.direct_session_id,i.evidence
                FROM otlp_session_evidence i JOIN events e ON e.id=i.event_id
                JOIN sessions s ON s.id=e.session_id
                WHERE i.trace_id=? AND e.source='otlp_trace' AND e.trace_id=?""", (trace, trace)).fetchall()
            candidates = {sid for row in rows for sid in json.loads(row["evidence"])["candidates"]}
            inferred = next(iter(candidates)) if len(candidates) == 1 else None
            by_span = {r["span_id"]: r for r in rows}
            owners = {}

            def ancestor_owner(span_id):
                path, seen, owner = [], set(), None
                while span_id and span_id in by_span and span_id not in seen:
                    if span_id in owners:
                        owner = owners[span_id]
                        break
                    seen.add(span_id)
                    path.append(span_id)
                    parent_row = by_span[span_id]
                    if parent_row["direct_session_id"]:
                        owner = parent_row["direct_session_id"]
                        break
                    span_id = parent_row["parent_span_id"]
                for visited in path:
                    owners[visited] = owner
                return owner

            for row in rows:
                ancestor = ancestor_owner(row["parent_span_id"])
                target = row["direct_session_id"] or ancestor or inferred or trace
                basis = (json.loads(row["evidence"])["basis"] if row["direct_session_id"] else
                         "ancestor span conversation identity" if ancestor else
                         "unique conversation identity in trace" if inferred else "unattributed trace")
                # Store the association separately; decoded OTLP evidence stays intact.
                association = {"method": "otlp-session-v3", "basis": basis,
                               "session_id": target, "trace_id": trace}
                if row["session_id"] != target:
                    identity_kind = "unattributed_trace" if basis == "unattributed trace" else "session"
                    db.execute("""INSERT INTO sessions(id,agent,title,started_at,metadata,identity_kind,producer)
                        VALUES(?,?,'Untitled session',?,'{}',?,?) ON CONFLICT(id) DO UPDATE SET
                        started_at=min(sessions.started_at,excluded.started_at),
                        identity_kind=excluded.identity_kind,
                        producer=coalesce(excluded.producer,sessions.producer)""",
                               (target, row["agent"], row["start_time"], identity_kind,
                                otlp_producer(json.loads(row["attributes"]))))
                    association["previous_session_id"] = row["session_id"]
                    db.execute("""UPDATE events SET session_id=?,
                        attributes=json_set(attributes,'$.agentboard_session_association',json(?))
                        WHERE row_id=?""", (target, json.dumps(association), row["row_id"]))
                    old_sessions.add(row["session_id"])
                    changed += 1
        cls._remove_empty_otel_sessions(db, old_sessions)
        return changed

    def repair_otlp_sessions(self):
        """Rebuild correlation from preserved decoded spans; retain IDs and row cursors."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            traces = set()
            for row in db.execute("SELECT id,trace_id,attributes FROM events WHERE source='otlp_trace'"):
                event = dict(row)
                event["attributes"] = json.loads(event["attributes"])
                if "otel" not in event["attributes"] or not event["trace_id"]:
                    continue
                self._index_otlp_identity(db, event)
                traces.add(event["trace_id"])
            return {"traces": len(traces), "reassigned_events": self._reconcile_otlp(db, traces)}

    def raw_imports(self, sid):
        with self.connect() as db:
            return [
                dict(r)
                for r in db.execute("SELECT * FROM raw_imports WHERE session_id=? ORDER BY id DESC", (sid,))
            ]

    def raw_import(self, sid, import_id=None):
        with self.connect() as db:
            row = db.execute(
                "SELECT * FROM raw_imports WHERE session_id=? AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1",
                (sid, import_id, import_id),
            ).fetchone()
            if row is None:
                raise KeyError("Raw trace unavailable; reimport the original rollout")
            return dict(row)

    def export_raw(self, sid, import_id=None):
        archive = self.raw_import(sid, import_id)
        with self.connect(stream=True) as db:
            for row in db.execute(
                "SELECT content FROM raw_lines WHERE import_id=? ORDER BY sequence", (archive["id"],)
            ):
                yield row["content"]

    def usage(self, sid, model_override="", import_id=None):
        from .usage import analyze as analyze_usage

        self.get_session(sid)
        with self.connect() as db:
            db.execute("BEGIN")
            archive = db.execute(
                "SELECT * FROM raw_imports WHERE session_id=? AND (? IS NULL OR id=?) ORDER BY id DESC LIMIT 1",
                (sid, import_id, import_id),
            ).fetchone()
            if archive is None and import_id is not None:
                raise KeyError("Raw archive not found for this session")
            lines = db.execute("SELECT content FROM raw_lines WHERE import_id=? ORDER BY sequence",
                               (archive["id"],)) if archive else []
            report = analyze_usage((row["content"] for row in lines), model_override)
        report["archive"] = dict(archive) if archive else None
        report["session_id"] = sid
        if not archive:
            report["note"] = "Token usage unavailable. Import the original Codex rollout to archive usage evidence."
        return report

    def event_raw(self, sid, event_id):
        """Return exact source lines bound to this stored event, never the latest archive by guesswork."""
        with self.connect() as db:
            db.execute("BEGIN")
            event = db.execute("SELECT * FROM events WHERE session_id=? AND id=?", (sid, event_id)).fetchone()
            if event is None:
                raise KeyError("Event not found")
            attrs = json.loads(event["attributes"])
            if event["source"] == "codex_jsonl" and (
                event["kind"] == "llm"
                or event["kind"] == "user_wait" and attrs.get("wait_type") == "between_turns"
            ):
                # Also exclude boundary links saved by earlier importer versions.
                return {
                    "event_id": event_id, "available": False, "lines": [],
                    "reason": "No raw JSONL record: AgentBoard inferred this interval. "
                              "Records used only to calculate its duration are not shown.",
                }
            source = db.execute(
                """SELECT r.*, s.line_numbers FROM event_raw_sources s
                JOIN raw_imports r ON r.id=s.import_id WHERE s.event_row_id=?""", (event["row_id"],)
            ).fetchone()
            if source is None:
                reason = ("No verified source-line mapping. Reimport the original rollout to link matching events."
                          if event["source"] in ("codex_jsonl", "codex_item")
                          else "This event does not originate from a Codex JSONL file.")
                return {"event_id": event_id, "available": False, "reason": reason, "lines": []}
            archive = dict(source)
            numbers = json.loads(archive.pop("line_numbers"))
            lines = [{"line_number": row["sequence"], "text": row["content"].decode("utf-8")}
                     for row in db.execute(
                         """SELECT sequence,content FROM raw_lines WHERE import_id=?
                         AND sequence IN (SELECT value FROM json_each(?)) ORDER BY sequence""",
                         (archive["id"], json.dumps(numbers)),
                     )]
            return {"event_id": event_id, "available": True, "archive": archive, "lines": lines}

    @staticmethod
    def session_row(row):
        if row is None:
            raise KeyError("Session not found")
        d = dict(row)
        d["metadata"] = json.loads(d["metadata"])
        d["classification"] = json.loads(d["classification"]) if d["classification"] else None
        d["input_origin"] = session_input_origin(d["metadata"])
        return d

    @staticmethod
    def event_row(row):
        d = dict(row)
        d["attributes"] = json.loads(d["attributes"])
        return d

    def get_session(self, sid):
        with self.connect() as db:
            session = self.session_row(db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())
            session["tags"] = [r[0] for r in db.execute(
                "SELECT tag FROM session_tags WHERE session_id=? ORDER BY tag", (sid,))]
            return session

    def set_tags(self, sid, tags):
        tags = sorted(set(tag.strip() for tag in tags))
        if len(tags) > 50 or any(not tag or len(tag) > 80 or "," in tag for tag in tags):
            raise ValueError("Use up to 50 nonempty tags, each at most 80 characters and without commas")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.session_row(db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())
            db.execute("DELETE FROM session_tags WHERE session_id=?", (sid,))
            db.executemany("INSERT INTO session_tags VALUES(?,?)", ((sid, tag) for tag in tags))
        return {"tags": tags}

    def dashboard(self, **filters):
        from .dashboard import build_report
        from .usage import analyze

        # One SQLite read snapshot: imports or tag edits cannot mix report generations.
        with self.connect() as db:
            db.execute("BEGIN")
            sessions = [self.session_row(r) for r in db.execute(
                "SELECT * FROM sessions WHERE identity_kind='session' ORDER BY started_at DESC,id")]
            tags = {}
            for sid, tag in db.execute("SELECT session_id,tag FROM session_tags ORDER BY tag"):
                tags.setdefault(sid, []).append(tag)
            for session in sessions:
                session["tags"] = tags.get(session["id"], [])

            def usage(sid):
                archive = db.execute("SELECT id FROM raw_imports WHERE session_id=? ORDER BY id DESC LIMIT 1",
                                     (sid,)).fetchone()
                lines = db.execute("SELECT content FROM raw_lines WHERE import_id=? ORDER BY sequence",
                                   (archive[0],)) if archive else []
                return analyze((r[0] for r in lines))

            def active(sid, start, end):
                return db.execute("""SELECT 1 FROM events WHERE session_id=?
                    AND (? IS NULL OR start_time>=?) AND (? IS NULL OR start_time<?) LIMIT 1""",
                    (sid, start, start, end, end)).fetchone() is not None

            return build_report(sessions, usage, active, **filters)

    def set_producer(self, sid, producer):
        if producer not in (None, "agentboard"):
            raise ValueError("Producer must be agentboard or null")
        with self.connect() as db:
            if not db.execute("UPDATE sessions SET producer=? WHERE id=?", (producer, sid)).rowcount:
                raise KeyError("Session not found")
            # An operator assertion must not retain a source-derived evidence link.
            db.execute("DELETE FROM session_field_sources WHERE session_id=? AND field='/producer'", (sid,))
            return self.session_row(db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())

    def list_sessions(self, limit=50, offset=0, q="", category="", identity_kind="session", producer=""):
        where = "WHERE (title LIKE ? OR id LIKE ?)"
        args = [f"%{q}%", f"%{q}%"]
        if identity_kind == "unattributed":
            where += " AND identity_kind<>'session'"
        elif identity_kind == "session":
            where += " AND identity_kind='session'"
        elif identity_kind != "all":
            raise ValueError("Unknown identity kind")
        if producer == "agentboard":
            where += " AND producer='agentboard'"
        elif producer == "unmarked":
            where += " AND producer IS NULL"
        elif producer:
            raise ValueError("Unknown producer filter")
        if category == "unclassified":
            where += " AND classification IS NULL AND producer IS NOT 'agentboard'"
        elif category:
            if category in {"coding", "bug-fixing", "debugging"}:
                where += " AND json_extract(classification,'$.category') IN ('coding','bug-fixing','debugging')"
            else:
                where += " AND json_extract(classification,'$.category')=?"
                args.append(category)
        with self.connect() as db:
            db.execute("BEGIN")
            identity_counts = dict(db.execute("SELECT identity_kind,count(*) FROM sessions GROUP BY identity_kind"))
            total = db.execute(f"SELECT count(*) FROM sessions {where}", args).fetchone()[0]
            rows = db.execute(
                f"SELECT * FROM sessions {where} ORDER BY started_at DESC,id LIMIT ? OFFSET ?",
                (*args, limit, offset),
            ).fetchall()
        return {
            "items": [self.session_row(r) for r in rows],
            "total": total,
            "identity_counts": identity_counts,
            "next_offset": offset + limit if offset + limit < total else None,
        }

    def events(self, sid, limit=200, after=0, kind="", q="", source="", timeline=False):
        # row_id cursor remains stable when a live batch arrives or a rollout is reimported.
        where = "session_id=? AND row_id>?"
        args = [sid, after]
        if timeline:
            where += " AND (kind IN ('llm','tool','user_wait') OR end_time IS NOT NULL)"
        for column, value in (("kind", kind), ("source", source)):
            if value:
                where += f" AND {column}=?"
                args.append(value)
        if q:
            where += " AND (text LIKE ? OR name LIKE ?)"
            args.extend([f"%{q}%", f"%{q}%"])
        with self.connect() as db:
            rows = db.execute(
                f"SELECT * FROM events WHERE {where} ORDER BY row_id LIMIT ?", (*args, limit + 1)
            ).fetchall()
        return {
            "items": [self.event_row(r) for r in rows[:limit]],
            "next_cursor": rows[limit - 1]["row_id"] if len(rows) > limit else None,
        }

    def unified(self, sid, limit=200, after=0, kind="", q="", *, include_parallel=True):
        from .unified import timeline

        self.get_session(sid)
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM events WHERE session_id=? AND source IN ('codex_jsonl','codex_item')",
                (sid,),
            )
            events = [self.event_row(row) for row in rows]
        return timeline(events, limit, after, kind, q, include_parallel=include_parallel)

    def export(self, sid, kind=""):
        after = 0
        while True:
            page = self.events(sid, 500, after, kind=kind)
            yield from page["items"]
            if page["next_cursor"] is None:
                return
            after = page["next_cursor"]

    def ordered_events(self, sid, before_sequence=None):
        """Bounded-memory history traversal, using the session/sequence index."""
        with self.connect() as db:
            sql = "SELECT * FROM events WHERE session_id=?"
            args = [sid]
            if before_sequence is not None:
                sql += " AND sequence<?"
                args.append(before_sequence)
            for row in db.execute(sql + " ORDER BY sequence,row_id", args):
                yield self.event_row(row)

    def classification_messages(self, sid):
        """Prefer one conversation source over duplicate telemetry; omit tool bodies."""
        with self.connect() as db:
            db.execute("BEGIN")
            where = """session_id=? AND kind IN ('user','assistant') AND trim(text, ?)<>''
                       AND upper(trim(text, ?)) NOT IN ('[REDACTED]', '[PROMPT CONTENT NOT RECORDED]')"""
            args = (sid, " \t\n\r\v\f", " \t\n\r\v\f")
            sources = [r[0] for r in db.execute(f"SELECT DISTINCT source FROM events WHERE {where}", args)]
            if not sources:
                return
            preferred = ("codex_jsonl", "replay", "otlp_log", "otlp_trace")
            source = next((s for s in preferred if s in sources), sorted(sources)[0])
            # OTLP sequence numbers are batch-local, not conversation positions.
            order = "start_time,row_id" if source in ("otlp_log", "otlp_trace") else "sequence,row_id"
            for row in db.execute(
                f"SELECT id,kind,text,source FROM events WHERE {where} AND source=? ORDER BY {order}",
                (*args, source),
            ):
                yield dict(row)

    def classification_candidates(self, limit=None, force=False):
        """Snapshot eligible IDs before classifications change the unclassified set."""
        with self.connect() as db:
            where = "identity_kind='session' AND producer IS NOT 'agentboard'"
            if not force:
                where += " AND classification IS NULL"
            return [r[0] for r in db.execute(
                f"SELECT id FROM sessions WHERE {where} ORDER BY started_at DESC,id LIMIT ?",
                (-1 if limit is None else limit,),
            )]

    def event(self, sid, eid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM events WHERE session_id=? AND id=?", (sid, eid)).fetchone()
            if row is None:
                raise KeyError("Event not found")
            return self.event_row(row)

    def stats(self, sid, source=""):
        self.get_session(sid)
        where = "session_id=?" + (" AND source=?" if source else "")
        args = (sid, source) if source else (sid,)
        with self.connect() as db:
            counts = dict(db.execute(f"SELECT kind,count(*) FROM events WHERE {where} GROUP BY kind", args))
            sources = [r[0] for r in db.execute(f"SELECT DISTINCT source FROM events WHERE {where}", args)]
            bounds = db.execute(
                f"SELECT min(start_time),max(coalesce(end_time,start_time)) FROM events WHERE {where}", args
            ).fetchone()
            timeline_count = db.execute(
                f"""SELECT count(*) FROM events WHERE {where}
                    AND (kind IN ('llm','tool','user_wait') OR end_time IS NOT NULL)""", args
            ).fetchone()[0]
            timing = []
            # Separate sources and quality: never add log, trace and inferred duplicates together.
            groups = db.execute(
                f"""SELECT source,kind,timing,count(*)
                FROM events WHERE {where} AND kind IN ('llm','tool','user_wait') GROUP BY source,kind,timing""",
                args,
            ).fetchall()
            for origin, kind, quality, count in groups:
                intervals = db.execute(
                    """SELECT start_time,end_time FROM events
                    WHERE session_id=? AND source=? AND kind=? AND timing=? AND end_time IS NOT NULL
                    ORDER BY start_time,end_time""",
                    (sid, origin, kind, quality),
                )
                union, summed, start, end = 0, 0, None, None
                for a, b in intervals:
                    a, b = timestamp_ns(a), timestamp_ns(b)
                    summed += b - a
                    if start is None:
                        start, end = a, b
                    elif a > end:
                        union += end - start
                        start, end = a, b
                    else:
                        end = max(end, b)
                if start is not None:
                    union += end - start
                timing.append(
                    {
                        "source": origin,
                        "kind": kind,
                        "timing": quality,
                        "count": count,
                        "sum_ms": summed / 1e6 if start is not None else None,
                        "active_ms": union / 1e6 if start is not None else None,
                    }
                )
        return {
            "counts": counts,
            "timeline_count": timeline_count,
            "sources": sources,
            "elapsed_ms": (timestamp_ns(bounds[1]) - timestamp_ns(bounds[0])) / 1e6
            if bounds[0] is not None
            else 0,
            "timing": timing,
            "note": "Active time merges overlapping intervals within each group. Sources/qualities are not additive. Historical LLM time is an estimate, not model latency. User wait covers blocking input requests and inferred gaps between turns (which may include idle time); unrecorded approvals and asynchronous questions cannot be isolated. Unfinished waits have no duration.",
        }

    def parallel_groups(self, sid, source=""):
        from .parallel import NOTE as PARALLEL_NOTE
        from .parallel import parallel_groups

        self.get_session(sid)
        with self.connect() as db:
            rows = db.execute(
                """SELECT id,session_id,kind,source,timing,turn_id,trace_id,parent_span_id,start_time,end_time
                FROM events WHERE session_id=? AND kind='tool' AND end_time>start_time
                AND (?='' OR source=?)""",
                (sid, source, source),
            )
            groups = parallel_groups([dict(row) for row in rows])
        return {"items": groups, "scope": "full_session_source", "note": PARALLEL_NOTE}

    def classify(self, sid, result):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            session = self.session_row(db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone())
            if reason := classification_exclusion(session):
                raise ValueError(reason)
            db.execute("UPDATE sessions SET classification=? WHERE id=?", (json.dumps(result), sid))
