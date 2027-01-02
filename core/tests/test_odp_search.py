"""Owner-authorized OpenDocument slide search and exact exported-attachment review."""

import base64
import hashlib
import io
from email.message import EmailMessage
from zipfile import ZipFile

import pytest
from test_presentation_documents import CLIENT, SETUP_CODE, World, _api, build

from atlas_core.attachment_review import SelectedAttachment, review_selected_attachment
from atlas_core.document_formats import ExtractionError, OdpExtractor
from atlas_core.document_worker import extract_binary

SCOPE = "urn:oasis:names:tc:opendocument:xmlns"
MIME = "vnd.oasis.opendocument.presentation"


def _deck(slides, *, mime=MIME, manifest="", before="", layer_display=None):
    xml = io.BytesIO()
    spaces = {"office": "office", "draw": "drawing", "text": "text", "presentation": "presentation"}
    namespaces = " ".join(f'xmlns:{prefix}="{SCOPE}:{name}:1.0"' for prefix, name in spaces.items())
    with ZipFile(xml, "w") as archive:
        archive.writestr("mimetype", "application/" + mime)
        archive.writestr("META-INF/manifest.xml", f'<m:manifest xmlns:m="{SCOPE}:manifest:1.0">{manifest}</m:manifest>')
        archive.writestr(
            "content.xml",
            f"{before}<office:document-content {namespaces}>"
            f"<office:body><office:presentation>{slides}</office:presentation></office:body></office:document-content>",
        )
        if layer_display is not None:
            archive.writestr(
                "styles.xml",
                f"<office:document-styles {namespaces}>"
                f'<draw:layer-set><draw:layer draw:name="layout" draw:display="{layer_display}"/>'
                "</draw:layer-set></office:document-styles>",
            )
    return xml.getvalue()


def _frame(text, attrs=""):
    return f"<draw:frame {attrs}><draw:text-box><text:p>{text}</text:p></draw:text-box></draw:frame>"


def _mixed():
    hidden_frame = _frame("privateframe", 'draw:display="none"')
    other_layer = _frame("privatelayer", 'draw:layer="controls"')
    interrupted = _frame("firstfragment<office:annotation>privateannotation</office:annotation>lastfragment")
    return _deck(
        f'<draw:page presentation:visibility="hidden">{_frame("privatehide")}</draw:page>'
        f"<draw:page>{_frame('Ticket<text:line-break/>confirmed 49 EUR')}"
        f"{hidden_frame}{other_layer}{interrupted}"
        f"<presentation:notes>{_frame('privatenote')}</presentation:notes></draw:page>"
    )


def test_signed_library_search_reports_partial_odp_and_never_renumbers_hidden_slides(tmp_path):
    world = World(tmp_path, durable_clients=True, bootstrap_code=SETUP_CODE)
    try:
        file = world.docs / "tickets.odp"
        raw = _mixed()
        file.write_bytes(raw)
        core = world.build()
        call = _api(world, core)
        public_key = base64.b64encode(world.key.public_key().public_bytes_raw()).decode()
        call("POST", "/v1/enrol", {"client_id": CLIENT, "role": "owner", "public_key": public_key, "bootstrap_code": SETUP_CODE}, status=201, signed=False)

        def search(query):
            return call("POST", "/v1/library/search", {"query": query, "scope": ["documents"]})

        assert not search("Ticket")["results"]
        world.enable(core, "documents")
        build(core.indexes["documents"])
        result = search("Ticket")
        assert result["state"] == "partial"
        assert not result["coverage"][0]["complete"]
        [slide] = result["results"]
        assert slide["excerpt"] == "Slide 2: Ticket confirmed 49 EUR"
        [review] = call("GET", "/v1/index/unreadable")["files"]
        assert (review["format"], review["reason_code"]) == ("odp", "unread_document_parts")
        for value in ("privatehide", "privateframe", "privatelayer", "privatenote", "firstfragment", "lastfragment"):
            assert not search(value)["results"]

        assert file.read_bytes() == raw
        file.write_bytes(_deck(f"<draw:page>{_frame('New evidence')}</draw:page>"))
        assert not search("Ticket")["results"]
        build(core.indexes["documents"])
        assert search("New evidence")["results"]
        core.designation.withdraw("documents", "signed-odp-withdraw")
        assert not search("New evidence")["results"]
    finally:
        world.close()


def test_explicit_exported_odp_attachment_uses_the_same_sandboxed_slide_reader():
    raw = _mixed()
    assert extract_binary(".odp", raw).text == "Slide 2: Ticket confirmed 49 EUR"
    msg = EmailMessage()
    msg.set_content("Selected exported fixture.")
    msg.add_attachment(raw, maintype="application", subtype=MIME, filename="tickets.odp")
    message = msg.as_bytes()
    selected = SelectedAttachment(hashlib.sha256(message).hexdigest(), (1,))
    reply = review_selected_attachment(selected, read_message_snapshot=lambda: message, current_authority=lambda: True)
    assert reply.status == "partial_document_parts"
    assert reply.extracted is not None and reply.extracted.text == "Slide 2: Ticket confirmed 49 EUR"


def test_bullets_are_separate_slide_passages_and_hidden_list_items_are_excluded():
    data = _deck(
        "<draw:page><draw:frame><draw:text-box><text:list>"
        "<text:list-item><text:p>One bullet</text:p><text:list>"
        "<text:list-item><text:p>Nested bullet</text:p></text:list-item></text:list></text:list-item>"
        '<text:list-item text:display="none"><text:p>Private bullet</text:p></text:list-item>'
        "</text:list></draw:text-box></draw:frame></draw:page>"
    )
    result = extract_binary(".odp", data)
    assert result.unread_document_parts
    assert [result.text[lo:hi] for lo, hi in result.blocks] == ["Slide 1: One bullet", "Slide 1: Nested bullet"]


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (_deck("<draw:page/>", mime="vnd.oasis.opendocument.text"), "corrupt"),
        (_deck("<draw:page/>", manifest="<m:encryption-data/>"), "encrypted"),
        (_deck("<draw:page/>", before="<!DOCTYPE x>"), "corrupt"),
        (_deck(f'<draw:page presentation:visibility="hidden">{_frame("hidden")}</draw:page>'), "unread_document_parts"),
        (_deck(f"<draw:page>{_frame('private&#x202e;text')}</draw:page>"), "unread_document_parts"),
        (_deck(f"<draw:page>{_frame('hidden layout text')}</draw:page>", layer_display="none"), "unread_document_parts"),
    ],
)
def test_untrusted_or_unreadable_odp_never_produces_a_passage(data, reason):
    with pytest.raises(ExtractionError, match=rf"^{reason}$"):
        OdpExtractor().extract(data)
