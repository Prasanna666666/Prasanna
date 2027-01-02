"""Every detail a document file holds, beyond its text: the file's facts (size, extension, content hash), counts (words, characters,
paragraphs, pages), and the document's own properties: PDF info fields, and the core and app properties of Office and OpenDocument
packages (title, author, company, application, page and word counts, and so on).

Best-effort and read-only: a detail that cannot be read is left out, and nothing here changes whether a document is indexed or how its
text is read. Every value is text, capped; the number of details per document is capped. Parsing uses defusedxml and pypdf, the same
libraries the text readers use. Passwords are never tried: an encrypted PDF gives no PDF properties.
"""

from __future__ import annotations

import hashlib
import io
import re
import warnings
import zipfile
from typing import Any

from defusedxml import ElementTree

MAX_DETAILS = 200
MAX_VALUE_CHARS = 200
MAX_PART_BYTES = 256 * 1024  # a properties part is small; a larger one is not read
_PROPERTY_PARTS = {"docProps/core.xml": "core_", "docProps/app.xml": "app_", "meta.xml": "odf_"}
_KEY = re.compile(r"[^a-z0-9]+")


def _key(name: str) -> str:
    return _KEY.sub("_", name.lower()).strip("_") or "value"


def _text(value: Any) -> str:
    return str(value).replace("\x00", "").strip()[:MAX_VALUE_CHARS]


def document_details(suffix: str, raw: bytes, text: str, pages: tuple[int, ...], blocks: int) -> dict[str, str]:
    """Every detail found for one document. `text` is the text the reader extracted (empty when there is none)."""
    details: dict[str, str] = {
        "extension": suffix,
        "size_bytes": str(len(raw)),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "words": str(len(text.split())),
        "characters": str(len(text)),
        "paragraphs": str(blocks),
    }
    if pages:
        details["pages"] = str(len(pages))
    if suffix == ".pdf":
        details.update(_pdf_properties(raw))
    elif zipfile.is_zipfile(io.BytesIO(raw)):
        details.update(_package_properties(raw))
    return dict(list(details.items())[:MAX_DETAILS])


def _package_properties(raw: bytes) -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = archive.namelist()
            found["parts"] = str(len(names))
            for name, prefix in _PROPERTY_PARTS.items():
                if name not in names or archive.getinfo(name).file_size > MAX_PART_BYTES:
                    continue
                root = ElementTree.fromstring(archive.read(name))
                for element in root.iter():
                    if not isinstance(element.tag, str) or not element.text or not element.text.strip():
                        continue
                    local = element.tag.rsplit("}", 1)[-1]
                    key = prefix + _key(local)
                    if key not in found and len(found) < MAX_DETAILS:
                        found[key] = _text(element.text)
    except Exception:  # noqa: BLE001 - a package that cannot be read gives the facts found so far; never an error in indexing
        return found
    return found


def _pdf_properties(raw: bytes) -> dict[str, str]:
    found: dict[str, str] = {}
    try:
        from pypdf import PdfReader

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted:
                return {"encrypted": "yes"}
            found["pdf_pages"] = str(len(reader.pages))
            for key, value in (reader.metadata or {}).items():
                name = "pdf_" + _key(str(key).lstrip("/"))
                if value is not None and name not in found and len(found) < MAX_DETAILS:
                    found[name] = _text(value)
    except Exception:  # noqa: BLE001 - an unreadable PDF gives no PDF properties; the text reader has already decided its status
        return found
    return found
