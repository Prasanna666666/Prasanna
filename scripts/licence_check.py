"""Licence gate for the Python distributions installed in the current environment (run by the CI security job).

It reads the installed metadata with importlib.metadata and fails (exit 1) when a distribution:
- declares a copyleft licence that is not allowed here: GPL, AGPL or SSPL (any version), or
- declares a licence that is not on the allow list, including a distribution with no licence at all (unknown), or
- ships a bundled-library licence file (a file whose name says bundled, third-party, notice or copying) whose text names a GPL, AGPL
  or SSPL licence. This catches a permissive wheel that bundles a copyleft library: pillow-heif 1.9.0 declares BSD-3-Clause in its
  metadata but its licences/LICENSES_bundled.txt names GPLv2 (libx265), so the metadata alone would pass it.

Allow list (SPDX families): MPL-2.0, Apache-2.0, BSD (BSD-2-Clause, BSD-3-Clause, 0BSD and the plain BSD names), MIT (MIT and MIT-CMU),
PSF (PSF-2.0, Python-2.0, the Python Software Foundation License) and ISC. MIT-0 and MIT-CMU are read as MIT-family spellings. Anything else is refused, so LGPL, Zlib, CC0 and
similar licences need a decision recorded in the docs before they are added here.

The project's own distributions are skipped: their licence is an owner decision that is still open (see THIRD_PARTY_NOTICES.md).
Only the standard library is used, so the script runs with `python3 -I`.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable, Mapping
from importlib import metadata

_MAX_EXPRESSION_CHARS = 200

OWN_DISTRIBUTIONS = frozenset({"atlas-core", "kit", "atlas"})

ALLOWED_FAMILIES = frozenset(
    {"MPL-2.0", "Apache-2.0", "BSD", "MIT", "PSF", "ISC", "Zlib", "CC0"}
)  # Zlib and CC0 are permissive (DECISIONS 27 Dec 2026: numpy)

# Copyleft that is never allowed, whatever the version: GPL, AGPL, SSPL (LGPL is not matched here but is refused by the allow list).
_COPYLEFT = re.compile(
    r"\bA?GPL(?:v?\d(?:\.\d)?|-\d(?:\.\d)?(?:-only|-or-later)?)?\b|GNU (?:General|Affero) Public|Server Side Public License|\bSSPL\b",
    re.IGNORECASE,
)
_SPLIT = re.compile(r"\s+(?:AND|OR|WITH|and|or|with)\s+|[()]")
_BUNDLED_NAME = re.compile(r"bundl|third|3rd|notice|copying", re.IGNORECASE)

# Reviewed false positives in bundled notice files, keyed by (distribution, file name). Each entry names the evidence. Nothing else is exempt.
REVIEWED_NOTICE_MENTIONS = {
    (
        "onnxruntime",
        "ThirdPartyNotices.txt",
    ): "the two GPL mentions are the MPL-2.0 definition of 'Secondary License' and an Mbed TLS "
    "dual-licence line (Apache-2.0 OR GPL), not bundled GPL code (checked 27 Dec 2026)",
}


# Packages whose metadata names no licence but whose own licence file was read, keyed by exact version. Nothing else is exempt.
REVIEWED_LICENCES = {
    ("sqlcipher3", "0.7.0"): "Zlib",  # its LICENSE is the zlib text of pysqlite, Gerhard Haering 2004-2007 (read 28 Dec 2026)
}

_EXACT_FAMILY = {
    "mit": "MIT",
    "mit-0": "MIT",
    "mit-cmu": "MIT",
    "0bsd": "BSD",
    "isc": "ISC",
    "python-2.0": "PSF",
    "python license": "PSF",
    "zlib": "Zlib",
    "cc0-1.0": "CC0",
    "cc0": "CC0",
}
_PREFIX_FAMILY = (
    ("mit license", "MIT"),
    ("bsd", "BSD"),
    ("new bsd", "BSD"),
    ("simplified bsd", "BSD"),
    ("psf", "PSF"),
    ("python software foundation", "PSF"),
    ("isc", "ISC"),
)


def _family(token: str) -> str | None:
    """Maps one licence name (one side of an expression) to its allow-list family, or None when it is not allowed."""
    text = token.strip().strip(",;").strip()
    low = text.lower()
    if not low or _COPYLEFT.search(text):
        return None
    if low.startswith(
        "apache"
    ):  # the OSI classifier "Apache Software License" carries no version and is Apache-2.0
        return (
            "Apache-2.0" if ("2" in low or low == "apache software license") else None
        )
    if low.startswith(("mozilla public license", "mpl")):
        return "MPL-2.0" if "2.0" in low else None
    if low in _EXACT_FAMILY:
        return _EXACT_FAMILY[low]
    for prefix, family in _PREFIX_FAMILY:
        if low.startswith(prefix):
            return family
    return None


def declared_licence(declared: str, classifiers: Iterable[str]) -> str:
    """The licence text the metadata declares: License-Expression, else License, else the OSI classifiers. Empty when none."""
    expression = "" if declared.strip().upper() == "UNKNOWN" else declared.strip()  # the word older tools write for "not filled in"
    if (
        expression
        and len(expression) <= _MAX_EXPRESSION_CHARS
        and "\n" not in expression
    ):
        return expression
    names = [
        c.rsplit("::", 1)[-1].strip()
        for c in classifiers
        if c.startswith("License :: OSI Approved ::")
    ]
    return " OR ".join(names)


def verdict(
    name: str,
    declared: str,
    classifiers: Iterable[str] = (),
    bundled_texts: Mapping[str, str] | None = None,
) -> str | None:
    """Returns the reason the distribution is refused, or None when it passes."""
    text = declared_licence(declared, classifiers)
    if not text:
        return "no licence declared (unknown)"
    if _COPYLEFT.search(text):
        return f"copyleft licence declared: {text}"
    families = [_family(part) for part in _SPLIT.split(text) if part.strip()]
    if not families or any(family is None for family in families):
        return f"licence not on the allow list: {text}"
    for path, body in (bundled_texts or {}).items():
        if not _COPYLEFT.search(body):
            continue
        if (name.lower(), path.rsplit("/", 1)[-1]) in REVIEWED_NOTICE_MENTIONS:
            continue
        return f"bundled file {path} names a copyleft licence (GPL, AGPL or SSPL)"
    return None


def _bundled_texts(dist: metadata.Distribution) -> dict[str, str]:
    found: dict[str, str] = {}
    for file in dist.files or []:
        path = str(file)
        if not _BUNDLED_NAME.search(path.rsplit("/", 1)[-1]):
            continue
        try:
            found[path] = file.read_text(encoding="utf-8") or ""
        except (OSError, UnicodeDecodeError):
            continue
    return found


def main() -> int:
    failures: list[str] = []
    checked = 0
    for dist in metadata.distributions():
        name = dist.metadata["Name"] or ""
        if not name or name.lower() in OWN_DISTRIBUTIONS:
            continue
        checked += 1
        declared = (
            dist.metadata.get("License-Expression")
            or dist.metadata.get("License")
            or REVIEWED_LICENCES.get((name.lower(), dist.version), "")
        )
        classifiers = dist.metadata.get_all("Classifier") or []
        reason = verdict(name, declared, classifiers, _bundled_texts(dist))
        if reason:
            failures.append(f"{name} {dist.version}: {reason}")
    for line in sorted(failures):
        print(f"FAIL {line}")
    print(f"licence check: {checked} installed distributions, {len(failures)} refused")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
