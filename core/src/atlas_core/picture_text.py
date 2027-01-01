"""The words in a photo or a scanned page, read on this Mac by Apple's own recognition. Nothing leaves the Mac.

Used where a file has no text of its own: a photo or scan attached to a mail, and a scanned PDF in the documents folder.
The result is marked as read from a picture, because recognition can misread a character. Elsewhere than a Mac it reads nothing.
"""

from __future__ import annotations

from contextlib import suppress
from typing import Any

MARK = "Read from a picture:"
MAX_PAGES = 20
MAX_SIDE = 4000  # pixels of a drawn page
MAX_CHARS = 200_000


def _apple() -> tuple[Any, Any, Any] | None:
    with suppress(ImportError):
        import Foundation
        import Quartz
        import Vision

        return Foundation, Quartz, Vision
    return None


def _lines(vision: Any, handler: Any) -> list[str]:
    request = vision.VNRecognizeTextRequest.alloc().init()
    done, _ = handler.performRequests_error_([request], None)
    return [str(best[0].string()) for one in (request.results() or [] if done else []) if (best := one.topCandidates_(1))]


def _page(quartz: Any, document: Any, number: int) -> Any:
    """One PDF page drawn on white, large enough to read."""
    page = quartz.CGPDFDocumentGetPage(document, number)
    box = quartz.CGPDFPageGetBoxRect(page, quartz.kCGPDFMediaBox)
    scale = min(2.0, MAX_SIDE / max(box.size.width, box.size.height, 1.0))
    width, height = max(1, int(box.size.width * scale)), max(1, int(box.size.height * scale))
    context = quartz.CGBitmapContextCreate(None, width, height, 8, 0, quartz.CGColorSpaceCreateDeviceRGB(), quartz.kCGImageAlphaPremultipliedLast)
    quartz.CGContextSetRGBFillColor(context, 1.0, 1.0, 1.0, 1.0)
    quartz.CGContextFillRect(context, ((0, 0), (width, height)))
    quartz.CGContextScaleCTM(context, scale, scale)
    quartz.CGContextDrawPDFPage(context, page)
    return quartz.CGBitmapContextCreateImage(context)


def read_pictures(data: bytes, suffix: str, pages: tuple[int, ...] = (), apple: tuple[Any, Any, Any] | None = None) -> str:
    """The recognised words of an image, or of a PDF's pages (all of them when none are named); "" when nothing can be read."""
    apple = apple or _apple()
    if apple is None:
        return ""
    foundation, quartz, vision = apple
    raw = foundation.NSData.dataWithBytes_length_(data, len(data))
    found: list[str] = []
    try:
        if suffix == ".pdf":
            document = quartz.CGPDFDocumentCreateWithProvider(quartz.CGDataProviderCreateWithCFData(raw))
            count = 0 if document is None else quartz.CGPDFDocumentGetNumberOfPages(document)
            for number in [n for n in (pages or range(1, count + 1)) if 1 <= n <= count][:MAX_PAGES]:
                found += _lines(vision, vision.VNImageRequestHandler.alloc().initWithCGImage_options_(_page(quartz, document, number), {}))
        else:
            found = _lines(vision, vision.VNImageRequestHandler.alloc().initWithData_options_(raw, {}))
    except Exception:  # noqa: BLE001 - a picture Apple cannot open stays unread
        return ""
    return "\n".join(found)[:MAX_CHARS]
