"""Run a binary document parser with a wall-clock and output budget, over private pipes.

The worker receives bytes only, never a source path or the Core's environment. It
uses the existing platform sandbox. On Linux the sandbox denies socket
creation and the worker has an address-space limit. On macOS the launcher profile
only admits file data from the parser dependencies and operating-system runtime.
Linux development uses network and resource confinement, not the Mac file profile.
"""

from __future__ import annotations

import hashlib
import json
import os
import resource
import selectors
import signal
import subprocess  # nosec B404 - subprocess or XML import: every call uses a fixed argument list, no shell
import sys
import sysconfig
import time
import unicodedata
from bisect import bisect_right
from collections.abc import Callable, Sequence
from contextlib import suppress
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from typing import Any

from . import sandbox
from .document_formats import (
    CELL_ADDRESS,
    EXTRACT_SECONDS,
    EXTRACTORS,
    MAX_BLOCKS,
    MAX_DOCUMENT_BYTES,
    MAX_PAGES,
    MAX_TEXT_CHARS,
    Extracted,
    ExtractionError,
    max_bytes,
)

_CHUNK = 65536
_MAX_REPLY = 6 * MAX_TEXT_CHARS + 256_000  # JSON may use six bytes per control character, plus block and page offsets
_ERRORS = frozenset({"corrupt", "encrypted", "oversized", "timeout", "unreadable", "unsupported_format", "ocr_required", "unread_document_parts"})
BINARY_FORMATS = frozenset(
    {".docx", ".odp", ".ods", ".odt", ".pdf", ".pptx", ".xlsx", ".xml", ".zip"}
)  # .xml and .zip: Apple Health exports, decoded in the sandbox
_CIPHER_PACKAGES = ("cryptography",)  # pypdf opens AES-locked (owner password) PDFs with it
_OFFSET_PAIR = 2
_PLACE_FIELDS = 4


_YIELD_POLL_SECONDS = 0.05


class ExtractionDeferred(Exception):
    """Foreground work or cancellation arrived; not a parser error."""


def _check_yield(yield_to: Callable[[], bool] | None) -> None:
    if yield_to is not None and yield_to():
        raise ExtractionDeferred


def _transfer(  # noqa: PLR0912 - one branch per pipe event in a single bounded loop
    child: subprocess.Popen[bytes], data: bytes, deadline: float, yield_to: Callable[[], bool] | None = None, *, max_output: int | None = None
) -> bytes:
    if not (child.stdin is not None and child.stdout is not None):
        raise RuntimeError("invariant violated")
    pending = memoryview(data)
    output = bytearray()
    limit = _MAX_REPLY if max_output is None else max_output
    with selectors.DefaultSelector() as selector:
        for pipe in (child.stdin, child.stdout):
            os.set_blocking(pipe.fileno(), False)
        selector.register(child.stdout, selectors.EVENT_READ)
        selector.register(child.stdin, selectors.EVENT_WRITE)
        while selector.get_map():
            _check_yield(yield_to)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ExtractionError("timeout")
            events = selector.select(min(remaining, _YIELD_POLL_SECONDS) if yield_to is not None else remaining)
            if not events and yield_to is None:
                raise ExtractionError("timeout")
            for key, event in events:
                if event == selectors.EVENT_READ:
                    chunk = os.read(key.fd, _CHUNK)
                    if not chunk:
                        selector.unregister(key.fd)
                    elif len(output) + len(chunk) > limit:
                        raise ExtractionError("oversized")
                    else:
                        output.extend(chunk)
                else:
                    try:
                        written = os.write(key.fd, pending[:_CHUNK])
                    except BrokenPipeError:
                        written = len(pending)
                    pending = pending[written:]
                    if not pending:
                        selector.unregister(key.fd)
                        child.stdin.close()
    return bytes(output)


def _wait_for_ready(child: subprocess.Popen[bytes], expected: bytes, deadline: float, yield_to: Callable[[], bool] | None) -> None:
    if not (child.stdout is not None):
        raise RuntimeError("invariant violated")
    ready = b""
    with selectors.DefaultSelector() as selector:
        fd = child.stdout.fileno()
        os.set_blocking(fd, False)
        selector.register(fd, selectors.EVENT_READ)
        while len(ready) < len(expected):
            _check_yield(yield_to)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ExtractionError("timeout")
            if not selector.select(min(remaining, _YIELD_POLL_SECONDS) if yield_to is not None else remaining):
                continue
            chunk = os.read(fd, len(expected) - len(ready))
            ready += chunk
            if not chunk or not expected.startswith(ready):
                raise ExtractionError("unreadable")


def _wait_worker(child: subprocess.Popen[bytes], deadline: float, yield_to: Callable[[], bool] | None) -> int:
    while True:
        _check_yield(yield_to)
        remaining = max(0, deadline - time.monotonic())
        try:
            return child.wait(timeout=min(remaining, _YIELD_POLL_SECONDS) if yield_to is not None else remaining)
        except subprocess.TimeoutExpired:
            if yield_to is None or remaining <= 0:
                raise


def _exchange(
    command: Sequence[str],
    data: bytes,
    *,
    timeout: float = EXTRACT_SECONDS,
    import_paths: Sequence[str] | None = None,
    yield_to: Callable[[], bool] | None = None,
    require_ready: bytes | None = None,
    max_output: int | None = None,
) -> bytes:
    _check_yield(yield_to)
    deadline = time.monotonic() + timeout
    env = {
        "PYTHONPATH": os.pathsep.join(import_paths if import_paths is not None else [p for p in sys.path if p and os.path.isabs(p)]),
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    with subprocess.Popen(  # noqa: S603 - fixed parser entry point, no shell and no user filename  # nosec B603 - fixed argument list, no shell; the operands are fixed or generated
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd="/", close_fds=True, start_new_session=True
    ) as child:
        try:
            if require_ready is not None:
                _wait_for_ready(child, require_ready, deadline, yield_to)
            output = _transfer(child, data, deadline, yield_to, max_output=max_output)
            if _wait_worker(child, deadline, yield_to) != 0 or not output:
                raise ExtractionError("unreadable")
        except subprocess.TimeoutExpired:
            raise ExtractionError("timeout") from None
        finally:
            if child.returncode is None:
                with suppress(ProcessLookupError, PermissionError):  # macOS answers "not permitted" for a group whose only process has just ended
                    os.killpg(child.pid, signal.SIGKILL)
        return output


def _review_pages(raw: Any, maximum: int) -> tuple[int, ...]:
    if not isinstance(raw, list) or len(raw) > maximum:
        raise ValueError
    if any(type(page) is not int or not 1 <= page <= maximum for page in raw) or raw != sorted(set(raw)):
        raise ValueError
    return tuple(raw)


def _check_pdf_passages(
    text: str,
    starts: list[int],
    stops: list[int],
    blocks: list[tuple[int, int]],
    review: tuple[int, ...],
    mixed: tuple[int, ...],
) -> None:
    if not starts:
        return
    if not set(mixed).issubset(review) or any(not text[starts[n - 1] : stops[n - 1]].strip() for n in mixed):
        raise ValueError
    hidden = set(review).difference(mixed)
    if any(text[starts[n - 1] : stops[n - 1]].strip() for n in hidden):
        raise ValueError  # a page without usable text cannot carry alleged searchable text
    for start, end in blocks:
        page = bisect_right(starts, start)
        if page in hidden or end > stops[page - 1] or not text[start:end].strip():
            raise ValueError


def _places(raw: Any, length: int) -> tuple[tuple[int, str, int, str], ...]:
    """The worker's locators: offsets in rising order inside the text, a known kind, a bounded number and a cell only for a sheet."""
    if not isinstance(raw, list) or len(raw) > length:
        raise ValueError
    checked: list[tuple[int, str, int, str]] = []
    last = -1
    for item in raw:
        if not isinstance(item, list) or len(item) != _PLACE_FIELDS:
            raise ValueError
        start, kind, number, cell = item
        if type(start) is not int or type(number) is not int or not isinstance(cell, str) or not (last < start < length and 1 <= number <= MAX_TEXT_CHARS):
            raise ValueError
        if not ((kind in ("paragraph", "slide") and not cell) or (kind == "sheet" and CELL_ADDRESS.fullmatch(cell))):
            raise ValueError
        checked.append((start, kind, number, cell))
        last = start
    return tuple(checked)


def _raise_reported_error(result: dict[str, Any]) -> None:
    """Raise the worker's own reported error (with its review pages) when the reply reports one; otherwise return."""
    error = result.get("error")
    if isinstance(error, str) and error in _ERRORS:
        review = _review_pages(result.get("review_pages", []), MAX_PAGES)
        if bool(review) != (error == "ocr_required"):
            raise ValueError
        raise ExtractionError(error, review)


def _check_text(text: Any) -> None:
    """The extracted text must be a non-empty string within the size limit that can be stored as UTF-8."""
    if not isinstance(text, str) or not 0 < len(text) <= MAX_TEXT_CHARS:
        raise ValueError
    text.encode("utf-8")  # JSON permits escaped lone surrogates; SQLite and evidence hashing do not


def _block_spans(blocks: Any, text: str) -> tuple[tuple[int, int], ...]:
    """The text blocks as (start, end) offsets: in order, non-overlapping, non-empty and inside the text."""
    if not isinstance(blocks, list) or not 0 < len(blocks) <= MAX_BLOCKS:
        raise ValueError
    checked: list[tuple[int, int]] = []
    end = 0
    for pair in blocks:
        if not isinstance(pair, list) or len(pair) != _OFFSET_PAIR:
            raise ValueError
        start, next_end = pair
        if type(start) is not int or type(next_end) is not int or not end <= start < next_end <= len(text):
            raise ValueError
        checked.append((start, next_end))
        end = next_end
    return tuple(checked)


def _check_pages(pages: Any, text: str) -> None:
    """The page starts must be a sorted, unique list of offsets inside the text, starting at 0 when there are any pages."""
    if not isinstance(pages, list) or len(pages) > MAX_PAGES:
        raise ValueError
    if any(type(p) is not int or not 0 <= p <= len(text) for p in pages) or pages != sorted(set(pages)) or (pages and pages[0] != 0):
        raise ValueError


def _decode(reply: bytes) -> Extracted:
    try:
        result = json.loads(reply)
        if not isinstance(result, dict):
            raise ValueError
        _raise_reported_error(result)
        text, blocks, pages = result["text"], result["blocks"], result["pages"]
        _check_text(text)
        checked = _block_spans(blocks, text)
        _check_pages(pages, text)
        review = _review_pages(result.get("review_pages", []), len(pages))
        unread_parts = result.get("unread_document_parts", False)
        if type(unread_parts) is not bool:
            raise ValueError
        stops = [*pages[1:], len(text)]
        mixed = _review_pages(result.get("review_text_pages", []), len(pages))
        _check_pdf_passages(text, pages, stops, list(checked), review, mixed)
        places = _places(result.get("places", []), len(text))
        return Extracted(
            text,
            checked,
            pages=tuple(pages),
            review_pages=review,
            review_text_pages=mixed,
            unread_document_parts=unread_parts,
            places=places,
        )
    except (KeyError, ValueError, RecursionError):
        raise ExtractionError("unreadable") from None


@lru_cache(maxsize=1)
def _runtime_packages() -> list[Path]:
    packages = [Path(__file__).resolve().parent]
    for name in ("defusedxml", "pypdf", *_CIPHER_PACKAGES):
        spec = find_spec(name)
        if spec is not None and spec.origin is not None:
            packages.append(Path(spec.origin).resolve().parent)
        elif name == "defusedxml":
            raise sandbox.SandboxUnavailable("document_runtime_dependency")
    return packages


def _stdlib_inventory(stdlibs: set[Path]) -> tuple[list[str], set[str]]:
    """Top-level stdlib .py/.zip files and stdlib packages, excluding site-packages."""
    stdlib_files = [str(p) for directory in stdlibs for p in directory.iterdir() if p.is_file() and p.suffix in (".py", ".zip")]
    stdlib_packages = {
        str(p)
        for directory in stdlibs
        for p in directory.iterdir()
        if p.is_dir() and (p / "__init__.py").is_file() and p.name not in {"site-packages", "dist-packages"}
    }
    return stdlib_files, stdlib_packages


def _runtime_paths() -> tuple[list[str], list[str], list[str]]:
    packages = _runtime_packages()
    shared = _shared_runtime_files()
    stdlibs = {Path(sysconfig.get_path(key)).resolve() for key in ("stdlib", "platstdlib")}
    # A stdlib allow-list is not an allow-list for everything installed under it.
    stdlib_dirs = {str(d / "lib-dynload") for d in stdlibs}
    stdlib_files, stdlib_packages = _stdlib_inventory(stdlibs)
    if not stdlib_files:
        raise sandbox.SandboxUnavailable("document_runtime_files")
    roots = sorted({*map(str, packages), *stdlib_dirs, *stdlib_packages})
    files = sorted({*shared, *stdlib_files, str(Path(sys.prefix) / "pyvenv.cfg")})
    imports = sorted({str(p.parent) for p in packages})
    return roots, files, imports


def _shared_runtime_files() -> list[str]:
    # sysconfig may retain the original installation prefix after the app
    # bundle goes to a new location. Admit only the exact matching image
    # under the running interpreter's own runtime, never an ambient library.
    runtimes = {Path(sys.base_prefix).resolve(), Path(sys.prefix).resolve()}
    directories = {runtime / "lib" for runtime in runtimes}
    if isinstance(configured := sysconfig.get_config_var("LIBDIR"), str) and Path(configured).is_absolute():
        base = Path(configured).resolve()
        if any(base.is_relative_to(runtime) for runtime in runtimes):
            directories.add(base)
    names = {
        name
        for key in ("LDLIBRARY", "INSTSONAME")
        if isinstance(name := sysconfig.get_config_var(key), str) and Path(name).name == name and name.startswith("libpython")
    }
    if sys.platform == "darwin":
        names.add(f"libpython{sys.version_info.major}.{sys.version_info.minor}{getattr(sys, 'abiflags', '')}.dylib")
    found = set()
    for directory in directories:
        for name in names:
            path = (directory / name).resolve()
            if any(path.is_relative_to(runtime) for runtime in runtimes) and path.is_file():
                found.add(str(path))
    return sorted(found)


def extract_binary(suffix: str, data: bytes, *, yield_to: Callable[[], bool] | None = None) -> Extracted:
    """Extract text from binary document data of a known suffix, yielding to the owner when asked."""
    if suffix not in BINARY_FORMATS:
        raise ExtractionError("unsupported_format")
    if len(data) > max_bytes(suffix):
        raise ExtractionError("oversized")
    try:
        if sys.platform == "darwin":
            roots, files, imports = _runtime_paths()
            prefix = sandbox.document_launch_prefix(roots, files, sys.executable)
            command = [*prefix, sys.executable, "-P", "-S", "-m", "atlas_core.document_worker", suffix]
            reply = _exchange(command, data, import_paths=imports, yield_to=yield_to)
        else:
            command = [*sandbox.launch_prefix(), sys.executable, "-P", "-m", "atlas_core.document_worker", suffix]
            reply = _exchange(command, data, yield_to=yield_to)
        extracted = _decode(reply)
        if bool(extracted.pages) != (suffix == ".pdf"):
            raise ExtractionError("unreadable")
        return extracted
    except (sandbox.SandboxUnavailable, OSError):
        raise ExtractionError("unreadable") from None


def _limit(kind: int, cap: int) -> None:
    soft, hard = resource.getrlimit(kind)
    top = cap if hard == resource.RLIM_INFINITY else min(cap, hard)
    resource.setrlimit(kind, (top if soft == resource.RLIM_INFINITY else min(top, soft), top))


def _encoded_extraction(suffix: str, data: bytes) -> bytes:
    """Run the format decoder only after the caller has qualified confinement."""
    try:
        if suffix not in BINARY_FORMATS or suffix not in EXTRACTORS:
            raise ExtractionError("unsupported_format")
        result = EXTRACTORS[suffix].extract(data)
        payload: dict[str, Any] = {
            "text": result.text,
            "blocks": result.blocks,
            "pages": result.pages,
            "review_pages": result.review_pages,
            "review_text_pages": result.review_text_pages,
            "unread_document_parts": result.unread_document_parts,
            "places": result.places,
        }
    except ExtractionError as failure:
        payload = {"error": failure.reason}
        if failure.review_pages:
            payload["review_pages"] = failure.review_pages
    except MemoryError:
        payload = {"error": "oversized"}
    except (ValueError, OSError, sandbox.SandboxUnavailable):
        payload = {"error": "unreadable"}
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()


def _parser_roots() -> list[str]:
    """Where this package and its parsing dependencies live; other PYTHONPATH entries stay unreadable to the worker."""
    roots = [str(Path(__file__).resolve().parents[1])]
    for name in ("defusedxml", "pypdf", *_CIPHER_PACKAGES):
        spec = find_spec(name)
        if spec is not None and spec.origin is not None:
            roots.append(str(Path(spec.origin).resolve().parent))
    return roots


def main(suffix: str) -> int:
    """Run the document worker for a suffix: read the document from standard input and write the reply."""
    try:
        if sys.platform.startswith("linux"):
            sandbox.install_filesystem_deny(module_roots=_parser_roots())  # SEC-04: before the document is read, no store, key or owner file is readable
        sandbox.install_network_deny(allow_unix=False)
        _limit(resource.RLIMIT_CORE, 0)
        _limit(resource.RLIMIT_FSIZE, 0)  # results use stdout only, and no crash dump is written
        _limit(resource.RLIMIT_CPU, int(EXTRACT_SECONDS) + 1)
        if sys.platform.startswith("linux"):
            _limit(resource.RLIMIT_AS, 768 * 1024 * 1024)
        data = sys.stdin.buffer.read(max_bytes(suffix) + 1)
        reply = _encoded_extraction(suffix, data)
    except MemoryError:
        reply = b'{"error":"oversized"}'
    except (ValueError, OSError, sandbox.SandboxUnavailable):
        reply = b'{"error":"unreadable"}'
    sys.stdout.buffer.write(reply)
    return 0


OCR_MAX_PAGES_PER_DOCUMENT = 3
_OCR_REPLY_LIMIT = 100_000
_OCR_MAX_LINES = 256
_OCR_LINE_LIMIT = 1_200
_OCR_REGION_PARTS = 4
_OCR_REGION_TOLERANCE = 1.001


def _unique_ocr_keys(items: list[tuple[str, Any]]) -> dict[str, Any]:
    value = dict(items)
    if len(value) != len(items):
        raise ValueError("duplicate_ocr_field")
    return value


def _ocr_region(value: object) -> bool:
    if not isinstance(value, list) or len(value) != _OCR_REGION_PARTS:
        return False
    if not all(type(part) in (int, float) and 0 <= part <= 1 for part in value):
        return False
    x, y, width, height = value
    return width > 0 and height > 0 and x + width <= _OCR_REGION_TOLERANCE and y + height <= _OCR_REGION_TOLERANCE


def _ocr_envelope_ok(result: Any, data: bytes, page: int) -> bool:
    return (
        isinstance(result, dict)
        and set(result) == {"sha256", "page", "lines"}
        and result["sha256"] == hashlib.sha256(data).hexdigest()
        and type(result["page"]) is int
        and result["page"] == page
        and isinstance(result["lines"], list)
        and 1 <= len(result["lines"]) <= _OCR_MAX_LINES
    )


def _ocr_line(line: Any) -> dict[str, Any]:
    """One recognised line as {text, confidence, region}; raises ValueError when any field is out of bounds."""
    if not isinstance(line, dict) or set(line) != {"text", "confidence", "region"}:
        raise ValueError
    text, certainty = line["text"], line["confidence"]
    if (
        not isinstance(text, str)
        or not 1 <= len(text) <= _OCR_LINE_LIMIT
        or not text.strip()
        or any(unicodedata.category(char).startswith("C") for char in text)
        or type(certainty) not in (int, float)
        or not 0 <= certainty <= 1
        or not _ocr_region(line["region"])
    ):
        raise ValueError
    return {"text": text, "confidence": certainty, "region": line["region"]}


def _ocr_lines(reply: bytes, data: bytes, page: int) -> list[dict[str, Any]]:
    """The native reply must match this frozen PDF and page; never trust a worker label without checking."""
    if not 1 <= len(reply) <= _OCR_REPLY_LIMIT:
        raise ExtractionError("unreadable")
    try:
        result = json.loads(reply, object_pairs_hook=_unique_ocr_keys)
        if not _ocr_envelope_ok(result, data, page):
            raise ValueError
        return [_ocr_line(line) for line in result["lines"]]
    except (ValueError, KeyError, UnicodeError, RecursionError):
        raise ExtractionError("unreadable") from None


class OCRQualificationError(ExtractionError):
    """Fixed build-only phase; not source information."""

    def __init__(self, stage: str) -> None:
        super().__init__("unreadable")
        self.stage = stage


class NativeDocumentOCR:
    """Bounded, cancellable macOS Vision worker for one designated Documents PDF at a time."""

    def __init__(self, executable: Path) -> None:
        if not executable.is_absolute() or executable.is_symlink() or executable.name != "AtlasDocumentOCR":
            raise sandbox.SandboxUnavailable("document_ocr_worker")
        self._executable = executable

    def qualify(self) -> None:
        """A release builder must prove the same bounded sandbox can read a fixed raster-only page."""
        if sys.platform != "darwin" or not self._executable.is_file() or not os.access(self._executable, os.X_OK):
            raise OCRQualificationError("helper-preflight")
        executable = str(self._executable)
        try:
            prefix = sandbox.document_launch_prefix([], [], executable)
            fixture = _exchange([*prefix, executable, "--fixed-qualification-pdf"], b"", timeout=15, import_paths=[])
        except (ExtractionError, OSError, sandbox.SandboxUnavailable):
            raise OCRQualificationError("fixture-invocation") from None
        if not fixture.startswith(b"%PDF-"):
            raise OCRQualificationError("fixture-shape")
        try:
            lines = self(fixture, 1)
        except (ExtractionError, OSError, sandbox.SandboxUnavailable):
            raise OCRQualificationError("vision-or-reply") from None
        actual = "".join(char for line in lines for char in line["text"].casefold() if char.isalnum())
        if actual != "atlasocr4729" or min(line["confidence"] for line in lines) < 0.7:  # noqa: PLR2004 - qualified recognition threshold
            raise OCRQualificationError("recognition-threshold")

    def __call__(self, data: bytes, page: int, yield_to: Callable[[], bool] | None = None) -> list[dict[str, Any]]:
        if not 1 <= len(data) <= MAX_DOCUMENT_BYTES or not 1 <= page <= MAX_PAGES:
            raise ExtractionError("oversized")
        if sys.platform != "darwin" or not self._executable.is_file() or not os.access(self._executable, os.X_OK):
            raise ExtractionError("unreadable")
        executable = str(self._executable)
        try:
            prefix = sandbox.document_launch_prefix([], [], executable)
            result = _exchange([*prefix, executable, str(page)], data, timeout=15, import_paths=[], yield_to=yield_to)
        except (OSError, sandbox.SandboxUnavailable):
            raise ExtractionError("unreadable") from None
        return _ocr_lines(result, data, page)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
