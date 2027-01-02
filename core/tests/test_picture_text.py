"""Words in photos and scans attached to mail or in the documents folder are read. Synthetic data; Apple's framework is stood in for."""

import io
from types import SimpleNamespace

from atlas_core import picture_text


def apple(lines, done=True):
    found = [SimpleNamespace(topCandidates_=lambda n, line=line: [SimpleNamespace(string=lambda: line)]) for line in lines]
    request = SimpleNamespace(results=lambda: found)
    handler = SimpleNamespace(performRequests_error_=lambda requests, error: (done, None))
    alloc = SimpleNamespace(initWithData_options_=lambda data, options: handler, initWithCGImage_options_=lambda image, options: handler)
    vision = SimpleNamespace(
        VNRecognizeTextRequest=SimpleNamespace(alloc=lambda: SimpleNamespace(init=lambda: request)),
        VNImageRequestHandler=SimpleNamespace(alloc=lambda: alloc),
    )
    box = SimpleNamespace(size=SimpleNamespace(width=600, height=800))
    quartz = SimpleNamespace(
        CGPDFDocumentCreateWithProvider=lambda provider: io,
        CGDataProviderCreateWithCFData=lambda raw: raw,
        CGPDFDocumentGetNumberOfPages=lambda document: 2,
        CGPDFDocumentGetPage=lambda document, number: number,
        CGPDFPageGetBoxRect=lambda page, which: box,
        CGBitmapContextCreate=lambda *a: a,
        CGColorSpaceCreateDeviceRGB=lambda: None,
        CGContextSetRGBFillColor=lambda *a: None,
        CGContextFillRect=lambda *a: None,
        CGContextScaleCTM=lambda *a: None,
        CGContextDrawPDFPage=lambda *a: None,
        CGBitmapContextCreateImage=lambda context: context,
        kCGPDFMediaBox=0,
        kCGImageAlphaPremultipliedLast=1,
    )
    foundation = SimpleNamespace(NSData=SimpleNamespace(dataWithBytes_length_=lambda data, length: data))
    return foundation, quartz, vision


def test_a_photo_and_every_page_of_a_scan_are_read():
    seen = apple(["Total due 148.50 euro"])
    assert picture_text.read_pictures(b"x", ".jpg", apple=seen) == "Total due 148.50 euro"
    assert picture_text.read_pictures(b"x", ".pdf", apple=seen) == "Total due 148.50 euro\nTotal due 148.50 euro"
    assert picture_text.read_pictures(b"x", ".pdf", (2, 9), apple=seen) == "Total due 148.50 euro"
    assert picture_text.read_pictures(b"x", ".png", apple=apple(["unread"], done=False)) == ""
