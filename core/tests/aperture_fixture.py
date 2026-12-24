"""The legacy Aperture photo catalogue's SQLite format (PRD-P10), for synthetic fixtures only.

The statements are the fifteen migrations of src/aperture/db.py at commit b58e9025, comments removed. `PRAGMA user_version` counts the applied ones."""

from __future__ import annotations

import sqlite3
from pathlib import Path

MIGRATIONS = (
    """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE items(
    id          INTEGER PRIMARY KEY,
    path        TEXT UNIQUE NOT NULL,
    rel_path    TEXT NOT NULL DEFAULT '',
    meta_text   TEXT NOT NULL DEFAULT '',
    kind        TEXT NOT NULL,
    size        INTEGER NOT NULL DEFAULT 0,
    mtime       REAL NOT NULL DEFAULT 0,
    width       INTEGER, height INTEGER,
    taken_at    TEXT,
    camera      TEXT, lens TEXT,
    gps_lat     REAL, gps_lon REAL,
    place       TEXT,
    place_text  TEXT NOT NULL DEFAULT '',
    exif_json   TEXT,
    thumb       TEXT, preview TEXT,
    meta_done   INTEGER NOT NULL DEFAULT 0,
    clip_done   INTEGER NOT NULL DEFAULT 0,
    faces_done  INTEGER NOT NULL DEFAULT 0,
    ocr_done    INTEGER NOT NULL DEFAULT 0,
    ocr_chars   INTEGER NOT NULL DEFAULT 0,
    error       TEXT,
    notes       TEXT,
    missing     INTEGER NOT NULL DEFAULT 0,
    indexed_at  REAL
);
CREATE INDEX items_taken ON items(taken_at);
CREATE INDEX items_live  ON items(missing, kind);
CREATE TABLE embeddings(
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    vec     BLOB NOT NULL
);
CREATE TABLE people(
    id INTEGER PRIMARY KEY, name TEXT, hidden INTEGER NOT NULL DEFAULT 0, created_at REAL
);
CREATE TABLE faces(
    id        INTEGER PRIMARY KEY,
    item_id   INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    x1 REAL, y1 REAL, x2 REAL, y2 REAL,
    score     REAL NOT NULL DEFAULT 0,
    px        INTEGER NOT NULL DEFAULT 0,
    emb       BLOB NOT NULL,
    person_id INTEGER REFERENCES people(id) ON DELETE SET NULL,
    locked    INTEGER NOT NULL DEFAULT 0,
    crop      TEXT
);
CREATE INDEX faces_person ON faces(person_id);
CREATE INDEX faces_item   ON faces(item_id);
    """,
    """
ALTER TABLE items ADD COLUMN sha256 TEXT;
CREATE INDEX items_size ON items(size);
CREATE TABLE move_batches(
    id TEXT PRIMARY KEY, label TEXT NOT NULL, created REAL NOT NULL, undone INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE moves(
    id      INTEGER PRIMARY KEY,
    batch   TEXT NOT NULL REFERENCES move_batches(id) ON DELETE CASCADE,
    item_id INTEGER NOT NULL,
    src     TEXT NOT NULL,
    dst     TEXT NOT NULL,
    status  TEXT NOT NULL,
    detail  TEXT
);
CREATE INDEX moves_batch ON moves(batch);
    """,
    """
ALTER TABLE items ADD COLUMN sharp REAL;
ALTER TABLE items ADD COLUMN bright REAL;
ALTER TABLE items ADD COLUMN contrast REAL;
CREATE TABLE flags(
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    status  TEXT NOT NULL,
    reason  TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL
);
CREATE INDEX flags_status ON flags(status);
    """,
    """
ALTER TABLE items ADD COLUMN taken_exif INTEGER NOT NULL DEFAULT 0;
    """,
    """
CREATE TABLE captions(
    item_id INTEGER PRIMARY KEY,
    caption TEXT NOT NULL,
    model   TEXT NOT NULL,
    created REAL NOT NULL
);
    """,
    """
ALTER TABLE items ADD COLUMN hue REAL;
ALTER TABLE items ADD COLUMN sat REAL;
ALTER TABLE items ADD COLUMN val REAL;
    """,
    """
CREATE TABLE file_metadata(
    item_id        INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    reader_version INTEGER NOT NULL,
    sha256         TEXT,
    data           TEXT NOT NULL,
    read_at        REAL NOT NULL
);
CREATE INDEX file_metadata_sha ON file_metadata(sha256);
    """,
    """
CREATE TABLE photo_details(
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    read_at REAL NOT NULL,
    notes   TEXT NOT NULL DEFAULT ''
);
CREATE TABLE photo_labels(
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    label   TEXT NOT NULL,
    score   REAL NOT NULL,
    source  TEXT NOT NULL
);
CREATE INDEX photo_labels_label ON photo_labels(label);
CREATE INDEX photo_labels_item  ON photo_labels(item_id);
CREATE TABLE photo_objects(
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    kind    TEXT NOT NULL,
    label   TEXT NOT NULL,
    score   REAL NOT NULL,
    x1 REAL, y1 REAL, x2 REAL, y2 REAL
);
CREATE INDEX photo_objects_item ON photo_objects(item_id);
CREATE TABLE photo_text(
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    text    TEXT NOT NULL,
    score   REAL NOT NULL,
    x1 REAL, y1 REAL, x2 REAL, y2 REAL
);
CREATE INDEX photo_text_item ON photo_text(item_id);
    """,
    """
ALTER TABLE photo_details ADD COLUMN phash INTEGER;
CREATE INDEX photo_details_phash ON photo_details(phash);
CREATE TABLE events(
    id      INTEGER PRIMARY KEY,
    start   TEXT NOT NULL,
    stop    TEXT NOT NULL,
    n       INTEGER NOT NULL,
    place   TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT ''
);
CREATE TABLE photo_events(
    item_id  INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE
);
CREATE INDEX photo_events_event ON photo_events(event_id);
    """,
    """
CREATE TABLE face_attributes(
    face_id      INTEGER PRIMARY KEY REFERENCES faces(id) ON DELETE CASCADE,
    expression   TEXT NOT NULL,
    expression_p REAL NOT NULL,
    age          TEXT NOT NULL,
    age_p        REAL NOT NULL
);
    """,
    """
ALTER TABLE items ADD COLUMN gps_est_lat REAL;
ALTER TABLE items ADD COLUMN gps_est_lon REAL;
ALTER TABLE items ADD COLUMN gps_est_conf REAL;
ALTER TABLE items ADD COLUMN gps_est_place TEXT;
ALTER TABLE items ADD COLUMN gps_est_place_text TEXT NOT NULL DEFAULT '';
    """,
    """
CREATE TABLE photo_vision(
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    model   TEXT NOT NULL,
    data    TEXT NOT NULL,
    read_at REAL NOT NULL
);
    """,
    """
CREATE TABLE face_ages(
    face_id INTEGER PRIMARY KEY REFERENCES faces(id) ON DELETE CASCADE,
    years   REAL NOT NULL
);
    """,
    """
CREATE TABLE photo_venues(
    item_id INTEGER PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
    data    TEXT NOT NULL,
    read_at REAL NOT NULL
);
    """,
    """
CREATE INDEX IF NOT EXISTS faces_count ON faces(item_id, score, px);
    """,
)


def build(path: Path, version: int = len(MIGRATIONS), *, full_text: bool = True) -> sqlite3.Connection:
    """An empty catalogue at `version`, with the unversioned full-text table the old app created after migrating."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    for script in MIGRATIONS[:version]:
        db.executescript(script)
    if full_text:
        db.execute("CREATE VIRTUAL TABLE fts USING fts5(text, tokenize='trigram')")
    db.execute(f"PRAGMA user_version={version}")
    db.commit()
    return db
