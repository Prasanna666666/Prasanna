"""PHO-04: reuse what the owner's earlier photo index already found, so no photo is looked at twice.

The earlier Atlas index (`Aperture/data/aperture.db`, formats 4 to 15) may come from another computer: a photo is matched by the digest of its bytes,
else by its relative path and size, never by an old absolute path. The file is opened read-only and is never changed. Taken over: labels, text,
descriptions, event and place names, and the names the owner gave to people. Face data and unnamed people are not."""

from __future__ import annotations

import json
import sqlite3
import unicodedata
from contextlib import suppress
from functools import cached_property
from pathlib import Path
from typing import Any

from .photo_look import MAX_THINGS, MAX_WORDS

WHERE = Path("Aperture") / "data"
VERSIONS = range(4, 16)
MIN_SCORE = 0.5
MAX_NAMES = 8
MAX_LINE = 300

_ITEMS = "SELECT id, rel_path, size, sha256, place FROM items WHERE missing=0"
_DIGESTS = "SELECT item_id, sha256 FROM file_metadata WHERE sha256 IS NOT NULL"
_LABELS = "SELECT label FROM photo_labels WHERE item_id=? AND score>=? AND source<>'meta' GROUP BY label ORDER BY max(score) DESC, label LIMIT ?"
_PEOPLE = "SELECT DISTINCT p.name FROM faces f JOIN people p ON p.id=f.person_id WHERE f.item_id=? AND p.hidden=0 AND trim(coalesce(p.name,''))<>'' ORDER BY p.name LIMIT ?"
_EVENT = "SELECT e.place, e.country FROM photo_events x JOIN events e ON e.id=x.event_id WHERE x.item_id=? AND e.place<>''"


def _line(values: Any, limit: int = MAX_LINE) -> str:
    return " ".join(" ".join(str(value) for value in values if value).split())[:limit]


class EarlierPhotos:
    """One earlier index, open for reading. `stamp` names the exact file, so a newer copy is read again."""

    def __init__(self, database: Path) -> None:
        found = database.stat()
        self.stamp = f"{found.st_size}-{found.st_mtime_ns}-2"  # -2: photos taken over now count as read
        self._db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro&immutable=1", uri=True, check_same_thread=False)
        try:
            self._db.execute("PRAGMA query_only=ON")
            self._db.execute("PRAGMA trusted_schema=OFF")
            if self._db.execute("PRAGMA user_version").fetchone()[0] not in VERSIONS:
                raise ValueError("unknown_format")
            self._db.execute("SELECT id, rel_path, size, sha256, place FROM items LIMIT 1")
        except (sqlite3.Error, ValueError):
            self._db.close()
            raise

    @cached_property
    def _photos(self) -> tuple[dict[str, tuple[int, Any]], dict[tuple[str, int], tuple[int, Any]]]:
        """Every photo it knows, by digest and by place in the folder; read once, so a large library is matched quickly."""
        by_id, by_digest, by_path = {}, {}, {}
        for number, path, size, digest, place in self._rows(_ITEMS):
            by_id[number] = by_path[(unicodedata.normalize("NFC", str(path)), size)] = (number, place)
            if digest:
                by_digest[digest] = by_id[number]
        by_digest |= {digest: by_id[number] for number, digest in self._rows(_DIGESTS) if number in by_id}
        return by_digest, by_path

    def close(self) -> None:
        """Close the earlier index."""
        self._db.close()

    def _rows(self, sql: str, *values: Any) -> list[Any]:
        with suppress(sqlite3.Error):  # an older format does not have every table
            return self._db.execute(sql, values).fetchall()
        return []

    def _item(self, details: dict[str, str]) -> Any | None:
        by_digest, by_path = self._photos
        path = "/".join(part for part in (details.get("folder_path"), details.get("file_name")) if part)
        size = int(details.get("size_bytes") or 0)
        return by_digest.get(details.get("content_sha256", "")) or by_path.get((unicodedata.normalize("NFC", path), size))

    def _described(self, item: int) -> dict[str, str]:
        for (raw,) in self._rows("SELECT data FROM photo_vision WHERE item_id=?", item):
            with suppress(ValueError):
                said = json.loads(raw)
                if isinstance(said, dict):
                    people = said.get("people")
                    count = people.get("count") if isinstance(people, dict) else None
                    return {"description": _line([said.get("caption")]), "people": str(count) if type(count) is int and count > 0 else ""}
        return {"description": _line(row[0] for row in self._rows("SELECT caption FROM captions WHERE item_id=?", item))}

    def look(self, details: dict[str, str]) -> dict[str, str] | None:
        """What the earlier index knows about this photo, or None when it never saw it or never looked at what it shows."""
        item = self._item(details)
        if item is None:
            return None
        number, place = item
        event = next((", ".join(part for part in row if part) for row in self._rows(_EVENT, number)), "")
        found = {
            **self._described(number),
            "shows": ", ".join(str(row[0]) for row in self._rows(_LABELS, number, MIN_SCORE, MAX_THINGS)),
            "names": ", ".join(str(row[0]).strip() for row in self._rows(_PEOPLE, number, MAX_NAMES)),
            "text_in_photo": _line((row[0] for row in self._rows("SELECT text FROM photo_text WHERE item_id=? AND score>=?", number, MIN_SCORE)), MAX_WORDS),
            "place": _line([place or event], 80),
        }
        return found if any(found[name] for name in ("description", "shows", "names", "text_in_photo")) else None


def earlier_photos(folder: Path) -> EarlierPhotos | None:
    """The earlier index inside the photos folder, or None when there is none this version can read, or it is still in use."""
    database = folder / WHERE / "aperture.db"
    journal = database.with_name("aperture.db-wal")
    with suppress(OSError, sqlite3.Error, ValueError):
        if database.is_file() and not database.is_symlink() and not (journal.is_file() and journal.stat().st_size):
            return EarlierPhotos(database)
    return None
