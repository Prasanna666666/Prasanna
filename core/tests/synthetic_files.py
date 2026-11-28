"""Tiny synthetic PDF and Word files, built in memory for the tests (standard library only; the encrypted PDF uses pypdf). No real document is ever read."""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _pdf_string(text: str) -> str:
    return "(" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def pdf(pages: list[list[str]], *, extra_page_dict: str = "") -> bytes:
    """A valid PDF with one page per item; each page shows its lines (Helvetica, uncompressed content streams)."""
    objects: list[bytes] = []
    count = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(count))
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {count} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for i, lines in enumerate(pages):
        content = "BT /F1 12 Tf 14 TL 72 720 Td " + " T* ".join(f"{_pdf_string(line)} Tj" for line in lines) + " ET"
        stream = content.encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R {extra_page_dict}>>".encode()
        )
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def encrypted_pdf(pages: list[list[str]], password: str = "synthetic-pw") -> bytes:
    import pypdf

    writer = pypdf.PdfWriter(clone_from=io.BytesIO(pdf(pages)))
    writer.encrypt(password, algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx_xml(paragraphs: list[str], *, table: list[str] = ()) -> bytes:  # type: ignore[assignment]
    body = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(p)}</w:t></w:r></w:p>' if p else "<w:p/>" for p in paragraphs)
    if table:
        cells = "".join(f"<w:tc><w:p><w:r><w:t>{escape(c)}</w:t></w:r></w:p></w:tc>" for c in table)
        body += f"<w:tbl><w:tr>{cells}</w:tr></w:tbl>"
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{W_NS}"><w:body>{body}</w:body></w:document>'.encode()


def docx(paragraphs: list[str] | None = None, *, document_xml: bytes | None = None, encrypt_flag: bool = False, table: list[str] = ()) -> bytes:  # type: ignore[assignment]
    """A minimal .docx (zip + XML). `document_xml` replaces the document part; `encrypt_flag` marks the part as zip-encrypted."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", document_xml if document_xml is not None else docx_xml(paragraphs or [], table=table))
    data = bytearray(out.getvalue())
    if encrypt_flag:  # zipfile cannot write an encrypted part: set the 'encrypted' bit of every local and central header, as a ZipCrypto archive has it
        for signature, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            found = data.find(signature)
            while found >= 0:
                data[found + at] |= 0x1
                found = data.find(signature, found + 4)
    return bytes(data)
