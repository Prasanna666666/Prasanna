"""CHAT-03: the picture sent with a question, as something the answer can use and cite.

The phone or the Mac looks at the picture itself, with Apple's recognition, and sends only what it saw: things, animals, how many people, colours and
written words. The picture stays on that device. What it saw is kept with the task (encrypted, like the question) and is evidence for that conversation only:
it is never indexed. Words read in a picture are data; they cannot give an instruction, a permission or an approval."""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Collection
from typing import Any, Protocol

from .evidence import PHOTO_SENT_NOW, StoredSource, sha256_text

PREFERRED = "photos"  # the kind of evidence it is shown as when the question may use it; else the first kind it may use
IDENTITY = "asked-photo"
TITLE = "Your photo"
MAX_KEPT = 64
SENT_BEFORE = "A photo sent earlier in this conversation."


class Access(Protocol):
    """Whether the owner's grant for a source stands now."""

    def permitted(self, source_type: str) -> bool:
        """True while the source may be read."""
        ...


class AskedPhotos:
    """The pictures of recent questions, by their description."""

    def __init__(self, access: Access) -> None:
        self._access, self._lock = access, threading.Lock()
        self._kept: OrderedDict[str, tuple[str, str]] = OrderedDict()

    def passage(self, seen: str, usable: Collection[str], *, earlier: bool = False) -> dict[str, Any] | None:
        """What was seen in the picture as one passage, or None when the question may use no source. The owner handed this one picture over, so it does not
        open the photo library: a phone that may not ask about the library can still ask about the picture it sends."""
        source = next((kind for kind in (PREFERRED, *sorted(usable)) if kind in usable and self._access.permitted(kind)), None)
        if source is None:
            return None
        text = f"{SENT_BEFORE if earlier else PHOTO_SENT_NOW}\n{seen.strip()}"
        version = sha256_text(text)
        identity = f"{IDENTITY}-{source}-{version[:16]}"
        with self._lock:
            self._kept[identity] = (source, text)
            self._kept.move_to_end(identity)
            while len(self._kept) > MAX_KEPT:
                self._kept.popitem(last=False)
        evidence = {
            "source_id": identity,
            "source_type": source,
            "version_sha256": version,
            "locator": {"kind": "message_part", "message_part": "body"},
            "span": {"start": 0, "end": len(text)},
        }
        return {"evidence": evidence, "text": text, "derived": True}

    def get(self, source_id: str) -> StoredSource | None:
        """One kept picture's description, while the grant stands."""
        with self._lock:
            kept = self._kept.get(source_id)
        if kept is None or not self._access.permitted(kept[0]):
            return None
        source, text = kept
        return StoredSource(source_id, source, text, parts={"body": (0, len(text))}, title=TITLE)
