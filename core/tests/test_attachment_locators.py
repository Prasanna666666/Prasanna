"""MAIL-03 / PRD-O04: each format's own locator (ATTACHMENT_FORMAT_SPEC section 2), and the website launcher's closed attachment gate. Synthetic only."""

import hashlib
import json
import re
import sys
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

import pytest
from synthetic_files import W_NS, docx
from test_odp_search import _deck, _frame
from test_ods_search import fixture as ods_fixture
from test_odt_search import _package as _odt
from test_presentation_documents import _deck as _pptx
from test_selected_attachment_web import open_attachment, site  # noqa: F401 - the fixture
from test_xlsx_search import _package

from atlas_core.attachment_review import SelectedAttachment, _location, _search_reviewed, review_selected_attachment
from atlas_core.document_formats import EXTRACTORS, ExtractionError, delimited_location
from atlas_core.document_worker import _decode, extract_binary
from atlas_core.host import HostUnavailable, _mail_review_qualified

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / "tools"), str(Path(__file__).resolve().parents[1] / "client")]

import atlas_attachment_web as page  # noqa: E402
import atlas_core_setup  # noqa: E402


def _at(extracted, words):
    """The locator of the first occurrence of `words`, as the selected-attachment search computes it."""

    selected = SimpleNamespace(format=".synthetic", extracted=extracted)
    return _location(selected, extracted.text, extracted.text.index(words))


def test_docx_paragraph_numbers_count_empty_and_unread_paragraphs():
    xml = (
        f'<w:document xmlns:w="{W_NS}"><w:body><w:p><w:r><w:t>First.</w:t></w:r></w:p><w:p/>'
        "<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>Hidden.</w:t></w:r></w:p><w:p><w:r><w:t>Fourth.</w:t></w:r></w:p></w:body></w:document>"
    ).encode()
    extracted = extract_binary(".docx", docx(document_xml=xml))
    assert _at(extracted, "First") == {"paragraph": 1} and _at(extracted, "Fourth") == {"paragraph": 4}
    assert "Hidden" not in extracted.text


def test_workbook_and_presentation_locators_name_the_sheet_cell_or_slide():
    book = extract_binary(".xlsx", _package('<row r="2"><c r="B2" t="inlineStr"><is><t>[Other!Z9] spoof</t></is></c><c r="C2"><v>14.27</v></c></row>'))
    assert _at(book, "14.27") == {"sheet": 1, "cell": "C2"} and _at(book, "spoof") == {"sheet": 1, "cell": "B2"}
    ods = extract_binary(".ods", ods_fixture())
    assert ods.places and all(place[1] == "sheet" for place in ods.places)
    for start, _, _, address in ods.places:
        assert ods.text[start:].split("]")[0].endswith("!" + address)
    odp = extract_binary(".odp", _deck("".join(f"<draw:page>{_frame(text)}</draw:page>" for text in ("Alpha plan", "Beta plan"))))
    assert _at(odp, "Alpha") == {"slide": 1} and _at(odp, "Beta") == {"slide": 2}
    pptx = extract_binary(".pptx", _pptx())
    assert pptx.places and all(pptx.text[start:].startswith(f"Slide {number}: ") for start, _, number, _ in pptx.places)


_TABLE = 'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
_DRAW = 'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'


def test_odt_paragraph_numbers_count_headings_lists_tables_and_hidden_ones_but_not_frames_notes_or_deletions():
    body = (
        "<text:tracked-changes><text:changed-region><text:deletion><text:p>Deleted.</text:p></text:deletion></text:changed-region></text:tracked-changes>"
        "<text:h>Heading</text:h><text:p/>"
        "<text:list><text:list-item><text:p>Listed</text:p><text:list><text:list-item><text:p>Nested</text:p></text:list-item></text:list>"
        "</text:list-item></text:list>"
        f"<table:table {_TABLE}><table:table-column table:number-columns-repeated='2'/><table:table-row><table:table-cell><text:p>Cell one</text:p></table:table-cell>"
        "<table:table-cell><text:p>Cell two</text:p></table:table-cell></table:table-row></table:table>"
        f"<draw:frame {_DRAW}><draw:text-box><text:p>Boxed.</text:p></draw:text-box></draw:frame>"
        "<text:table-of-content><text:index-body><text:p>Contents line</text:p></text:index-body></text:table-of-content>"
        f"<text:p>Framed<draw:frame {_DRAW}><draw:text-box><text:p>Inner.</text:p></draw:text-box></draw:frame></text:p>"
        "<text:p>Noted<text:note><text:note-body><text:p>Footnote.</text:p></text:note-body></text:note></text:p>"
        '<text:section text:display="none"><text:p>Unshown</text:p></text:section>'
        "<text:p>Last</text:p>"
    )
    extracted = extract_binary(".odt", _odt(body))
    expected = {"Heading": 1, "Listed": 3, "Nested": 4, "Cell one": 5, "Cell two": 6, "Last": 11}
    assert extracted.text == "\n\n".join(expected)
    assert {words: _at(extracted, words) for words in expected} == {words: {"paragraph": number} for words, number in expected.items()}


@pytest.mark.parametrize(
    "uncountable",
    [
        f"<table:table {_TABLE}><table:table-row table:number-rows-repeated='3'><table:table-cell><text:p>Same</text:p></table:table-cell></table:table-row></table:table>",
        f"<table:table {_TABLE}><table:table-row><table:table-cell table:number-columns-repeated='2'><text:p/></table:table-cell></table:table-row></table:table>",
        f"<table:table {_TABLE}><table:table-row><table:covered-table-cell><text:p>Under</text:p></table:covered-table-cell></table:table-row></table:table>",
        '<x:extra xmlns:x="urn:synthetic"><text:p>Unknown</text:p></x:extra>',
    ],
)
def test_odt_gives_no_paragraph_number_at_all_when_paragraphs_cannot_be_counted(uncountable):
    extracted = extract_binary(".odt", _odt(f"<text:p>Before</text:p>{uncountable}<text:p>After</text:p>"))
    assert "Before" in extracted.text and "After" in extracted.text and extracted.places == ()


@pytest.mark.parametrize(
    ("text", "delimiter", "words", "expected"),
    [
        ("item,amount\nlamp,14.27\n", ",", "14.27", (2, "B2")),
        ('a,b\n\n"two\nlines, quoted",c,d\n', ",", "quoted", (3, "A3")),
        ('a,b\n\n"two\nlines, quoted",c,d\n', ",", "d", (3, "C3")),
        ("x\ty\tz\r\n1\t2\t3\r\n", "\t", "3", (2, "C2")),
    ],
)
def test_delimited_rows_and_cells(text, delimiter, words, expected):
    position = text.rindex(words)
    assert delimited_location(text, delimiter, position) == expected


@pytest.mark.parametrize(
    "places",
    [
        [[0, "sheet", 1, "name"]],
        [[0, "sheet", 1, ""]],
        [[0, "paragraph", 0, ""]],
        [[0, "paragraph", True, ""]],
        [[0, "slide", 1, "A1"]],
        [[0, "folder", 1, ""]],
        [[99, "slide", 1, ""]],
        [[1, "slide", 1, ""], [1, "slide", 2, ""]],
        [[0, "slide", 1]],
        "0",
    ],
)
def test_the_worker_reply_cannot_carry_a_false_locator(places):
    reply = {"text": "abc def", "blocks": [[0, 7]], "pages": [], "places": places}
    with pytest.raises(ExtractionError):
        _decode(json.dumps(reply).encode())


def test_the_selected_search_returns_a_row_and_cell_for_csv():
    email = EmailMessage()
    email.set_content("Synthetic body.")
    email.add_attachment(b"item,amount\nlamp,14.27\n", maintype="text", subtype="csv", filename="rows.csv")
    raw = email.as_bytes()
    reviewed = review_selected_attachment(
        SelectedAttachment(hashlib.sha256(raw).hexdigest(), (1,)), read_message_snapshot=lambda: raw, current_authority=lambda: True
    )
    found = _search_reviewed(reviewed, re.compile("14.27"))
    assert found["matches"] == [{"line": 2, "text": "lamp,14.27", "clipped": False, "row": 2, "cell": "B2"}]
    assert ".csv" in EXTRACTORS


@pytest.mark.parametrize(("part", "words", "locator"), [(2, "14.27", "row 2, cell B2, line 2"), (3, "renewal fee", "paragraph 2, line 3")])
def test_the_page_shows_the_locator_over_the_signed_route(site, part, words, locator):  # noqa: F811 - the imported fixture
    call, message, _, _ = site
    page.selected_post(call, message | {"action": "allow"})
    fields, _shown = open_attachment(call, message, part)
    assert f"<small>{locator}</small>" in page.selected_post(call, fields | {"action": "find", "query": words}).decode()


def test_the_default_launcher_leaves_attachment_review_off_and_the_page_says_so(tmp_path):
    command = atlas_core_setup.core_command("python", tmp_path, tmp_path / "core.sock", tmp_path / "Docs")
    assert "--qualified-mail-attachment-review" not in command and "--mail-source" not in command
    with pytest.raises(HostUnavailable):  # a checkout is not a qualified bundle: asking for review would stop the Core from starting
        _mail_review_qualified(True)
    shown = page.selected_page(lambda path, body: {"code": "not_found"}, {"message": ["m" + "a" * 24], "version": ["b" * 64]}).decode()
    assert "has been independently qualified" in shown and "value='allow'" not in shown and "value='list'" not in shown
